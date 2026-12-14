"""Emails to the funeral home's staff, in the site's Veladoras style.

Every email is HTML (inline styles, table layout, so it renders in Gmail, Outlook and Apple
Mail) with a plain-text alternative. Images are PNGs served from our static files because
most mail clients don't show SVG.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import SafeString, mark_safe

from . import domain, presenters
from .models import FuneralHome, FuneralService

CANDLES_PER_ROW = 8
MAX_CANDLES = 24
MAX_LIST_ROWS = 12
DISPLAY_FONT: SafeString = mark_safe("'Funnel Display', 'Segoe UI', Helvetica, Arial, sans-serif")
TEXT_FONT: SafeString = mark_safe("'Atkinson Hyperlegible Next', -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif")
CANDLE_ALT = {"lit": "Vela encendida", "kindling": "Vela a medio encender", "waiting": "Vela por encenderse", "unlit": "Vela apagada"}
BAR_COLORS = {"collecting": "#F2A93B", "complete": "#2F6B52"}
CHIPS = {
    FuneralService.CONFIRMED: ("Confirmado", "#EEE7F5", "#46305F"),
    FuneralService.SETTLED: ("Liquidado", "#E3F0E9", "#2F6B52"),
    "test": ("Prueba", "#FFF1DA", "#7A4D06"),
}


@dataclass(frozen=True)
class Email:
    subject: str
    text: str
    html: str

    def message(self, to: list[str]) -> EmailMultiAlternatives:
        """Outside production, EMAIL_REDIRECT_TO replaces the recipients and the subject gets a prefix."""
        subject, headers = settings.EMAIL_SUBJECT_PREFIX + self.subject, {}
        if settings.EMAIL_REDIRECT_TO:
            headers["X-EntreTodos-Original-To"] = ", ".join(to)
            to = list(settings.EMAIL_REDIRECT_TO)
        msg = EmailMultiAlternatives(subject, self.text, settings.DEFAULT_FROM_EMAIL, to, headers=headers)
        msg.attach_alternative(self.html, "text/html")
        return msg


@dataclass(frozen=True)
class Fact:
    label: str
    value: str
    note: str = ""


@dataclass
class Notice:
    """Everything one email shows; rendered by emails/notice.html and emails/notice.txt."""

    subject: str
    preheader: str
    chip: str
    headline: str
    lede: str
    cta_label: str
    cta_url: str = ""
    home: FuneralHome | None = None
    candle_states: list[str] = field(default_factory=list)
    candles_label: str = ""
    folio: str = ""
    money: dict | None = None
    facts: list[Fact] = field(default_factory=list)
    list_title: str = ""
    list_rows: list[tuple[str, int]] = field(default_factory=list)


def absolute(path: str) -> str:
    return f"{settings.SITE_URL}{path}"


def _short_mxn(cents: int) -> str:
    text = domain.format_mxn(cents)
    return text[:-3] if text.endswith(".00") else text


def _day(value) -> str:
    return date_format(timezone.localtime(value), "j \\d\\e F").lower() if value else ""


def _hour(value) -> str:
    return f"{timezone.localtime(value):%H:%M} h" if value else ""


def _candle_rows(states: list[str]) -> tuple[list[list[dict]], int]:
    shown = states[:MAX_CANDLES]
    items = [{"src": absolute(static(f"funerals/email/vela-{s}.png")), "alt": CANDLE_ALT[s]} for s in shown]
    return [items[i : i + CANDLES_PER_ROW] for i in range(0, len(items), CANDLES_PER_ROW)], len(states) - len(shown)


def render(notice: Notice) -> Email:
    candle_rows, overflow = _candle_rows(notice.candle_states)
    chip_text, chip_bg, chip_fg = CHIPS[notice.chip]
    hidden = max(0, len(notice.list_rows) - MAX_LIST_ROWS)
    context = {
        "n": notice,
        "candle_rows": candle_rows,
        "candle_overflow": overflow,
        "chip": {"text": chip_text, "bg": chip_bg, "fg": chip_fg},
        "list_rows": notice.list_rows[:MAX_LIST_ROWS],
        "list_hidden": hidden,
        "display": DISPLAY_FONT,
        "text": TEXT_FONT,
        "mark": absolute(static("funerals/email/marca.png")),
        "fonts": {
            "display": absolute(static("funerals/fonts/funnel-display-latin-wght-normal.woff2")),
            "regular": absolute(static("funerals/fonts/atkinson-hyperlegible-next-latin-400-normal.woff2")),
            "bold": absolute(static("funerals/fonts/atkinson-hyperlegible-next-latin-700-normal.woff2")),
        },
        "settings_url": absolute(reverse("settings")),
    }
    return Email(
        subject=notice.subject,
        text=render_to_string("emails/notice.txt", context).strip() + "\n",
        html=render_to_string("emails/notice.html", context),
    )


def service_notice(service: FuneralService, status: str) -> Email:
    """The email staff get when a service is confirmed (deposit covered) or settled (fully paid)."""
    rows = [r for r in presenters.contributor_rows(service) if r.state != "excused" or r.paid_cents]
    progress = presenters.progress_for(service)
    people = len(rows)
    gifts = presenters.outside_gifts(service)
    outside = presenters.outside_people(gifts, service)
    paid_people = sum(1 for r in rows if r.paid_cents > 0) + outside
    settled = status == FuneralService.SETTLED
    wake = [Fact("Velación", _day(service.wake_starts_at).capitalize(), _hour(service.wake_starts_at))] if service.wake_starts_at else []
    money = {
        "amount": _short_mxn(progress.paid_cents),
        "of": f"reunidos entre {paid_people} {'persona' if paid_people == 1 else 'personas'}"
        if settled
        else f"reunidos de {_short_mxn(progress.total_cents)}",
        "pct": progress.pct,
        "bar_pct": max(progress.pct, 2),
        "bar_color": BAR_COLORS["complete" if settled else "collecting"],
        "deposit_pct": 0 if settled else progress.deposit_pct,
        "deposit": _short_mxn(progress.deposit_cents),
    }
    if settled:
        notice = Notice(
            subject=f"Servicio cubierto: {service.deceased_name} ({service.folio})",
            preheader=f"Se reunieron {money['amount']}. No queda nada pendiente por cobrar.",
            chip=FuneralService.SETTLED,
            headline=f"El servicio de {service.deceased_name} quedó cubierto",
            lede=(
                "Entre la familia y quienes la acompañaron se cubrió el servicio. No queda nada pendiente por cobrar."
                if outside
                else "La familia terminó de cubrir el servicio. No queda nada pendiente por cobrar."
            ),
            facts=[
                Fact("Anticipo cubierto", _day(service.confirmed_at).capitalize(), _hour(service.confirmed_at)),
                Fact("Liquidado", _day(service.settled_at).capitalize(), _hour(service.settled_at)),
                *wake,
            ],
            list_title="Quién cooperó",
            list_rows=[(r.contributor.name, r.paid_cents) for r in rows if r.paid_cents > 0]
            + [(f"{g.name} (no es de la familia)" if not g.at_sala else g.name, g.amount_cents) for g in gifts],
            cta_label="Abrir el servicio",
        )
    else:
        pending_people = sum(1 for r in rows if r.pending_cents > 0)
        notice = Notice(
            subject=f"Servicio confirmado: {service.deceased_name} ({service.folio})",
            preheader=f"Se cubrió el anticipo de {money['deposit']}. Faltan {_short_mxn(progress.pending_cents)}.",
            chip=FuneralService.CONFIRMED,
            headline=f"El servicio de {service.deceased_name} quedó confirmado",
            lede="Ya se cubrió el anticipo. Lo que falta se sigue reuniendo por CoDi y te avisamos cuando quede cubierto.",
            facts=[
                Fact("Anticipo", money["deposit"], "cubierto"),
                Fact(
                    "Falta por cobrar",
                    _short_mxn(progress.pending_cents),
                    f"{pending_people} {'persona' if pending_people == 1 else 'personas'} sin cooperar" if pending_people else "",
                ),
                *wake,
            ],
            list_title="Todavía no cooperan (monto sugerido)",
            list_rows=[(r.contributor.name, r.pending_cents) for r in rows if r.pending_cents > 0],
            cta_label="Abrir el servicio",
        )
    notice.money = money
    notice.folio = service.folio
    notice.home = service.home
    notice.candle_states = [r.candle for r in rows]
    notice.candles_label = presenters.candles_label(rows) if people else ""
    notice.cta_url = absolute(service.get_absolute_url())
    return render(notice)


def test_notice(home: FuneralHome) -> Email:
    return render(
        Notice(
            subject=f"Correo de prueba de {home.name}",
            preheader="Así te llegarán los avisos de cada servicio.",
            chip="test",
            headline="Los avisos por correo ya funcionan",
            lede=(
                "Te escribiremos aquí cuando una familia cubra el anticipo y cuando el servicio quede cubierto, "
                "con lo que se ha reunido y quién no ha cooperado todavía."
            ),
            candle_states=["lit", "lit", "kindling", "waiting", "unlit"],
            candles_label="Cada vela es un familiar: se enciende cuando coopera",
            home=home,
            cta_label="Ir al panel",
            cta_url=absolute(reverse("dashboard")),
        )
    )
