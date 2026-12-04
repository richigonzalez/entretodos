"""Domain models. Money is always stored as integer cents (MXN)."""

from __future__ import annotations

import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from . import crypto


def new_token() -> str:
    return secrets.token_urlsafe(24)


class FuneralHome(models.Model):
    """Tenant. Each funeral home connects its own pey account: EntreTodos never holds money."""

    name = models.CharField("nombre comercial", max_length=120)
    phone = models.CharField("teléfono", max_length=20, blank=True)
    email = models.EmailField("correo", blank=True)
    address = models.CharField("dirección", max_length=255, blank=True)
    default_deposit_pct = models.PositiveSmallIntegerField("anticipo predeterminado (%)", default=30)
    push_expiration_minutes = models.PositiveSmallIntegerField("vigencia de la solicitud al celular (min)", default=30)
    qr_expiration_hours = models.PositiveSmallIntegerField("vigencia del QR (horas)", default=72)
    allow_card = models.BooleanField("permitir pago con tarjeta (link de pago)", default=True)
    coordinator_can_edit = models.BooleanField("el coordinador puede agregar familiares", default=True)
    # The shared demo account: nobody can replace its pey key, so the jury's real charges keep working.
    connection_locked = models.BooleanField("conexión fija (cuenta de demostración)", default=False)
    # When the demo's fictional data was last brought up to date; null for every real funeral home.
    demo_clock_at = models.DateTimeField(null=True, blank=True)
    pey_api_key_enc = models.TextField(blank=True, default="")
    pey_webhook_secret_enc = models.TextField(blank=True, default="")
    webhook_token = models.CharField(max_length=64, unique=True, default=new_token)
    pey_key_validated_at = models.DateTimeField(null=True, blank=True)
    last_webhook_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name

    @property
    def pey_api_key(self) -> str:
        return crypto.decrypt(self.pey_api_key_enc)

    @pey_api_key.setter
    def pey_api_key(self, value: str) -> None:
        self.pey_api_key_enc = crypto.encrypt(value.strip())

    @property
    def pey_webhook_secret(self) -> str:
        return crypto.decrypt(self.pey_webhook_secret_enc)

    @pey_webhook_secret.setter
    def pey_webhook_secret(self, value: str) -> None:
        self.pey_webhook_secret_enc = crypto.encrypt(value.strip())

    @property
    def is_connected(self) -> bool:
        return bool(self.pey_api_key_enc)

    @property
    def connection_state(self) -> str:
        if not settings.PEY_LIVE:
            return "simulated"
        if not self.pey_api_key_enc:
            return "disconnected"
        if not self.pey_webhook_secret_enc or not self.last_webhook_at:
            return "unverified"
        return "connected"


