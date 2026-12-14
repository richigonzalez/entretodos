"""Application services: the only place that changes money-related state.

Every payment goes through record_payment(), which is idempotent per pey transaction and
recomputes the service under a row lock.
"""

from __future__ import annotations

import logging
import smtplib
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from pey.client import PeyClient, PeyError, PeyUnavailable
from pey.simulated import SimulatedPeyClient, is_simulated, simulated_id
from pey.webhooks import PaymentEvent, from_transaction

from . import domain, emails
from .models import Activity, Contributor, FuneralHome, FuneralService, LineItem, Payment, PaymentRequest

log = logging.getLogger(__name__)

PUSH_COOLDOWN = timedelta(minutes=10)
PUSH_DAILY_LIMIT = 3
EXPIRY_GRACE = timedelta(seconds=60)
RESYNC_AFTER = timedelta(seconds=30)
LINK_RESYNC_WINDOW = timedelta(hours=24)
DEMO_REF_PREFIX = "demo-"
DEMO_CLOCK_STEP = timedelta(minutes=10)
JURY_ROUND_GRACE = timedelta(minutes=15)
TEST_CHARGE_CENTS = 1
SALA_QR_LIFETIME = timedelta(hours=4)
SALA_QR_RENEW_BEFORE = timedelta(minutes=2)
PEY_MIN_QR_LIFETIME = timedelta(seconds=360)
# Below this, the wake-room screen stops showing the open-amount QR (where nobody can be capped)
# and shows the cooperation link instead, which never takes more than what is missing.
SALA_OPEN_QR_FLOOR_CENTS = 200_000
SALA = "sala"  # PaymentRequest.created_by for the wake-room screen's open-amount QR


class NotAllowed(Exception):
    """A business rule rejected the action. The message is safe to show to users."""


class DemoService(NotAllowed):
    """The action would charge someone, but the service is fictional demo data."""


DEMO_EXPLANATIONS = {
    "sala": "Esto es una demostración. En un servicio real, aquí aparece el código QR de CoDi para que cada quien escriba cuánto coopera.",
    "push": "Esto es una demostración. En un servicio real, aquí le llega al familiar la solicitud de cobro en la app de su banco.",
    "qr": "Esto es una demostración. En un servicio real, aquí aparece el código QR de CoDi para pagar desde cualquier banco.",
    "link": "Esto es una demostración. En un servicio real, aquí se abre el pago con tarjeta.",
}


def _refuse_demo(service: FuneralService, channel: str) -> None:
    if service.is_demo:
        raise DemoService(DEMO_EXPLANATIONS[channel])


class PaymentServiceDown(Exception):
    """pey could not be reached or rejected the request. The message is safe to show."""


def client_for(home: FuneralHome) -> PeyClient | SimulatedPeyClient:
    """The real pey client in production; a simulated one everywhere else, whatever key is stored."""
    if not settings.PEY_LIVE:
        return SimulatedPeyClient()
    if not home.is_connected:
        raise NotAllowed("La funeraria todavía no conecta su cuenta de pey.")
    return PeyClient(home.pey_api_key, base_url=settings.PEY_BASE_URL)


def log_activity(service: FuneralService, actor: str, action: str, message: str) -> None:
    Activity.objects.create(service=service, actor=actor[:120], action=action, message=message[:255])


# ---------------------------------------------------------------- services & shares


@dataclass
class NewService:
    deceased_name: str
    service_type: str
    lines: list[tuple[str, int]]
    deposit_pct: int
    deadline: datetime | None
    coordinator: tuple[str, str, str]
    people: list[tuple[str, str, str]]
    wake_location: str = ""
    wake_starts_at: datetime | None = None
    notes_for_family: str = ""
    settle_by: datetime | None = None


def next_folio(home: FuneralHome) -> str:
    prefix = domain.folio_prefix(home.name)
    count = FuneralService.objects.filter(home=home, is_test=False).count() + 1
    folio = f"{prefix}-{timezone.localdate().year % 100:02d}{count:03d}"
    while FuneralService.objects.filter(home=home, folio=folio).exists():
        count += 1
        folio = f"{prefix}-{timezone.localdate().year % 100:02d}{count:03d}"
    return folio


@transaction.atomic
def create_service(home: FuneralHome, user, data: NewService) -> FuneralService:
    total = sum(amount for _, amount in data.lines)
    if total <= 0:
        raise NotAllowed("Agrega al menos un concepto con monto.")
    service = FuneralService.objects.create(
        home=home,
        folio=next_folio(home),
        advisor=user,
        deceased_name=data.deceased_name,
        service_type=data.service_type,
        wake_location=data.wake_location,
        wake_starts_at=data.wake_starts_at,
        notes_for_family=data.notes_for_family,
        total_cents=total,
        deposit_required_cents=domain.deposit_from_pct(total, data.deposit_pct),
        payment_deadline_at=data.deadline,
        settle_by_at=data.settle_by,
    )
    LineItem.objects.bulk_create([LineItem(service=service, description=d, amount_cents=a) for d, a in data.lines])
    name, relationship, phone = data.coordinator
    add_contributor(service, name, relationship, phone, coordinator=True, recompute=False)
    for name, relationship, phone in data.people:
        add_contributor(service, name, relationship, phone, recompute=False)
    recompute_shares(service)
    log_activity(service, user.get_full_name() or user.get_username(), "created", f"Servicio creado por {domain.format_mxn(total)}.")
    return service


