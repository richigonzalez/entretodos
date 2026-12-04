"""Pure business rules: money parsing, suggested amounts, overflow and service status.

No database or network access here, so every rule is unit-tested in isolation.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CONCEPT_MAX = 40


class InvalidAmount(ValueError):
    pass


def parse_mxn(text: str) -> int:
    """Parses "$24,000", "24000.5" or "24 000,00"-free input into cents."""
    cleaned = re.sub(r"[\s$]|MXN", "", str(text or ""), flags=re.I).replace(",", "")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", cleaned):
        raise InvalidAmount(text)
    try:
        return int((Decimal(cleaned) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:  # pragma: no cover - guarded by the regex
        raise InvalidAmount(text) from exc


def format_mxn(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}${cents // 100:,}.{cents % 100:02d}"


def normalize_phone(text: str) -> str | None:
    """Ten-digit Mexican mobile number, accepting +52 / 52 / +521 prefixes and separators."""
    digits = re.sub(r"\D+", "", str(text or ""))
    if len(digits) == 13 and digits.startswith("521"):
        digits = digits[3:]
    elif len(digits) == 12 and digits.startswith("52"):
        digits = digits[2:]
    return digits if re.fullmatch(r"[1-9]\d{9}", digits) else None


def concept(home_name: str, folio: str) -> str:
    """Bank-statement concept, max 40 safe characters, never includes the deceased's name."""
    ascii_name = unicodedata.normalize("NFKD", home_name).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r"[^A-Za-z0-9 .\-]", " ", ascii_name)
    ascii_name = re.sub(r"\s+", " ", ascii_name).strip()
    suffix = f" Serv {folio}"
    room = CONCEPT_MAX - len(suffix)
    prefix = ascii_name[:room].rstrip() if room > 0 else ""
    return (prefix + suffix).strip()[:CONCEPT_MAX]


_FOLIO_STOPWORDS = {"de", "del", "la", "las", "los", "el", "y", "e"}


def folio_prefix(home_name: str) -> str:
    """Two-letter prefix from the funeral home's name: "Funerales San Ángel" → "FS"."""
    ascii_name = unicodedata.normalize("NFKD", home_name or "").encode("ascii", "ignore").decode()
    words = [w for w in re.findall(r"[A-Za-z]+", ascii_name) if w.lower() not in _FOLIO_STOPWORDS]
    return "".join(w[0] for w in words[:2]).upper() or "ET"


def num_ref(value: int) -> str:
    """1–7 digit numeric reference for CoDi."""
    ref = int(value) % 10_000_000
    return str(ref or 1)