class Membership(models.Model):
    OWNER = "owner"
    ADVISOR = "advisor"
    ROLES = [(OWNER, "Dueño"), (ADVISOR, "Asesor")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membership")
    home = models.ForeignKey(FuneralHome, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=ROLES, default=ADVISOR)

    def __str__(self) -> str:
        return f"{self.user} @ {self.home}"


class Package(models.Model):
    home = models.ForeignKey(FuneralHome, on_delete=models.CASCADE, related_name="packages")
    name = models.CharField("nombre", max_length=120)
    description = models.CharField("descripción", max_length=255, blank=True)
    price_cents = models.BigIntegerField("precio (centavos)")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["price_cents"]

    def __str__(self) -> str:
        return self.name


class FuneralService(models.Model):
    DRAFT = "draft"
    COLLECTING = "collecting"
    CONFIRMED = "confirmed"
    SETTLED = "settled"
    CANCELLED = "cancelled"
    STATUSES = [
        (DRAFT, "Borrador"),
        (COLLECTING, "En cobro"),
        (CONFIRMED, "Confirmado"),
        (SETTLED, "Liquidado"),
        (CANCELLED, "Cancelado"),
    ]
    SPLIT_EQUAL = "equal"
    SPLIT_CUSTOM = "custom"
    SPLITS = [(SPLIT_EQUAL, "Partes iguales"), (SPLIT_CUSTOM, "Montos personalizados")]
    TYPES = [
        ("cremacion", "Cremación"),
        ("inhumacion", "Inhumación"),
        ("velacion", "Velación"),
        ("traslado", "Traslado"),
        ("otro", "Otro"),
    ]

    home = models.ForeignKey(FuneralHome, on_delete=models.CASCADE, related_name="services")
    folio = models.CharField(max_length=20)
    advisor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    deceased_name = models.CharField("nombre de la persona fallecida", max_length=150)
    service_type = models.CharField("tipo de servicio", max_length=20, choices=TYPES, default="cremacion")
    wake_location = models.CharField("lugar de la velación", max_length=200, blank=True)
    wake_starts_at = models.DateTimeField("inicio de la velación", null=True, blank=True)
    notes_for_family = models.TextField("mensaje para la familia", blank=True)
    total_cents = models.BigIntegerField(default=0)
    deposit_required_cents = models.BigIntegerField(default=0)
    payment_deadline_at = models.DateTimeField("fecha límite del anticipo", null=True, blank=True)
    settle_by_at = models.DateTimeField("liquidar antes de", null=True, blank=True)
    split_mode = models.CharField(max_length=10, choices=SPLITS, default=SPLIT_EQUAL)
    status = models.CharField(max_length=12, choices=STATUSES, default=DRAFT)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    show_names_to_family = models.BooleanField(default=True)
    show_amounts_to_family = models.BooleanField(default=False)
    family_token = models.CharField(max_length=64, unique=True, default=new_token)
    # Public link and wake-room screen for people outside the family who want to cooperate.
    guest_token = models.CharField(max_length=64, unique=True, default=new_token)
    is_test = models.BooleanField(default=False, help_text="Servicio interno para la prueba de conexión con pey.")
    is_demo = models.BooleanField(default=False, help_text="Datos ficticios de la demostración: nunca se le cobra a nadie.")
    # The jury's service: anyone can pay it, nobody can edit, cancel or mark it paid by hand.
    payments_only = models.BooleanField("solo acepta pagos (servicio del jurado)", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["home", "folio"], name="unique_folio_per_home")]

    def __str__(self) -> str:
        return f"{self.folio} · {self.deceased_name}"

    def get_absolute_url(self) -> str:
        return reverse("service_detail", args=[self.pk])

    @property
    def paid_cents(self) -> int:
        return self.payments.aggregate(t=Sum("amount_cents"))["t"] or 0

    @property
    def is_open(self) -> bool:
        return self.status in (self.DRAFT, self.COLLECTING, self.CONFIRMED)

    @property
    def settle_by_ahead(self):
        """ "Liquidar antes de", only while it is still ahead: a past date is no longer a useful hint."""
        return self.settle_by_at if self.settle_by_at and self.settle_by_at > timezone.now() else None

    @property
    def counted_cents(self) -> int:
        """What counts toward the total: payments minus anything that went over it."""
        return self.payments.aggregate(t=Sum("applied_to_share_cents"))["t"] or 0

    @property
    def pending_cents(self) -> int:
        return max(0, self.total_cents - self.paid_cents)

    def get_family_url(self) -> str:
        return reverse("family_page", args=[self.family_token])

    def get_guest_url(self) -> str:
        return reverse("guest_page", args=[self.guest_token])

    def get_sala_url(self) -> str:
        return reverse("sala_page", args=[self.guest_token])

    def coordinator(self) -> Contributor | None:
        return self.contributors.filter(role=Contributor.COORDINATOR).first()

    def family(self):
        """Relatives only: people outside the family who cooperated are kept apart."""
        return self.contributors.exclude(role=Contributor.GUEST)


class LineItem(models.Model):
    service = models.ForeignKey(FuneralService, on_delete=models.CASCADE, related_name="line_items")
    description = models.CharField(max_length=200)
    amount_cents = models.BigIntegerField()

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.description


class Contributor(models.Model):
    COORDINATOR = "coordinator"
    CONTRIBUTOR = "contributor"
    GUEST = "guest"
    ROLES = [(COORDINATOR, "Coordinador"), (CONTRIBUTOR, "Familiar"), (GUEST, "Otra persona")]

    service = models.ForeignKey(FuneralService, on_delete=models.CASCADE, related_name="contributors")
    name = models.CharField("nombre", max_length=120)
    relationship = models.CharField("parentesco", max_length=60, blank=True)
    phone_enc = models.TextField(blank=True, default="")
    phone_last4 = models.CharField(max_length=4, blank=True, default="")
    email = models.EmailField(blank=True)
    role = models.CharField(max_length=12, choices=ROLES, default=CONTRIBUTOR)
    share_cents = models.BigIntegerField(default=0)  # suggested amount ("lo sugerido"); for a guest, what they chose
    custom_share_cents = models.BigIntegerField(null=True, blank=True)
    excused = models.BooleanField(default=False)
    message = models.CharField("unas palabras para la familia", max_length=280, blank=True)
    token = models.CharField(max_length=64, unique=True, default=new_token)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-role", "id"]  # coordinator first

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self) -> str:
        return reverse("contributor_page", args=[self.token])

    @property
    def phone(self) -> str:
        return crypto.decrypt(self.phone_enc)

    @phone.setter
    def phone(self, value: str) -> None:
        self.phone_enc = crypto.encrypt(value)
        self.phone_last4 = value[-4:] if value else ""

    @property
    def phone_masked(self) -> str:
        return f"••••••{self.phone_last4}" if self.phone_last4 else ""

    @property
    def paid_cents(self) -> int:
        """Everything this person gave, including any part that went over the service total."""
        return self.payments.aggregate(t=Sum("amount_cents"))["t"] or 0

    @property
    def is_coordinator(self) -> bool:
        return self.role == self.COORDINATOR

    @property
    def is_guest(self) -> bool:
        return self.role == self.GUEST

    @property
    def pending_cents(self) -> int:
        """What is still suggested to this person: nothing once they gave any amount."""
        return 0 if self.paid_cents > 0 else max(0, self.share_cents)