def add_contributor(
    service: FuneralService, name: str, relationship: str = "", phone: str = "", *, coordinator: bool = False, recompute: bool = True
) -> Contributor:
    contributor = Contributor(
        service=service,
        name=name.strip()[:120],
        relationship=relationship.strip()[:60],
        role=Contributor.COORDINATOR if coordinator else Contributor.CONTRIBUTOR,
    )
    normalized = domain.normalize_phone(phone) if phone else None
    if normalized:
        contributor.phone = normalized
    contributor.save()
    if recompute:
        recompute_shares(service)
    return contributor


def recompute_shares(service: FuneralService) -> dict[int, int]:
    """Recalculates what is suggested to each relative. Runs after every change and every payment."""
    contributors = list(service.family())
    given = {
        row["contributor"]: row["t"]
        for row in Payment.objects.filter(service=service, contributor__isnull=False).values("contributor").annotate(t=Sum("amount_cents"))
    }
    members = [
        domain.Member(
            id=c.pk,
            is_coordinator=c.is_coordinator,
            excused=c.excused,
            paid_cents=given.get(c.pk, 0),
            current_share_cents=c.share_cents,
            custom_share_cents=c.custom_share_cents,
        )
        for c in contributors
    ]
    shares = domain.compute_shares(service.total_cents, members, service.split_mode, service.counted_cents)
    for c in contributors:
        if c.share_cents != shares.get(c.pk, 0):
            c.share_cents = shares.get(c.pk, 0)
            c.save(update_fields=["share_cents"])
    return shares


def base_suggestions(service: FuneralService) -> dict[int, int]:
    """What each relative would be suggested before any money arrived (what staff edit by hand)."""
    members = [
        domain.Member(id=c.pk, is_coordinator=c.is_coordinator, excused=c.excused, custom_share_cents=c.custom_share_cents)
        for c in service.family()
    ]
    return domain.base_shares(service.total_cents, members, service.split_mode)


def set_custom_shares(service: FuneralService, amounts: dict[int, int], actor: str) -> None:
    with transaction.atomic():
        service.split_mode = FuneralService.SPLIT_CUSTOM
        service.save(update_fields=["split_mode"])
        for contributor in service.family():
            if contributor.pk in amounts and not contributor.is_coordinator:
                contributor.custom_share_cents = max(0, amounts[contributor.pk])
                contributor.save(update_fields=["custom_share_cents"])
        recompute_shares(service)
        log_activity(service, actor, "shares", "Se ajustó lo sugerido a cada quien.")


def set_excused(contributor: Contributor, excused: bool, actor: str) -> None:
    contributor.excused = excused
    contributor.save(update_fields=["excused"])
    recompute_shares(contributor.service)
    message = f"A {contributor.name} ya no se le sugiere un monto." if excused else f"A {contributor.name} se le vuelve a sugerir un monto."
    log_activity(contributor.service, actor, "excused", message)


def recompute_status(service: FuneralService, actor: str = "Sistema") -> str:
    paid = service.paid_cents
    new = domain.next_status(service.status, service.total_cents, service.deposit_required_cents, paid)
    if new == service.status:
        return new
    previous, service.status = service.status, new
    now = timezone.now()
    fields = ["status"]
    if new == FuneralService.CONFIRMED and not service.confirmed_at:
        service.confirmed_at = now
        fields.append("confirmed_at")
    if new == FuneralService.SETTLED:
        service.settled_at = service.settled_at or now
        service.confirmed_at = service.confirmed_at or now
        fields += ["settled_at", "confirmed_at"]
    service.save(update_fields=fields)
    messages = {
        FuneralService.COLLECTING: "El servicio está en cobro.",
        FuneralService.CONFIRMED: f"Se cubrió el anticipo y el servicio quedó confirmado ({domain.format_mxn(paid)}).",
        FuneralService.SETTLED: "El servicio quedó cubierto.",
    }
    log_activity(service, actor, new, messages.get(new, f"Estado: {previous} → {new}"))
    if new == FuneralService.SETTLED:
        # Nothing is missing any more: no screen, link or pending charge should keep asking.
        service.requests.filter(status=PaymentRequest.PENDING).update(status=PaymentRequest.SUPERSEDED)
    if new in (FuneralService.CONFIRMED, FuneralService.SETTLED):
        notify_staff(service, new)
    return new


def staff_recipients(home: FuneralHome) -> list[str]:
    demo_suffix = f"@{settings.DEMO_EMAIL_DOMAIN}"
    recipients: list[str] = []
    for membership in home.memberships.select_related("user").order_by("id"):  # stable: owner first
        email = membership.user.email.strip()
        if email.lower().endswith(demo_suffix):
            email = settings.DEMO_INBOX
        if email and email not in recipients:
            recipients.append(email)
    return recipients


