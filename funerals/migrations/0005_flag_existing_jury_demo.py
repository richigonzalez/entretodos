"""Turns on the demo locks for data seeded before they existed (demo v4 in production).

Production never reseeds on deploy, so without this its jury service and demo home would
stay editable. Matching is by the seed's fixed values; other homes are never touched.
"""

from django.db import migrations

DEMO_EMAIL = "demo@entretodos.mx"
JURY_FAMILY_TOKEN = "jurado"  # noqa: S105 - public demo link, not a secret


def flag(apps, schema_editor):
    FuneralHome = apps.get_model("funerals", "FuneralHome")
    FuneralService = apps.get_model("funerals", "FuneralService")
    homes = FuneralHome.objects.filter(email=DEMO_EMAIL, memberships__user__username=DEMO_EMAIL)
    # No deadline either: the jury pays over several days and a past date would read as overdue.
    jury = FuneralService.objects.filter(home__in=homes, family_token=JURY_FAMILY_TOKEN)
    jury.update(payments_only=True, payment_deadline_at=None)
    jury.filter(status="draft").update(status="collecting")  # its links are already out: it is collecting, not a draft
    homes.update(connection_locked=True)


class Migration(migrations.Migration):
    dependencies = [("funerals", "0004_demo_locks")]

    operations = [migrations.RunPython(flag, migrations.RunPython.noop)]
