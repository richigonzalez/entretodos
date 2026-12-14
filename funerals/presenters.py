"""View-model helpers: progress figures, share messages, QR images and PDF receipts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

import qrcode
from django.utils import timezone
from django.utils.html import escape
from fpdf import FPDF
from qrcode.image.svg import SvgPathImage

from . import domain
from .models import Contributor, FuneralService, Payment, PaymentRequest


@dataclass(frozen=True)
class Progress:
    total_cents: int
    paid_cents: int
    deposit_cents: int

    @property
    def pending_cents(self) -> int:
        return max(0, self.total_cents - self.paid_cents)

    @property
    def pct(self) -> int:
        if self.total_cents <= 0:
            return 0
        return min(100, int(self.paid_cents * 100 / self.total_cents))

    @property
    def deposit_pct(self) -> int:
        if self.total_cents <= 0:
            return 0
        return min(100, round(self.deposit_cents * 100 / self.total_cents))

    @property
    def deposit_met(self) -> bool:
        return self.paid_cents >= self.deposit_cents and self.paid_cents > 0

    @property
    def deposit_missing_cents(self) -> int:
        return max(0, self.deposit_cents - self.paid_cents)


def progress_for(service: FuneralService) -> Progress:
    return Progress(service.total_cents, service.paid_cents, service.deposit_required_cents)


@dataclass(frozen=True)
class ContributorRow:
    contributor: Contributor
    paid_cents: int  # everything this person gave
    pending_cents: int  # what is still suggested to them: nothing once they gave any amount
    state: str  # paid | waiting | pending | excused
    live_request_channel: str = ""

    @property
    def candle(self) -> str:
        """Veladora state: lit once they cooperated with any amount, ember while a charge waits."""
        return {"paid": "lit", "waiting": "waiting", "pending": "unlit", "excused": "unlit"}[self.state]

    @property
    def state_label(self) -> str:
        return {
            "paid": "Cooperó",
            "waiting": "Solicitud enviada",
            "pending": "Aún no coopera",
            "excused": "Sin monto sugerido",
        }[self.state]


def contributor_rows(service: FuneralService) -> list[ContributorRow]:
    contributors = list(service.family())
    paid: dict[int, int] = {}
    for p in Payment.objects.filter(service=service, contributor__isnull=False).values("contributor_id", "amount_cents"):
        paid[p["contributor_id"]] = paid.get(p["contributor_id"], 0) + p["amount_cents"]
    live: dict[int, str] = {}
    # Only a request sent to their phone means "waiting": a QR someone opened and never paid does not.
    for req in service.requests.filter(status="pending", channel=PaymentRequest.PUSH, contributor__isnull=False).order_by("created_at"):
        if req.is_live:
            live[req.contributor_id] = req.channel
    rows = []
    for c in contributors:
        p = paid.get(c.pk, 0)
        pending = 0 if p > 0 else max(0, c.share_cents)
        if p > 0:
            state = "paid"
        elif c.pk in live:
            state = "waiting"
        elif c.excused:
            state = "excused"
        else:
            state = "pending"
        rows.append(ContributorRow(c, p, pending, state, live.get(c.pk, "")))
    return rows


def candles(
    rows: list[ContributorRow], *, me: Contributor | None = None, show_names: bool = True, show_amounts: bool = False
) -> list[dict]:
    """One veladora per relative who takes part; names and amounts only when the family allows it."""
    out = []
    for row in rows:
        if row.state == "excused" and not row.paid_cents:
            continue
        mine = me is not None and row.contributor.pk == me.pk
        name = ""
        if mine:
            name = "Tú"
        elif show_names:
            name = row.contributor.name.split()[0]
        detail = ""
        if show_amounts and row.paid_cents:
            detail = domain.format_mxn(row.paid_cents).removesuffix(".00")
        out.append({"key": row.contributor.pk, "state": row.candle, "name": name, "detail": detail, "mine": mine})
    return out


def unsuggested_cents(service: FuneralService, rows: list[ContributorRow]) -> int:
    """What is missing but suggested to nobody: someone gave less, and shortfalls are never pushed onto others."""
    if not service.is_open:
        return 0
    return max(0, service.pending_cents - sum(r.pending_cents for r in rows))


def candles_label(rows: list[ContributorRow]) -> str:
    active = [r for r in rows if r.state != "excused"]
    lit = sum(1 for r in active if r.state == "paid")
    return f"{lit} de {len(active)} familiares ya cooperaron"


@dataclass(frozen=True)
class OutsideGift:
    """A cooperation from someone outside the family: by link (with their name) or at the wake-room screen."""

    name: str
    amount_cents: int
    message: str
    paid_at: datetime
    at_sala: bool


def outside_gifts(service: FuneralService) -> list[OutsideGift]:
    gifts = []
    for p in service.payments.select_related("contributor", "request").order_by("-paid_at"):
        c = p.contributor
        if c is not None and c.is_guest:
            gifts.append(
                OutsideGift(c.name or "Alguien que prefirió no dar su nombre", p.amount_cents, c.message, p.paid_at, at_sala=False)
            )
        elif c is None and p.request is not None and p.request.created_by == "sala":
            gifts.append(OutsideGift("En la sala de velación", p.amount_cents, "", p.paid_at, at_sala=True))
    return gifts


def outside_people(gifts: list[OutsideGift], service: FuneralService) -> int:
    """How many people outside the family cooperated: a guest who paid twice counts once."""
    named = service.payments.filter(contributor__role=Contributor.GUEST).values("contributor").distinct().count()
    return named + sum(1 for g in gifts if g.at_sala)


def people_who_cooperated(service: FuneralService) -> int:
    """Relatives and others who gave something; each payment at the wake-room screen counts as one person."""
    named = service.payments.filter(contributor__isnull=False).values("contributor").distinct().count()
    at_sala = service.payments.filter(contributor__isnull=True, request__created_by="sala").count()
    return named + at_sala


def guest_message(service: FuneralService, url: str) -> str:
    return (
        f"Si quieres acompañar a la familia de {service.deceased_name} con una cooperación para el servicio, "
        f"puedes hacerlo aquí desde la app de tu banco, con lo que quieras: {url}"
    )


def share_message(contributor: Contributor, url: str) -> str:
    service = contributor.service
    lines = [
        f"Hola {contributor.name.split()[0]}.",
        f"Estamos cooperando entre todos para el servicio de {service.deceased_name}.",
    ]
    if contributor.pending_cents > 0:
        lines.append(
            f"Lo sugerido para ti es {domain.format_mxn(contributor.pending_cents)}, pero puedes poner más o menos, lo que puedas."
        )
    lines.append(f"Puedes cooperar desde la app de tu banco con CoDi aquí: {url}")
    return " ".join(lines)


def whatsapp_url(text: str, phone: str = "") -> str:
    target = f"52{phone}" if re.fullmatch(r"\d{10}", phone or "") else ""
    return f"https://wa.me/{target}?text={quote(text)}"


def qr_svg(data: str, label: str = "Código QR de CoDi") -> str:
    """Inline SVG (no external image request), sized by CSS."""
    image = qrcode.make(data, image_factory=SvgPathImage, box_size=10, border=2)
    svg = image.to_string(encoding="unicode")
    svg = re.sub(r' width="[^"]+" height="[^"]+"', "", svg, count=1)
    return svg.replace("<svg ", f'<svg role="img" aria-label="{escape(label)}" class="qr-svg" ', 1)


def _latin1(text: str) -> str:
    return text.encode("latin-1", "replace").decode("latin-1")


def receipt_pdf(payment: Payment) -> bytes:
    """Simple A5 receipt. It is a payment acknowledgement, not a CFDI."""
    service = payment.service
    home = service.home
    paid_at = timezone.localtime(payment.paid_at)
    pdf = FPDF(format=(148, 210))  # A5 in mm
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()
    pdf.set_title(_latin1(f"Comprobante {payment.receipt_number}"))
    pdf.set_draw_color(91, 63, 122)
    pdf.set_line_width(0.6)
    pdf.rect(8, 8, 132, 194)
    pdf.set_line_width(0.2)
    pdf.rect(10, 10, 128, 190)

    pdf.set_text_color(43, 34, 51)
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_xy(16, 18)
    pdf.cell(116, 8, _latin1(home.name), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_x(16)
    contact = " | ".join(x for x in [home.phone, home.email] if x)
    pdf.cell(116, 5, _latin1(contact), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(8)
    pdf.set_x(16)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(116, 6, _latin1("Comprobante de pago"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(16)
    pdf.set_font("Helvetica", "B", 24)
    pdf.cell(116, 12, _latin1(domain.format_mxn(payment.amount_cents) + " MXN"), new_x="LMARGIN", new_y="NEXT")

    rows = [
        ("Folio", payment.receipt_number),
        ("Servicio", f"{service.folio}  {service.deceased_name}"),
        ("Cooperó", payment.contributor.name if payment.contributor else "Sin asignar"),
        ("Fecha", paid_at.strftime("%d/%m/%Y %H:%M")),
        ("Forma de pago", payment.get_method_display()),
    ]
    if payment.tracking_key:
        rows.append(("Clave de rastreo", payment.tracking_key))
    if payment.payer_clabe_last4:
        rows.append(("Cuenta de origen", f"terminacion {payment.payer_clabe_last4}"))
    if payment.reference:
        rows.append(("Referencia", payment.reference))

    pdf.ln(6)
    for label, value in rows:
        pdf.set_x(16)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(110, 100, 120)
        pdf.cell(38, 7, _latin1(label))
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(43, 34, 51)
        pdf.multi_cell(78, 7, _latin1(str(value)), new_x="LMARGIN", new_y="NEXT")

    pdf.set_xy(16, 176)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(110, 100, 120)
    pdf.multi_cell(
        116,
        4,
        _latin1(
            "El pago se depositó directamente en la cuenta de la funeraria. "
            "Este comprobante no es una factura; solicítala a la funeraria si la necesitas."
        ),
    )
    return bytes(pdf.output())