def notify_staff(service: FuneralService, status: str) -> None:
    """Email the home's staff once the current transaction commits. Never raises."""
    if service.is_test:
        return
    recipients = staff_recipients(service.home)
    if not recipients:
        return
    email = emails.service_notice(service, status)
    transaction.on_commit(lambda: _send_staff_email(email, recipients))


def send_test_email(home: FuneralHome) -> list[str]:
    """Send a test notice to the home's staff right away. Returns who it went to."""
    recipients = staff_recipients(home)
    if not recipients:
        raise NotAllowed("Nadie del equipo tiene un correo donde recibir avisos.")
    if settings.EMAIL_BACKEND.endswith("console.EmailBackend"):
        raise NotAllowed("El envío de correos no está configurado; los avisos solo quedan en el registro del servidor.")
    try:
        emails.test_notice(home).message(recipients).send()
    except (smtplib.SMTPException, OSError) as exc:
        log.exception("Test email failed for home %s", home.pk)
        raise NotAllowed("El servidor de correo rechazó el envío. Revisa que el dominio esté verificado.") from exc
    return recipients


def _send_staff_email(email: emails.Email, recipients: list[str]) -> None:
    try:
        email.message(recipients).send()
    except (smtplib.SMTPException, OSError):
        log.exception("Could not email staff: %s", email.subject)


def cancel_service(service: FuneralService, actor: str) -> None:
    with transaction.atomic():
        service.status = FuneralService.CANCELLED
        service.save(update_fields=["status"])
        service.requests.filter(status=PaymentRequest.PENDING).update(status=PaymentRequest.SUPERSEDED)
        log_activity(service, actor, "cancelled", "Servicio cancelado. Los pagos recibidos quedan como saldo a devolver.")


# ---------------------------------------------------------------- payment requests


def _metadata(req: PaymentRequest) -> dict[str, str]:
    return {
        "et_home": str(req.service.home_id),
        "et_service": str(req.service_id),
        "et_contributor": str(req.contributor_id or ""),
        "et_request": str(req.pk),
    }


def _new_request(service: FuneralService, contributor: Contributor | None, channel: str, amount: int, actor: str) -> PaymentRequest:
    if not service.is_open:
        raise NotAllowed("Este servicio ya no recibe pagos.")
    req = PaymentRequest.objects.create(
        service=service,
        contributor=contributor,
        channel=channel,
        amount_cents=amount,
        concept=domain.concept(service.home.name, service.folio),
        num_ref="0",
        created_by=actor[:20],
    )
    req.num_ref = domain.num_ref(req.pk)
    req.save(update_fields=["num_ref"])
    return req


def _fail(req: PaymentRequest, exc: Exception) -> PaymentServiceDown:
    req.status = PaymentRequest.FAILED
    req.error_message = str(exc)[:255]
    req.save(update_fields=["status", "error_message"])
    log.warning("pey request failed", extra={"request": req.pk, "error": str(exc)})
    if isinstance(exc, PeyUnavailable):
        return PaymentServiceDown("El servicio de pagos no respondió. Inténtalo en unos segundos.")
    if req.channel == PaymentRequest.PUSH:
        if isinstance(exc, PeyError) and exc.type == "INVALID_PARAMETER":
            return PaymentServiceDown("No pudimos enviar la solicitud a ese número. Revisa que tenga CoDi activado en su app bancaria.")
        return PaymentServiceDown("No pudimos enviar la solicitud de cobro. Intenta con el código QR.")
    if req.channel == PaymentRequest.LINK:
        return PaymentServiceDown("El pago con tarjeta no está disponible en este momento. Paga con CoDi o con el código QR.")
    return PaymentServiceDown("No pudimos generar el código QR. Inténtalo de nuevo o paga desde la app de tu banco.")


MAX_CODI_CENTS = 100_000_000  # pey accepts CoDi charges up to $1,000,000.00


def contribution_amount(contributor: Contributor, amount_cents: int | None) -> int:
    """What this person will be charged: the amount they chose, or what is suggested to them.

    Nobody is held to the suggestion, but nobody can pay more than what is still missing: the money
    goes to the funeral home's account for one bill.
    """
    room = contributor.service.pending_cents
    if room <= 0:
        raise NotAllowed("El servicio ya está cubierto. Gracias por acompañar a la familia.")
    amount = contributor.pending_cents if amount_cents is None else amount_cents
    if amount <= 0:
        raise NotAllowed("Escribe con cuánto quieres cooperar.")
    if amount > room:
        if contributor.is_guest:  # someone outside the family never learns the family's balance
            raise NotAllowed("Esa cantidad es más de lo que falta para cubrir el servicio. Prueba con una cantidad menor.")
        raise NotAllowed(f"Lo más que puedes poner es {domain.format_mxn(room)}: es lo que falta para cubrir el servicio.")
    if amount > MAX_CODI_CENTS:
        raise NotAllowed(f"Con CoDi se puede pagar hasta {domain.format_mxn(MAX_CODI_CENTS)} por operación.")
    return amount


