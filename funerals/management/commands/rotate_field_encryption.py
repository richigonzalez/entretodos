"""Rewrites every encrypted column with the first FIELD_ENCRYPTION_KEY.

Run it after adding or changing FIELD_ENCRYPTION_KEY (keep the previous key in
FIELD_ENCRYPTION_KEY_FALLBACKS until this finishes). Safe to run more than once.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from funerals import crypto
from funerals.models import Contributor, FuneralHome

COLUMNS = [(FuneralHome, ("pey_api_key_enc", "pey_webhook_secret_enc")), (Contributor, ("phone_enc",))]


class Command(BaseCommand):
    help = "Vuelve a cifrar las llaves de pey y los celulares con la llave de cifrado actual."

    def handle(self, *args, **options):
        total = 0
        with transaction.atomic():
            for model, fields in COLUMNS:
                for row in model.objects.select_for_update().only("pk", *fields).iterator():
                    changed = {f: crypto.rotate(getattr(row, f)) for f in fields if getattr(row, f)}
                    if changed:
                        model.objects.filter(pk=row.pk).update(**changed)
                        total += 1
        self.stdout.write(self.style.SUCCESS(f"Registros recifrados: {total}"))
