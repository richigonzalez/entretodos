"""People outside the family can cooperate: a public link and a wake-room screen per service."""

import secrets

from django.db import migrations, models

import funerals.models


# The demo's public links are fixed so the README and the jury's instructions keep working.
FIXED = {"jurado": "jurado", "demo-familia": "demo"}


def token_for(service) -> str:
    fixed = FIXED.get(service.family_token) if (service.payments_only or service.is_demo) else None
    return fixed or secrets.token_urlsafe(24)


OLD_JURY_NOTE = "Servicio de prueba para el jurado: cada parte es de $1.00 y se cobra de verdad con CoDi."
NEW_JURY_NOTE = "Servicio de prueba para el jurado: a cada quien se le sugiere $1.00 y se cobra de verdad con CoDi."


def fill_guest_tokens(apps, schema_editor):
    FuneralService = apps.get_model("funerals", "FuneralService")
    for service in FuneralService.objects.filter(guest_token__isnull=True).iterator():
        FuneralService.objects.filter(pk=service.pk).update(guest_token=token_for(service))
    # The jury's note still said "cada parte": amounts are now suggestions.
    FuneralService.objects.filter(payments_only=True, notes_for_family=OLD_JURY_NOTE).update(notes_for_family=NEW_JURY_NOTE)


class Migration(migrations.Migration):
    # Postgres refuses to ALTER a table with pending trigger events, which the data step leaves
    # inside a single transaction (staging failed with exactly that). Each step commits on its own.
    atomic = False

    dependencies = [
        ("funerals", "0009_settle_by_and_overflow"),
    ]

    operations = [
        migrations.AddField(
            model_name="funeralservice",
            name="guest_token",
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.RunPython(fill_guest_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="funeralservice",
            name="guest_token",
            field=models.CharField(default=funerals.models.new_token, max_length=64, unique=True),
        ),
        migrations.AddField(
            model_name="contributor",
            name="message",
            field=models.CharField(blank=True, max_length=280, verbose_name="unas palabras para la familia"),
        ),
        migrations.AlterField(
            model_name="contributor",
            name="role",
            field=models.CharField(
                choices=[("coordinator", "Coordinador"), ("contributor", "Familiar"), ("guest", "Otra persona")],
                default="contributor",
                max_length=12,
            ),
        ),
        migrations.AlterField(
            model_name="contributor",
            name="share_cents",
            field=models.BigIntegerField(default=0),
        ),
    ]
