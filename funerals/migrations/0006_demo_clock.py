"""Adds the demo clock and starts it for a demo seeded before it existed (production).

The demo's dates were written relative to the moment it was seeded. The jury's service is
created in that same run and never backdated, so its creation time is when the clock reads.
"""

from django.db import migrations, models

DEMO_EMAIL = "demo@entretodos.mx"
JURY_FAMILY_TOKEN = "jurado"  # noqa: S105 - public demo link, not a secret


def start_clock(apps, schema_editor):
    FuneralHome = apps.get_model("funerals", "FuneralHome")
    FuneralService = apps.get_model("funerals", "FuneralService")
    for home in FuneralHome.objects.filter(email=DEMO_EMAIL, memberships__user__username=DEMO_EMAIL, demo_clock_at__isnull=True):
        jury = FuneralService.objects.filter(home=home, family_token=JURY_FAMILY_TOKEN).first()
        if jury is not None:
            FuneralHome.objects.filter(pk=home.pk).update(demo_clock_at=jury.created_at)


class Migration(migrations.Migration):
    dependencies = [("funerals", "0005_flag_existing_jury_demo")]

    operations = [
        migrations.AddField(model_name="funeralhome", name="demo_clock_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.RunPython(start_clock, migrations.RunPython.noop),
    ]
