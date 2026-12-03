"""Creates a demo funeral home with fictional data (no real phone numbers or accounts)."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone

from funerals import services
from funerals.models import Contributor, FuneralHome, Membership, Package

DEMO_EMAIL = "demo@entretodos.mx"
DEMO_HOME = "Funerales San Ángel"
# Fixed, public tokens so the demo links in the README keep working. They are not secrets.
DEMO_FAMILY_TOKEN = "demo-familia"  # noqa: S105
DEMO_CONTRIBUTOR_TOKEN = "demo-aportacion"  # noqa: S105


class Command(BaseCommand):
    help = "Crea la funeraria de demostración (idempotente). Usa --reset para recrearla."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Borra y vuelve a crear los datos de demostración.")

    # Demo data must not send staff notifications.
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    @transaction.atomic
    def handle(self, *args, **options):
        user_model = get_user_model()
        existing = user_model.objects.filter(username=DEMO_EMAIL).first()
        if existing and not options["reset"]:
            self.stdout.write("La demo ya existe; usa --reset para recrearla.")
            return
        if existing:
            membership = getattr(existing, "membership", None)
            if membership:
                membership.home.delete()
            existing.delete()

        password = os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(12)
        user = user_model.objects.create_user(
            username=DEMO_EMAIL, email=DEMO_EMAIL, password=password, first_name="Andrea", last_name="Solís"
        )
        home = FuneralHome.objects.create(
            name=DEMO_HOME, phone="5500000000", email=DEMO_EMAIL, address="Av. Ejemplo 100, Ciudad de México", default_deposit_pct=30
        )
        Membership.objects.create(user=user, home=home, role=Membership.OWNER)
        velacion = Package.objects.create(
            home=home, name="Velación y cremación", description="Capilla 24 h, urna básica, trámites", price_cents=2_800_000
        )
        Package.objects.create(home=home, name="Cremación directa", description="Traslado, cremación y urna", price_cents=1_850_000)
        Package.objects.create(
            home=home, name="Inhumación tradicional", description="Capilla, ataúd y traslado al panteón", price_cents=4_200_000
        )

        now = timezone.now()
        main = services.create_service(
            home,
            user,
            services.NewService(
                deceased_name="Rosa María Treviño Garza",
                service_type="cremacion",
                lines=[(velacion.name, velacion.price_cents)],
                deposit_pct=30,
                deadline=now + timedelta(hours=20),
                coordinator=("Laura Treviño", "hija", "5500000001"),
                people=[
                    ("Jorge Treviño", "hijo", "5500000002"),
                    ("Marta Garza", "hermana", "5500000003"),
                    ("Andrés Treviño", "nieto", ""),
                    ("Sofía Treviño", "nieta", ""),
                ],
                wake_location="Capilla 2, Funerales San Ángel",
                wake_starts_at=timezone.localtime(now + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0),
                notes_for_family="Gracias por acompañarnos. Entre todos es más ligero.",
            ),
        )
        main.family_token = DEMO_FAMILY_TOKEN
        main.save(update_fields=["family_token"])
        tokens = {"Laura Treviño": "demo-coordinadora", "Jorge Treviño": DEMO_CONTRIBUTOR_TOKEN, "Marta Garza": "demo-marta"}
        for contributor in main.contributors.all():
            if contributor.name in tokens:
                contributor.token = tokens[contributor.name]
                contributor.save(update_fields=["token"])
        for name, method in (("Laura Treviño", "transfer"), ("Marta Garza", "cash")):
            c = Contributor.objects.get(service=main, name=name)
            services.record_manual_payment(main, c, c.share_cents, method, "Demo", user)

        settled = services.create_service(
            home,
            user,
            services.NewService(
                deceased_name="Ernesto Villalobos Ruiz",
                service_type="inhumacion",
                lines=[("Inhumación tradicional", 4_200_000)],
                deposit_pct=30,
                deadline=None,
                coordinator=("Patricia Villalobos", "hija", "5500000004"),
                people=[("Raúl Villalobos", "hijo", ""), ("Elena Ruiz", "esposa", "")],
            ),
        )
        for c in settled.contributors.all():
            services.record_manual_payment(settled, c, c.share_cents, "transfer", "Demo", user)

        self.stdout.write(self.style.SUCCESS(f"Demo lista. Usuario: {DEMO_EMAIL}"))
        if not os.environ.get("DEMO_PASSWORD"):
            self.stdout.write(f"Contraseña generada: {password}")
