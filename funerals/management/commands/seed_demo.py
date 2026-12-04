"""Demo funeral home with fictional data: names, phones (55 0000 00xx) and accounts are made up.

Reseeds only when DEMO_VERSION changes (or with --reset) and keeps the demo home's pey connection
(API key, webhook secret and webhook URL token), so a deploy never breaks a connected demo.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone

from funerals import domain, services
from funerals.models import (
    Activity,
    Contributor,
    FuneralHome,
    FuneralService,
    Membership,
    Package,
    Payment,
    PaymentRequest,
    SeedMarker,
)
from pey.webhooks import PaymentEvent

DEMO_VERSION = 7
DEMO_EMAIL = "demo@entretodos.mx"
DEMO_HOME = "Funerales San Ángel"
# Fixed, public tokens so the demo links in the README keep working. They are not secrets.
DEMO_FAMILY_TOKEN = "demo-familia"  # noqa: S105
DEMO_CONTRIBUTOR_TOKEN = "demo-aportacion"  # noqa: S105
DEMO_GUEST_TOKEN = "demo"  # noqa: S105 - cooperation link and wake-room screen
# The jury's service charges for real: one peso per person, paid with CoDi into the demo home's account.
JURY_FAMILY_TOKEN = "jurado"  # noqa: S105
JURY_GUEST_TOKEN = "jurado"  # noqa: S105 - a different field from the family token
JURY_SHARE_CENTS = 100
JURY_PEOPLE = [
    ("Ofelia Ramos", "hija"),
    ("Arturo Ramos", "hijo"),
    ("Beatriz Quintero", "hermana"),
    ("Daniel Ramos", "nieto"),
    ("Estela Ramos", "nieta"),
    ("Fernando Quintero", "sobrino"),
    ("Gabriela Ramos", "nieta"),
    ("Hugo Quintero", "sobrino"),
    ("Isabel Ramos", "nuera"),
    ("Joaquín Ramos", "nieto"),
    ("Karla Quintero", "sobrina"),
    ("Luis Ramos", "yerno"),
]

KEEP_FROM_PREVIOUS_HOME = ("pey_api_key_enc", "pey_webhook_secret_enc", "webhook_token", "pey_key_validated_at", "last_webhook_at")


@dataclass
class Person:
    name: str
    relationship: str
    phone: str = ""


class Seeder:
    def __init__(self, home: FuneralHome, user) -> None:
        self.home = home
        self.user = user
        self.now = timezone.now()
        self.mark = self.now
        self.counter = 0

    def service(
        self,
        deceased: str,
        service_type: str,
        lines: list[tuple[str, int]],
        coordinator: Person,
        people: list[Person],
        *,
        days_ago: float = 0,
        deposit_pct: int = 30,
        wake: tuple[str, datetime] | None = None,
        notes: str = "",
        demo: bool = True,
        deadline: bool = True,
    ) -> FuneralService:
        service = services.create_service(
            self.home,
            self.user,
            services.NewService(
                deceased_name=deceased,
                service_type=service_type,
                lines=lines,
                deposit_pct=deposit_pct,
                deadline=self.now - timedelta(days=days_ago) + timedelta(hours=20) if deadline else None,
                coordinator=(coordinator.name, coordinator.relationship, coordinator.phone),
                people=[(p.name, p.relationship, p.phone) for p in people],
                wake_location=wake[0] if wake else "",
                wake_starts_at=wake[1] if wake else None,
                notes_for_family=notes,
            ),
        )
        service.is_demo = demo
        service.save(update_fields=["is_demo"])
        self.backdate(service, days_ago)
        return service

    def backdate(self, service: FuneralService, days_ago: float) -> None:
        if days_ago <= 0:
            return
        when = self.now - timedelta(days=days_ago)
        FuneralService.objects.filter(pk=service.pk).update(created_at=when)
        Activity.objects.filter(service=service).update(created_at=when)

    def at(self, service: FuneralService, name: str) -> Contributor:
        return service.contributors.get(name=name)

    def manual(self, service: FuneralService, who: str | None, cents: int, method: str = "transfer", hours_ago: float = 0) -> Payment:
        self.mark = timezone.now()
        contributor = self.at(service, who) if who else None
        reference = {"cash": "Pago en mostrador", "transfer": "SPEI desde su banco"}.get(method, "")
        payment = services.record_manual_payment(service, contributor, cents, method, reference, self.user)
        self._move(payment, hours_ago)
        return payment

    def codi(self, service: FuneralService, who: str, cents: int, channel: str = PaymentRequest.PUSH, hours_ago: float = 0) -> Payment:
        """A payment that goes through the same path as a real pey webhook."""
        self.mark = timezone.now()
        contributor = self.at(service, who)
        self.counter += 1
        req = PaymentRequest.objects.create(
            service=service,
            contributor=contributor,
            channel=channel,
            amount_cents=cents,
            concept=domain.concept(self.home.name, service.folio),
            num_ref=domain.num_ref(self.counter),
            created_by="demo",
            expires_at=self.now + timedelta(hours=1),
        )
        ref = f"demo-{channel}-{self.counter}"
        req.pey_qr_id = ref if channel == PaymentRequest.QR else ""
        req.pey_transaction_id = ref if channel == PaymentRequest.PUSH else ""
        req.pey_payment_link_id = ref if channel == PaymentRequest.LINK else ""
        req.save()
        is_card = channel == PaymentRequest.LINK
        fee = round(cents * 0.036) if is_card else 0
        paid_at = self.now - timedelta(hours=hours_ago)
        event = PaymentEvent(
            transaction_id=f"demo-txn-{secrets.token_hex(6)}",
            source={"codi_push": "push", "codi_qr": "qr", "payment_link": "link"}[channel],
            base_cents=cents,
            fee_cents=fee,
            gross_cents=cents + fee,
            method="CARD" if is_card else "CODI",
            date_paid=int(paid_at.timestamp()),
            pey_ref=ref,
            tracking_key="" if is_card else f"DEMO{secrets.randbelow(10**10):010d}",
            num_ref=req.num_ref,
            payer_clabe="" if is_card else f"00000000000000{secrets.randbelow(10**4):04d}",
            payer_bank="" if is_card else "DEMO",
            metadata={"et_request": str(req.pk)},
        )
        payment = services.record_payment(self.home, event)
        self._move(payment, hours_ago)
        return payment

    def sala(self, service: FuneralService, cents: int, hours_ago: float = 0) -> Payment:
        """Someone scanned the wake-room screen and typed this amount in their banking app."""
        self.mark = timezone.now()
        self.counter += 1
        req = PaymentRequest.objects.create(
            service=service,
            channel=PaymentRequest.QR,
            amount_cents=0,
            concept=domain.concept(self.home.name, service.folio),
            num_ref=domain.num_ref(self.counter),
            created_by=services.SALA,
            pey_qr_id=f"demo-sala-{self.counter}",
            expires_at=self.now + timedelta(hours=1),
        )
        paid_at = self.now - timedelta(hours=hours_ago)
        event = PaymentEvent(
            transaction_id=f"demo-txn-{secrets.token_hex(6)}",
            source="qr",
            base_cents=cents,
            fee_cents=0,
            gross_cents=cents,
            method="CODI",
            date_paid=int(paid_at.timestamp()),
            pey_ref=req.pey_qr_id,
            tracking_key=f"DEMO{secrets.randbelow(10**10):010d}",
            num_ref=req.num_ref,
            payer_clabe=f"00000000000000{secrets.randbelow(10**4):04d}",
            payer_bank="DEMO",
            metadata={"et_request": str(req.pk)},
        )
        payment = services.record_payment(self.home, event)
        self._move(payment, hours_ago)
        return payment

    def waiting_push(self, service: FuneralService, who: str, minutes_ago: int = 4) -> PaymentRequest:
        contributor = self.at(service, who)
        self.counter += 1
        req = PaymentRequest.objects.create(
            service=service,
            contributor=contributor,
            channel=PaymentRequest.PUSH,
            amount_cents=contributor.pending_cents,
            concept=domain.concept(self.home.name, service.folio),
            num_ref=domain.num_ref(self.counter),
            created_by="demo",
            pey_transaction_id=f"demo-pending-{self.counter}",
            # Long expiry so the "waiting" state stays visible in the demo.
            expires_at=self.now + timedelta(days=5),
        )
        PaymentRequest.objects.filter(pk=req.pk).update(created_at=self.now - timedelta(minutes=minutes_ago))
        FuneralService.objects.filter(pk=service.pk, status=FuneralService.DRAFT).update(status=FuneralService.COLLECTING)
        services.log_activity(service, "Andrea Solís", "push", f"Solicitud CoDi enviada a {contributor.name}.")
        return req

    def _move(self, payment: Payment, hours_ago: float) -> None:
        """Backdates the payment and the activity lines it produced, so timelines read naturally."""
        if not hours_ago:
            return
        when = self.now - timedelta(hours=hours_ago)
        Payment.objects.filter(pk=payment.pk).update(paid_at=when)
        Activity.objects.filter(service_id=payment.service_id, created_at__gte=self.mark).update(created_at=when)


class Command(BaseCommand):
    help = "Crea la funeraria de demostración. Solo recarga si cambió la versión de la demo o con --reset."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Borra y vuelve a crear los datos de demostración.")

    # Demo data must not send staff notifications.
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    @transaction.atomic
    def handle(self, *args, **options):
        user_model = get_user_model()
        existing = user_model.objects.filter(username=DEMO_EMAIL).first()
        current = SeedMarker.objects.filter(name="demo").first()
        up_to_date = current is not None and current.version >= DEMO_VERSION
        if existing and up_to_date and not options["reset"]:
            self.stdout.write(f"La demo v{DEMO_VERSION} ya existe; usa --reset para recrearla.")
            return

        kept: dict = {}
        if existing:
            membership = getattr(existing, "membership", None)
            if membership:
                kept = {field: getattr(membership.home, field) for field in KEEP_FROM_PREVIOUS_HOME}
                membership.home.delete()
            existing.delete()

        password = os.environ.get("DEMO_PASSWORD", "")
        generated = not password and settings.DEBUG
        if generated:
            password = secrets.token_urlsafe(12)
        user = user_model.objects.create_user(
            username=DEMO_EMAIL, email=DEMO_EMAIL, password=password or None, first_name="Andrea", last_name="Solís"
        )
        home = FuneralHome(
            name=DEMO_HOME, phone="5500000000", email=DEMO_EMAIL, address="Av. Ejemplo 100, Ciudad de México", default_deposit_pct=30
        )
        for field, value in kept.items():
            setattr(home, field, value)
        home.save()
        Membership.objects.create(user=user, home=home, role=Membership.OWNER)

        packages = {
            name: Package.objects.create(home=home, name=name, description=desc, price_cents=price)
            for name, desc, price in [
                ("Velación y cremación", "Capilla 24 h, urna básica, trámites", 2_800_000),
                ("Cremación directa", "Traslado, cremación y urna", 1_850_000),
                ("Inhumación tradicional", "Capilla, ataúd y traslado al panteón", 4_200_000),
                ("Velación en domicilio", "Equipo de velación, cafetería y traslado", 1_250_000),
            ]
        }
        price = {name: p.price_cents for name, p in packages.items()}
        seed = Seeder(home, user)
        now = seed.now
        evening = timezone.localtime(now + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)

        # 1. The main demo: a family halfway through, every payment channel represented.
        main = seed.service(
            "Rosa María Garza de Treviño",
            "cremacion",
            [("Velación y cremación", price["Velación y cremación"]), ("Arreglo floral de cempasúchil", 350_000)],
            Person("Laura Treviño", "hija", "5500000001"),
            [
                Person("Jorge Treviño", "hijo", "5500000002"),
                Person("Marta Garza", "hermana", "5500000003"),
                Person("Andrés Treviño", "nieto", "5500000004"),
                Person("Sofía Treviño", "nieta", "5500000005"),
                Person("Tomás Garza", "sobrino", "5500000006"),
                Person("Elena Ruiz", "cuñada"),
            ],
            days_ago=0.2,
            wake=("Capilla 2, Funerales San Ángel", evening),
            notes="Gracias por acompañarnos. Entre todos es más ligero.",
        )
        FuneralService.objects.filter(pk=main.pk).update(
            family_token=DEMO_FAMILY_TOKEN, guest_token=DEMO_GUEST_TOKEN, settle_by_at=evening + timedelta(hours=16)
        )
        main.refresh_from_db()
        tokens = {"Laura Treviño": "demo-coordinadora", "Jorge Treviño": DEMO_CONTRIBUTOR_TOKEN, "Marta Garza": "demo-marta"}
        for name, token in tokens.items():
            Contributor.objects.filter(service=main, name=name).update(token=token)
        services.set_excused(seed.at(main, "Elena Ruiz"), True, "Laura Treviño")
        share = seed.at(main, "Laura Treviño").share_cents
        seed.manual(main, "Laura Treviño", share, "transfer", hours_ago=4)
        seed.codi(main, "Marta Garza", share, PaymentRequest.PUSH, hours_ago=3)
        seed.codi(main, "Tomás Garza", share, PaymentRequest.LINK, hours_ago=2)
        seed.codi(main, "Sofía Treviño", 200_000, PaymentRequest.QR, hours_ago=1)
        # People outside the family: by link with their name and words, and at the wake-room screen.
        services.add_guest(main, "Patricia Ríos", 100_000, "Rosa María siempre nos recibió con un café. Un abrazo a toda la familia.")
        seed.codi(main, "Patricia Ríos", 100_000, PaymentRequest.PUSH, hours_ago=0.8)
        services.add_guest(main, "Compañeros de trabajo de Jorge", 250_000, "Con cariño, de parte de todo el equipo.")
        seed.codi(main, "Compañeros de trabajo de Jorge", 250_000, PaymentRequest.QR, hours_ago=0.6)
        seed.sala(main, 60_000, hours_ago=0.4)
        seed.sala(main, 40_000, hours_ago=0.2)
        seed.waiting_push(main, "Andrés Treviño")

        # 2. Just started: links sent, first CoDi request pending.
        lupita = seed.service(
            "Guadalupe Ochoa Ramírez",
            "inhumacion",
            [("Inhumación tradicional", price["Inhumación tradicional"]), ("Misa de cuerpo presente", 250_000)],
            Person("Ramón Ochoa", "hijo", "5500000011"),
            [
                Person("Teresa Ochoa", "hija", "5500000012"),
                Person("Javier Ochoa", "hijo", "5500000013"),
                Person("Irene Ramírez", "hermana"),
            ],
            days_ago=0.05,
            wake=("Capilla 1, Funerales San Ángel", evening + timedelta(hours=2)),
        )
        seed.waiting_push(lupita, "Teresa Ochoa", minutes_ago=2)

        # 3. Draft: captured, nothing sent yet.
        seed.service(
            "Miguel Ángel Cárdenas Soto",
            "cremacion",
            [("Cremación directa", price["Cremación directa"])],
            Person("Patricia Soto", "esposa", "5500000021"),
            [Person("Diego Cárdenas", "hijo", "5500000022"), Person("Ana Cárdenas", "hija", "5500000023")],
            days_ago=0.01,
        )

        # 4. Confirmed with a custom split and one overpayment.
        carmen = seed.service(
            "Carmen Elizondo Ruiz",
            "velacion",
            [("Velación en domicilio", price["Velación en domicilio"]), ("Cafetería y pan dulce", 180_000)],
            Person("Héctor Ruiz", "hijo", "5500000031"),
            [Person("Silvia Ruiz", "hija", "5500000032"), Person("Rodrigo Ruiz", "nieto", "5500000033")],
            days_ago=1.5,
        )
        services.set_custom_shares(
            carmen, {seed.at(carmen, "Silvia Ruiz").pk: 500_000, seed.at(carmen, "Rodrigo Ruiz").pk: 200_000}, "Andrea Solís"
        )
        seed.codi(carmen, "Silvia Ruiz", 500_000, PaymentRequest.QR, hours_ago=30)
        seed.codi(carmen, "Rodrigo Ruiz", 250_000, PaymentRequest.PUSH, hours_ago=26)

        # 5. Settled this month, mixed channels.
        ernesto = seed.service(
            "Ernesto Villalobos Ruiz",
            "inhumacion",
            [("Inhumación tradicional", price["Inhumación tradicional"])],
            Person("Patricia Villalobos", "hija", "5500000041"),
            [
                Person("Raúl Villalobos", "hijo", "5500000042"),
                Person("Elena Ruiz", "esposa", "5500000043"),
                Person("Mario Villalobos", "hermano"),
            ],
            days_ago=2.5,
        )
        for i, c in enumerate(ernesto.contributors.order_by("id")):
            if c.phone_last4:
                seed.codi(ernesto, c.name, c.share_cents, PaymentRequest.PUSH if i % 2 else PaymentRequest.QR, hours_ago=50 - i * 3)
            else:
                seed.manual(ernesto, c.name, c.share_cents, "cash", hours_ago=40)

        # 6. Settled last month.
        socorro = seed.service(
            "Socorro Mendoza Pérez",
            "cremacion",
            [("Cremación directa", price["Cremación directa"])],
            Person("Alicia Mendoza", "hija", "5500000051"),
            [Person("Fernando Mendoza", "hijo", "5500000052")],
            days_ago=35,
        )
        for c in socorro.contributors.all():
            seed.codi(socorro, c.name, c.share_cents, PaymentRequest.QR, hours_ago=35 * 24 - 5)

        # 7. Cancelled after one payment arrived: shows the refund note.
        javier = seed.service(
            "Javier Huerta Lozano",
            "cremacion",
            [("Velación y cremación", price["Velación y cremación"])],
            Person("Claudia Huerta", "hermana", "5500000061"),
            [Person("Luis Huerta", "hermano", "5500000062")],
            days_ago=4,
        )
        services.cancel_service(javier, "Andrea Solís")
        seed.codi(javier, "Luis Huerta", 300_000, PaymentRequest.PUSH, hours_ago=90)

        # 8. For the jury: real CoDi charges of $1.00 per person, no phones, so anyone pays with QR or their own number.
        jury = seed.service(
            "Rosario Quintero Ávila",
            "cremacion",
            [("Prueba de cobro real con CoDi", JURY_SHARE_CENTS * len(JURY_PEOPLE))],
            Person(*JURY_PEOPLE[0]),
            [Person(name, relationship) for name, relationship in JURY_PEOPLE[1:]],
            wake=("Capilla 3, Funerales San Ángel", evening + timedelta(hours=1)),
            notes="Servicio de prueba para el jurado: a cada quien se le sugiere $1.00 y se cobra de verdad con CoDi.",
            demo=False,
            deadline=False,  # it stays open for the whole judging period
        )
        FuneralService.objects.filter(pk=jury.pk).update(
            family_token=JURY_FAMILY_TOKEN, guest_token=JURY_GUEST_TOKEN, payments_only=True, status=FuneralService.COLLECTING
        )
        # Fixed pey connection, and fictional dates that keep moving with the calendar (see advance_demo_clock).
        FuneralHome.objects.filter(pk=home.pk).update(connection_locked=True, demo_clock_at=now)
        for n, contributor in enumerate(jury.contributors.order_by("id"), start=1):
            Contributor.objects.filter(pk=contributor.pk).update(token=f"jurado-{n}")

        SeedMarker.objects.update_or_create(name="demo", defaults={"version": DEMO_VERSION})
        self.stdout.write(self.style.SUCCESS(f"Demo v{DEMO_VERSION} lista. Usuario: {DEMO_EMAIL}"))
        if generated:
            # Only on a developer's machine (DEBUG): build logs must never contain a password.
            self.stdout.write(f"Contraseña generada: {password}")
        elif not password:
            self.stdout.write("Sin DEMO_PASSWORD: la cuenta de demostración no puede entrar hasta que la definas.")
        else:
            self.stdout.write("Contraseña tomada de DEMO_PASSWORD.")