def deposit_from_pct(total_cents: int, pct: int) -> int:
    pct = max(0, min(100, int(pct)))
    return int((Decimal(total_cents) * pct / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Member:
    id: int
    is_coordinator: bool
    excused: bool = False
    paid_cents: int = 0
    current_share_cents: int = 0
    custom_share_cents: int | None = None


def _base_shares(total_cents: int, members: list[Member], mode: str) -> dict[int, int]:
    """What each member would be asked for if nobody had given anything yet."""
    active = [m for m in members if not m.excused]
    base = {m.id: 0 for m in members}
    if not active:
        return base
    coordinator = next((m for m in active if m.is_coordinator), None)
    if mode == "custom":
        others = 0
        for m in active:
            if m is not coordinator:
                base[m.id] = max(0, m.custom_share_cents or 0)
                others += base[m.id]
        if coordinator:
            base[coordinator.id] = max(0, total_cents - others)
        return base
    each, leftover = divmod(max(0, total_cents), len(active))
    for m in active:
        base[m.id] = each
    base[(coordinator or active[0]).id] += leftover
    return base


def compute_shares(total_cents: int, members: list[Member], mode: str = "equal", collected_cents: int = 0) -> dict[int, int]:
    """Returns what is suggested to each member ("lo sugerido"); nobody is bound by it.

    equal  — the total split evenly among members who are not excused; leftover cents go to the
             coordinator.
    custom — each member's custom amount; the coordinator is suggested whatever completes the total.
    Members who already gave something are done: they keep the suggestion they had, whatever they
    gave. Money already collected from anyone (someone who gave more than suggested, or people
    outside the family) lowers what is suggested to those who have not given yet. A shortfall is
    never pushed onto them: a suggestion never rises above its base. Excused members are suggested
    nothing.
    """
    if not members:
        return {}
    base = _base_shares(total_cents, members, mode)
    shares: dict[int, int] = {}
    open_members: list[Member] = []
    for m in members:
        if m.paid_cents > 0:
            keep = m.current_share_cents if m.current_share_cents > 0 and not m.excused else m.paid_cents
            shares[m.id] = keep
        elif m.excused:
            shares[m.id] = 0
        else:
            open_members.append(m)
    open_base = sum(base[m.id] for m in open_members)
    target = min(max(0, total_cents - collected_cents), open_base)
    if not open_members or open_base == 0:
        for m in open_members:
            shares[m.id] = 0
        return shares
    given = 0
    for m in open_members:
        shares[m.id] = base[m.id] * target // open_base
        given += shares[m.id]
    receiver = next((m for m in open_members if m.is_coordinator), open_members[0])
    shares[receiver.id] += target - given
    return shares


def split_overflow(amount_cents: int, collected_before_cents: int, total_cents: int) -> tuple[int, int]:
    """Splits a payment into what still counts toward the service and what went over its total.

    The money lands in the funeral home's account for one bill, so anything above the total is
    flagged for the funeral home to return or credit.
    """
    room = max(0, total_cents - collected_before_cents)
    counted = min(max(0, amount_cents), room)
    return counted, amount_cents - counted


def next_status(current: str, total_cents: int, deposit_cents: int, paid_cents: int) -> str:
    """Service lifecycle: draft → collecting → confirmed (deposit covered) → settled (total covered)."""
    if current == "cancelled":
        return current
    if total_cents > 0 and paid_cents >= total_cents:
        return "settled"
    if paid_cents > 0 and paid_cents >= deposit_cents:
        return "confirmed"
    if current == "draft" and paid_cents == 0:
        return "draft"
    return "collecting" if current in ("draft", "collecting") or paid_cents < deposit_cents else current


_LINE_ITEM = re.compile(r"^(?P<desc>.+?)\s*[,;:\t]\s*(?P<amount>\$?\s*\d[\d,]*(?:\.\d{1,2})?)\s*(?:MXN)?$", re.I)


class InvalidLine(ValueError):
    def __init__(self, number: int, text: str) -> None:
        super().__init__(f"Línea {number}: usa el formato «concepto, monto», por ejemplo «Arreglo floral, 3,500».")
        self.number = number
        self.text = text


def parse_line_items(text: str) -> list[tuple[str, int]]:
    """Parses "Arreglo floral, 3,500" lines. Thousands separators are allowed in the amount."""
    items: list[tuple[str, int]] = []
    for number, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        match = _LINE_ITEM.match(line)
        if not match:
            raise InvalidLine(number, line)
        try:
            cents = parse_mxn(match["amount"])
        except InvalidAmount as exc:  # pragma: no cover - the regex already constrains the amount
            raise InvalidLine(number, line) from exc
        if cents <= 0:
            raise InvalidLine(number, line)
        items.append((match["desc"].strip()[:200], cents))
    return items


def parse_people(text: str) -> list[tuple[str, str, str]]:
    """Parses "Nombre, parentesco, teléfono" lines (parentesco and teléfono optional)."""
    people = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        name = parts[0]
        relationship = ""
        phone = ""
        for part in parts[1:]:
            if normalize_phone(part):
                phone = normalize_phone(part) or ""
            elif part and not relationship:
                relationship = part
        if name:
            people.append((name[:120], relationship[:60], phone))
    return people