def request_push(contributor: Contributor, actor: str, phone: str | None = None, amount_cents: int | None = None) -> PaymentRequest:
    """Sends a CoDi request to the contributor's banking app (rate limited to avoid unsolicited charges)."""
    service = contributor.service
    _refuse_demo(service, "push")
    # The jury's links are shared by every judge: a number is used once and never kept,
    # so nobody can send a real charge to the phone the previous judge typed.
    shared = service.payments_only
    normalized = ""
    if phone:
        normalized = domain.normalize_phone(phone) or ""
        if not normalized:
            raise NotAllowed("Escribe un celular de 10 dígitos.")
        if not shared:
            contributor.phone = normalized
            contributor.save(update_fields=["phone_enc", "phone_last4"])
    elif shared:
        raise NotAllowed("Escribe tu celular de 10 dígitos.")
    target = normalized if shared else contributor.phone
    if not target:
        raise NotAllowed("Esta persona no tiene celular registrado.")
    amount = contribution_amount(contributor, amount_cents)

    now = timezone.now()
    recent = contributor.requests.filter(channel=PaymentRequest.PUSH, created_at__gte=now - timedelta(hours=24)).exclude(
        status=PaymentRequest.FAILED
    )
    if recent.count() >= PUSH_DAILY_LIMIT:
        other_way = "con el código QR" if shared else "con QR o tarjeta"
        raise NotAllowed(f"Ya enviamos 3 solicitudes a esta persona hoy. Comparte su enlace para que coopere {other_way}.")
    last = recent.first()
    if last and last.created_at > now - PUSH_COOLDOWN and last.is_live:
        minutes = int((last.created_at + PUSH_COOLDOWN - now).total_seconds() // 60) + 1
        raise NotAllowed(f"Acabamos de enviar una solicitud. Espera {minutes} min antes de reenviarla.")

    client = client_for(service.home)
    contributor.requests.filter(status=PaymentRequest.PENDING, channel=PaymentRequest.PUSH).update(status=PaymentRequest.SUPERSEDED)
    req = _new_request(service, contributor, PaymentRequest.PUSH, amount, actor)
    expiration = service.home.push_expiration_minutes * 60
    try:
        result = client.create_push(
            amount_cents=amount,
            phone=target,
            concept=req.concept,
            num_ref=req.num_ref,
            expiration_seconds=expiration,
            metadata=_metadata(req),
        )
    except (PeyError, PeyUnavailable) as exc:
        raise _fail(req, exc) from exc
    req.pey_transaction_id = result.transaction_id
    req.pey_codi_id = result.codi_id
    req.expires_at = now + timedelta(seconds=max(360, expiration))
    req.save(update_fields=["pey_transaction_id", "pey_codi_id", "expires_at"])
    if service.status == FuneralService.DRAFT:
        service.status = FuneralService.COLLECTING
        service.save(update_fields=["status"])
    who = contributor.name or "alguien que no dio su nombre"
    log_activity(service, actor, "push", f"Solicitud CoDi enviada a {who} por {domain.format_mxn(amount)}.")
    return req


def request_qr(
    service: FuneralService, actor: str, contributor: Contributor | None = None, amount_cents: int | None = None
) -> PaymentRequest:
    """Fixed-amount QR for a contributor, reused while it is still valid."""
    _refuse_demo(service, "qr")
    if contributor:
        amount = contribution_amount(contributor, amount_cents)
    else:
        amount = amount_cents or 0
        if amount <= 0:
            raise NotAllowed("No hay saldo pendiente.")
    if contributor:
        live = contributor.requests.filter(channel=PaymentRequest.QR, status=PaymentRequest.PENDING, amount_cents=amount).first()
        if live and live.is_live:
            return live
    client = client_for(service.home)
    req = _new_request(service, contributor, PaymentRequest.QR, amount, actor)
    expiration = service.home.qr_expiration_hours * 3600
    try:
        result = client.create_qr(
            amount_cents=amount, concept=req.concept, num_ref=req.num_ref, expiration_seconds=expiration, metadata=_metadata(req)
        )
    except (PeyError, PeyUnavailable) as exc:
        raise _fail(req, exc) from exc
    req.pey_qr_id = result.id
    req.qr_string = result.qr_string
    req.expires_at = timezone.now() + timedelta(seconds=expiration)
    req.save(update_fields=["pey_qr_id", "qr_string", "expires_at"])
    return req


def request_link(contributor: Contributor, actor: str, success_url: str, back_url: str, amount_cents: int | None = None) -> PaymentRequest:
    service = contributor.service
    _refuse_demo(service, "link")
    if not service.home.allow_card:
        raise NotAllowed("La funeraria no acepta pagos con tarjeta.")
    if service.payments_only:
        # A $1.00 card charge is below what card processors accept; the jury tests CoDi.
        raise NotAllowed("El servicio del jurado solo acepta pagos con CoDi.")
    amount = contribution_amount(contributor, amount_cents)
    live = contributor.requests.filter(channel=PaymentRequest.LINK, status=PaymentRequest.PENDING, amount_cents=amount).first()
    if live:
        return live
    client = client_for(service.home)
    req = _new_request(service, contributor, PaymentRequest.LINK, amount, actor)
    try:
        result = client.create_payment_link(
            amount_cents=amount, success_url=success_url, back_url=back_url, client_reference_id=str(req.pk), metadata=_metadata(req)
        )
    except (PeyError, PeyUnavailable) as exc:
        raise _fail(req, exc) from exc
    req.pey_payment_link_id = result.id
    req.payment_link_url = result.url
    req.save(update_fields=["pey_payment_link_id", "payment_link_url"])
    return req


# ---------------------------------------------------------------- people outside the family


def add_guest(service: FuneralService, name: str, amount_cents: int, message: str = "") -> Contributor:
    """Someone outside the family who wants to cooperate: they choose the amount, nothing is suggested."""
    if not service.is_open:
        raise NotAllowed("Este servicio ya no recibe cooperaciones.")
    if service.pending_cents <= 0:
        raise NotAllowed("El servicio ya está cubierto. Gracias por acompañar a la familia.")
    return Contributor.objects.create(
        service=service,
        name=name.strip()[:120],
        role=Contributor.GUEST,
        share_cents=max(0, amount_cents),
        message=message.strip()[:280],
    )


def sala_mode(service: FuneralService, now: datetime | None = None) -> str:
    """What the wake-room screen shows: "open" (CoDi QR, each person types the amount) or "link".

    The link (a QR to the cooperation page) caps every payment at what is missing, so the screen
    switches to it near the end, and once "liquidar antes de" is about to pass.
    """
    now = now or timezone.now()
    if service.payments_only:
        return "open"  # a fixed $1.00 QR: nobody can overpay
    if service.pending_cents < SALA_OPEN_QR_FLOOR_CENTS:
        return "link"
    if service.settle_by_at and service.settle_by_at - now < PEY_MIN_QR_LIFETIME + SALA_QR_RENEW_BEFORE:
        return "link"
    return "open"


def close_sala_qr(service: FuneralService) -> None:
    service.requests.filter(channel=PaymentRequest.QR, status=PaymentRequest.PENDING, created_by=SALA).update(
        status=PaymentRequest.SUPERSEDED
    )


def request_sala_qr(service: FuneralService) -> PaymentRequest:
    """The wake-room screen's CoDi QR: whoever scans it types the amount in their banking app.

    pey cannot cap an open amount, so the QR lives at most a few hours, never past "liquidar antes
    de", and the screen replaces it with the capped cooperation link near the end (sala_mode).
    Anything that still goes over the total is flagged for the funeral home to return. The jury's
    shared service shows a fixed $1.00 QR instead.
    """
    _refuse_demo(service, "sala")
    if not service.is_open or service.pending_cents <= 0:
        raise NotAllowed("El servicio ya está cubierto.")
    amount = min(100, service.pending_cents) if service.payments_only else 0
    now = timezone.now()
    live = (
        service.requests.filter(channel=PaymentRequest.QR, status=PaymentRequest.PENDING, created_by=SALA, contributor__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if live and live.is_live and live.expires_at and live.expires_at > now + SALA_QR_RENEW_BEFORE and live.amount_cents == amount:
        return live
    until = now + SALA_QR_LIFETIME
    if service.settle_by_at:
        until = max(min(until, service.settle_by_at), now + PEY_MIN_QR_LIFETIME)
    client = client_for(service.home)
    close_sala_qr(service)
    req = _new_request(service, None, PaymentRequest.QR, amount, SALA)
    seconds = int((until - now).total_seconds())
    try:
        result = client.create_qr(
            amount_cents=amount, concept=req.concept, num_ref=req.num_ref, expiration_seconds=seconds, metadata=_metadata(req)
        )
    except (PeyError, PeyUnavailable) as exc:
        raise _fail(req, exc) from exc
    req.pey_qr_id = result.id
    req.qr_string = result.qr_string
    req.expires_at = until
    req.save(update_fields=["pey_qr_id", "qr_string", "expires_at"])
    return req


# ---------------------------------------------------------------- payments


def _find_request(home: FuneralHome, event: PaymentEvent) -> PaymentRequest | None:
    qs = PaymentRequest.objects.select_related("service", "contributor").filter(service__home=home)
    req_id = event.meta("et_request")
    if req_id.isdigit():
        found = qs.filter(pk=int(req_id)).first()
        if found:
            return found
    if event.pey_ref:
        for field in ("pey_qr_id", "pey_transaction_id", "pey_payment_link_id"):
            found = qs.filter(**{field: event.pey_ref}).first()
            if found:
                return found
    return None


def record_payment(home: FuneralHome, event: PaymentEvent, source: str = Payment.WEBHOOK) -> Payment | None:
    """Applies a pey payment. Returns None for unknown payments; duplicates return the existing row."""
    existing = Payment.objects.filter(pey_transaction_id=event.transaction_id).first()
    if existing:
        return existing
    req = _find_request(home, event)
    if req is None:
        log.warning("Payment without matching request", extra={"transaction": event.transaction_id, "home": home.pk})
        return None

    try:
        with transaction.atomic():
            service = FuneralService.objects.select_for_update().get(pk=req.service_id)
            contributor = req.contributor
            applied, excess = domain.split_overflow(event.base_cents, service.counted_cents, service.total_cents)
            payment = Payment.objects.create(
                service=service,
                contributor=contributor,
                request=req,
                source=source,
                method="card" if event.method == "CARD" else "codi",
                pey_transaction_id=event.transaction_id,
                amount_cents=event.base_cents,
                fee_cents=event.fee_cents,
                applied_to_share_cents=applied,
                excess_cents=excess,
                paid_at=datetime.fromtimestamp(event.date_paid, tz=UTC) if event.date_paid else timezone.now(),
                tracking_key=event.tracking_key[:40],
                num_ref=event.num_ref[:10],
                payer_bank=event.payer_bank[:10],
                payer_clabe_last4=event.payer_clabe[-4:],
            )
            payment.receipt_number = f"{service.folio}-{payment.pk}"
            payment.save(update_fields=["receipt_number"])

            # The wake-room QR is scanned by many people: it stays open until it expires.
            multi_use = req.created_by == SALA and req.status == PaymentRequest.PENDING
            if not multi_use and req.status in (PaymentRequest.PENDING, PaymentRequest.EXPIRED, PaymentRequest.SUPERSEDED):
                req.status = PaymentRequest.PAID
                req.save(update_fields=["status"])

            amount = domain.format_mxn(event.base_cents)
            if contributor:
                who = contributor.name or "Alguien que prefirió no dar su nombre"
                note = f"{who} cooperó con {amount}" + (" (no es de la familia)" if contributor.is_guest else "")
            elif req.created_by == SALA:
                who, note = "Sala de velación", f"Alguien cooperó con {amount} desde la sala"
            else:
                who, note = "Familia", f"Llegó un pago de {amount} sin asignar a nadie"
            if excess:
                note += f"; {domain.format_mxn(excess)} rebasan el total y hay que devolverlos"
            log_activity(service, who, "payment", note + ".")
            if service.is_test:
                FuneralHome.objects.filter(pk=home.pk).update(pey_key_validated_at=timezone.now())
                req.service.home.pey_key_validated_at = timezone.now()
            elif service.status == FuneralService.CANCELLED:
                log_activity(
                    service,
                    "Sistema",
                    "refund_due",
                    f"Pago recibido en un servicio cancelado: devolver {domain.format_mxn(event.base_cents)}.",
                )
            else:
                recompute_shares(service)
                recompute_status(service)
    except IntegrityError:
        return Payment.objects.filter(pey_transaction_id=event.transaction_id).first()
    return payment


@transaction.atomic
def record_manual_payment(
    service: FuneralService, contributor: Contributor | None, amount_cents: int, method: str, reference: str, user
) -> Payment:
    if amount_cents <= 0:
        raise NotAllowed("El monto debe ser mayor a cero.")
    service = FuneralService.objects.select_for_update().get(pk=service.pk)
    applied, excess = domain.split_overflow(amount_cents, service.counted_cents, service.total_cents)
    payment = Payment.objects.create(
        service=service,
        contributor=contributor,
        source=Payment.MANUAL,
        method=method,
        amount_cents=amount_cents,
        applied_to_share_cents=applied,
        excess_cents=excess,
        reference=reference[:120],
        recorded_by=user,
    )
    payment.receipt_number = f"{service.folio}-{payment.pk}"
    payment.save(update_fields=["receipt_number"])
    actor = user.get_full_name() or user.get_username()
    log_activity(
        service,
        actor,
        "manual_payment",
        f"Pago en mostrador{f' de {contributor.name}' if contributor else ''}: "
        f"{domain.format_mxn(amount_cents)} en {payment.get_method_display().lower()}"
        + (f"; {domain.format_mxn(excess)} rebasan el total y hay que devolverlos." if excess else "."),
    )
    recompute_shares(service)
    recompute_status(service, actor)
    return payment


# ---------------------------------------------------------------- resync, expiry, reconciliation


def sync_request(req: PaymentRequest, client: PeyClient | SimulatedPeyClient | None = None) -> int:
    """Pulls payments for one request from pey. Returns how many new payments were recorded."""
    home = req.service.home
    if any(ref.startswith(DEMO_REF_PREFIX) for ref in (req.pey_transaction_id, req.pey_qr_id, req.pey_payment_link_id) if ref):
        return 0  # fictional demo data: pey has never seen these ids
    client = client or client_for(home)
    events: list[PaymentEvent] = []
    if req.channel == PaymentRequest.PUSH and req.pey_transaction_id:
        event = from_transaction(client.get_transaction(req.pey_transaction_id), req.pey_transaction_id)
        events = [event] if event else []
    elif req.channel == PaymentRequest.QR and req.pey_qr_id:
        items, _ = client.list_qr_transactions(req.pey_qr_id)
        events = [e for e in (from_transaction(i, req.pey_qr_id) for i in items) if e]
    elif req.channel == PaymentRequest.LINK and req.pey_payment_link_id:
        link = client.get_payment_link(req.pey_payment_link_id)
        for txn in link.get("transactions") or []:
            event = from_transaction(
                {**txn, "status": "PAID", "id": txn.get("transactionId"), "payableType": "PAYMENT_LINK"}, req.pey_payment_link_id
            )
            if event:
                events.append(event)
    req.last_synced_at = timezone.now()
    req.save(update_fields=["last_synced_at"])
    new = 0
    for event in events:
        before = Payment.objects.filter(pey_transaction_id=event.transaction_id).exists()
        if record_payment(home, event, Payment.RECONCILIATION) and not before:
            new += 1
    return new


def refresh_service(service: FuneralService) -> None:
    """Lazy maintenance on read: resync stale pending requests and expire old ones.

    There is no background worker on serverless hosting, so pages call this (throttled).
    """
    now = timezone.now()
    pending = service.requests.filter(status=PaymentRequest.PENDING).select_related("service__home")
    for req in pending:
        stale = req.last_synced_at is None or req.last_synced_at < now - RESYNC_AFTER
        expired = req.expires_at is not None and req.expires_at + EXPIRY_GRACE < now
        # Payment links never expire: only look them up while the payer is likely still at checkout.
        recent_link = req.channel == PaymentRequest.LINK and req.created_at > now - LINK_RESYNC_WINDOW
        if stale and settings.PEY_LIVE and service.home.is_connected and (expired or req.channel != PaymentRequest.LINK or recent_link):
            try:
                sync_request(req)
            except (PeyError, PeyUnavailable, NotAllowed) as exc:
                log.info("resync skipped: %s", exc)
            req.refresh_from_db()
        if expired and req.status == PaymentRequest.PENDING:
            req.status = PaymentRequest.EXPIRED
            req.save(update_fields=["status"])


def reconcile(home: FuneralHome, since: datetime, max_pages: int = 10) -> dict[str, int]:
    """Imports paid transactions that never arrived by webhook."""
    client = client_for(home)
    stats = {"seen": 0, "imported": 0, "unmatched": 0}
    token = None
    for _ in range(max_pages):
        items, token = client.list_transactions(token)
        older = False
        for item in items:
            created = int(item.get("dateCreated") or 0)
            if created and created < since.timestamp():
                older = True
                continue
            event = from_transaction(item)
            if not event:
                continue
            stats["seen"] += 1
            if Payment.objects.filter(pey_transaction_id=event.transaction_id).exists():
                continue
            if record_payment(home, event, Payment.RECONCILIATION):
                stats["imported"] += 1
            else:
                stats["unmatched"] += 1
        if older or not token:
            break
    return stats


def simulate_payment(req: PaymentRequest, amount_cents: int | None = None) -> Payment:
    """Outside production: pays a simulated request through the same path as a pey webhook.

    An open-amount QR (the wake-room screen) needs the amount the payer would have typed.
    """
    if settings.PEY_LIVE:
        raise NotAllowed("Los pagos simulados solo existen en staging.")
    reference = req.pey_qr_id or req.pey_transaction_id or req.pey_payment_link_id
    if not is_simulated(reference):
        raise NotAllowed("Este cobro no es simulado.")
    if not req.is_live:
        raise NotAllowed("Este cobro ya no está pendiente.")
    amount = req.amount_cents or (amount_cents or 0)
    if amount <= 0:
        raise NotAllowed("Escribe cuánto pagaría quien escanea el QR.")
    event = PaymentEvent(
        transaction_id=simulated_id(),
        source={PaymentRequest.QR: "qr", PaymentRequest.PUSH: "push"}.get(req.channel, "link"),
        base_cents=amount,
        fee_cents=0,
        gross_cents=amount,
        method="CARD" if req.channel == PaymentRequest.LINK else "CODI",
        date_paid=int(time.time()),
        pey_ref=reference,
        tracking_key="SIMULADO",
        num_ref=req.num_ref,
        payer_bank="simulado",
        metadata=_metadata(req),
    )
    payment = record_payment(req.service.home, event)
    if payment is None:  # pragma: no cover - record_payment finds the request by its own metadata
        raise NotAllowed("No encontramos el cobro.")
    return payment


def start_connection_test(home: FuneralHome) -> PaymentRequest:
    """One-centavo QR the funeral home pays to itself to verify key, webhook and bank account end to end.

    pey has no sandbox: tests run in production with real money, and it recommends $0.01.
    """
    service, _ = FuneralService.objects.get_or_create(
        home=home,
        folio="PRUEBA",
        defaults={
            "deceased_name": "Prueba de conexión",
            "total_cents": TEST_CHARGE_CENTS,
            "deposit_required_cents": TEST_CHARGE_CENTS,
            "is_test": True,
        },
    )
    service.status = FuneralService.COLLECTING
    service.save(update_fields=["status"])
    service.requests.filter(status=PaymentRequest.PENDING).update(status=PaymentRequest.SUPERSEDED)
    client = client_for(home)
    req = _new_request(service, None, PaymentRequest.QR, TEST_CHARGE_CENTS, "prueba")
    try:
        result = client.create_qr(
            amount_cents=TEST_CHARGE_CENTS,
            concept="Prueba de conexion EntreTodos",
            num_ref=req.num_ref,
            expiration_seconds=600,
            metadata=_metadata(req),
        )
    except (PeyError, PeyUnavailable) as exc:
        raise _fail(req, exc) from exc
    req.pey_qr_id = result.id
    req.qr_string = result.qr_string
    req.expires_at = timezone.now() + timedelta(minutes=10)
    req.save(update_fields=["pey_qr_id", "qr_string", "expires_at"])
    return req


# ---------------------------------------------------------------- keeping the demo usable


def advance_demo_clock(home: FuneralHome, now: datetime | None = None) -> timedelta | None:
    """Moves every date of the fictional demo forward by the time since it was last moved.

    The demo is seeded once, but the jury opens it days later: without this, wakes would read
    as past and the service "just opened" as a week old. Real payments are never touched; the
    jury's service only has its wake moved, so it always reads as upcoming.
    """
    now = now or timezone.now()
    with transaction.atomic():
        locked = FuneralHome.objects.select_for_update().get(pk=home.pk)
        if locked.demo_clock_at is None or now - locked.demo_clock_at < DEMO_CLOCK_STEP:
            return None
        delta = now - locked.demo_clock_at

        def later(*fields: str) -> dict:
            return {field: F(field) + delta for field in fields}  # NULL stays NULL

        demo = FuneralService.objects.filter(home=locked, is_demo=True)
        demo.update(**later("created_at", "wake_starts_at", "payment_deadline_at", "settle_by_at", "confirmed_at", "settled_at"))
        Contributor.objects.filter(service__in=demo).update(**later("created_at"))
        PaymentRequest.objects.filter(service__in=demo).update(**later("created_at", "expires_at", "last_synced_at"))
        Payment.objects.filter(service__in=demo).update(**later("paid_at", "created_at"))
        Activity.objects.filter(service__in=demo).update(**later("created_at"))
        FuneralService.objects.filter(home=locked, payments_only=True).update(**later("wake_starts_at", "settle_by_at"))
        locked.demo_clock_at = now
        locked.save(update_fields=["demo_clock_at"])
    return delta


def renew_jury_round(service: FuneralService, now: datetime | None = None) -> FuneralService | None:
    """Once the jury's service is fully paid, opens an identical one on the same links.

    The paid round keeps its payments and history under renamed links. Whoever paid last had
    JURY_ROUND_GRACE to see their receipt before the links move to the new round.
    """
    now = now or timezone.now()
    if not service.payments_only or service.status != FuneralService.SETTLED:
        return None
    if service.settled_at is None or service.settled_at > now - JURY_ROUND_GRACE:
        return None
    with transaction.atomic():
        old = FuneralService.objects.select_for_update().get(pk=service.pk)
        if old.family_token != service.family_token:
            return None  # another request already renewed it
        newer = FuneralService.objects.filter(home=old.home, payments_only=True, created_at__gt=old.created_at)
        if newer.exists():
            return None  # an older round reached through a kept link (a guest's receipt, "-rN" links): never renew it
        round_number = FuneralService.objects.filter(home=old.home, payments_only=True).count()
        suffix = f"-r{round_number}"
        people = list(old.family().order_by("id"))  # people outside the family are not carried over
        tokens = [person.token for person in people]
        family_token, guest_token = old.family_token, old.guest_token
        old.family_token = f"{family_token}{suffix}"
        old.guest_token = f"{guest_token}{suffix}"
        old.save(update_fields=["family_token", "guest_token"])
        for person in people:
            person.token = f"{person.token}{suffix}"
            person.save(update_fields=["token"])

        coordinator = next((p for p in people if p.role == Contributor.COORDINATOR), people[0])
        lines = [(item.description, item.amount_cents) for item in old.line_items.all()]
        deposit_pct = round(old.deposit_required_cents * 100 / old.total_cents) if old.total_cents else 30
        new = FuneralService.objects.create(
            home=old.home,
            folio=next_folio(old.home),
            advisor=old.advisor,
            deceased_name=old.deceased_name,
            service_type=old.service_type,
            wake_location=old.wake_location,
            wake_starts_at=old.wake_starts_at,
            settle_by_at=old.settle_by_at,
            notes_for_family=old.notes_for_family,
            total_cents=old.total_cents,
            deposit_required_cents=domain.deposit_from_pct(old.total_cents, deposit_pct),
            family_token=family_token,
            guest_token=guest_token,
            payments_only=True,
            status=FuneralService.COLLECTING,
        )
        LineItem.objects.bulk_create([LineItem(service=new, description=d, amount_cents=a) for d, a in lines])
        for person, token in zip(people, tokens, strict=True):
            Contributor.objects.create(
                service=new,
                name=person.name,
                relationship=person.relationship,
                role=Contributor.COORDINATOR if person is coordinator else Contributor.CONTRIBUTOR,
                token=token,
            )
        recompute_shares(new)
        log_activity(
            new, "EntreTodos", "created", f"Nueva ronda de prueba por {domain.format_mxn(new.total_cents)}: la anterior quedó cubierta."
        )
    return new