class PaymentRequest(models.Model):
    PUSH = "codi_push"
    QR = "codi_qr"
    LINK = "payment_link"
    CHANNELS = [(PUSH, "Solicitud CoDi al celular"), (QR, "QR CoDi"), (LINK, "Link de pago")]
    PENDING = "pending"
    PAID = "paid"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    FAILED = "failed"
    STATUSES = [(PENDING, "Pendiente"), (PAID, "Pagada"), (EXPIRED, "Vencida"), (SUPERSEDED, "Reemplazada"), (FAILED, "Falló")]

    service = models.ForeignKey(FuneralService, on_delete=models.CASCADE, related_name="requests")
    contributor = models.ForeignKey(Contributor, null=True, blank=True, on_delete=models.SET_NULL, related_name="requests")
    channel = models.CharField(max_length=14, choices=CHANNELS)
    amount_cents = models.BigIntegerField()
    concept = models.CharField(max_length=40)
    num_ref = models.CharField(max_length=7)
    status = models.CharField(max_length=12, choices=STATUSES, default=PENDING)
    expires_at = models.DateTimeField(null=True, blank=True)
    pey_transaction_id = models.CharField(max_length=40, blank=True, db_index=True)
    pey_codi_id = models.CharField(max_length=40, blank=True)
    pey_qr_id = models.CharField(max_length=40, blank=True, db_index=True)
    qr_string = models.TextField(blank=True)
    pey_payment_link_id = models.CharField(max_length=40, blank=True, db_index=True)
    payment_link_url = models.URLField(max_length=500, blank=True)
    error_message = models.CharField(max_length=255, blank=True)
    created_by = models.CharField(max_length=20, default="staff")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.get_channel_display()} {self.amount_cents / 100:.2f} ({self.status})"

    @property
    def is_live(self) -> bool:
        return self.status == self.PENDING and (self.expires_at is None or self.expires_at > timezone.now())

    @property
    def channel_phrase(self) -> str:
        """How the channel reads inside a sentence: "con código QR"."""
        return {self.PUSH: "solicitud CoDi al celular", self.QR: "código QR", self.LINK: "tarjeta"}[self.channel]


class Payment(models.Model):
    WEBHOOK = "webhook"
    RECONCILIATION = "reconciliation"
    MANUAL = "manual"
    SOURCES = [(WEBHOOK, "Webhook pey"), (RECONCILIATION, "Conciliación"), (MANUAL, "Registro manual")]
    METHODS = [("codi", "CoDi"), ("card", "Tarjeta"), ("cash", "Efectivo"), ("transfer", "Transferencia")]

    service = models.ForeignKey(FuneralService, on_delete=models.CASCADE, related_name="payments")
    contributor = models.ForeignKey(Contributor, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    request = models.ForeignKey(PaymentRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    source = models.CharField(max_length=16, choices=SOURCES)
    method = models.CharField(max_length=10, choices=METHODS, default="codi")
    # NULL (not "") for manual payments so the partial unique constraint below only covers pey payments.
    pey_transaction_id = models.CharField(max_length=40, null=True, blank=True)  # noqa: DJ001
    amount_cents = models.BigIntegerField()
    fee_cents = models.BigIntegerField(default=0)
    # The part that counts toward the service total, and anything above it (to return or credit).
    applied_to_share_cents = models.BigIntegerField(default=0)
    excess_cents = models.BigIntegerField(default=0)
    paid_at = models.DateTimeField(default=timezone.now)
    tracking_key = models.CharField(max_length=40, blank=True)
    num_ref = models.CharField(max_length=10, blank=True)
    payer_bank = models.CharField(max_length=10, blank=True)
    payer_clabe_last4 = models.CharField(max_length=4, blank=True)
    reference = models.CharField("referencia", max_length=120, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    receipt_number = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["pey_transaction_id"], condition=Q(pey_transaction_id__isnull=False), name="unique_pey_transaction"
            )
        ]

    def __str__(self) -> str:
        return self.receipt_number or f"Pago {self.pk}"


class WebhookEvent(models.Model):
    home = models.ForeignKey(FuneralHome, on_delete=models.CASCADE, related_name="webhook_events")
    webhook_id = models.CharField(max_length=191, unique=True)
    event_type = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, default="processing")
    error = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self) -> str:
        return f"{self.event_type} {self.webhook_id}"


class Activity(models.Model):
    service = models.ForeignKey(FuneralService, on_delete=models.CASCADE, related_name="activities")
    actor = models.CharField(max_length=120)
    action = models.CharField(max_length=40)
    message = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.message


class SeedMarker(models.Model):
    """Records which version of fixture data (the demo) is loaded, so deploys reseed only when it changes."""

    name = models.CharField(max_length=40, unique=True)
    version = models.PositiveIntegerField()
    applied_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.name} v{self.version}"
