"""Adds "liquidar antes de" and moves payments to the suggested-amount model.

Before, a payment above a relative's share was counted as "de más". Now anyone may give more
or less than suggested: only what goes over the service total is set aside to return. This
recounts every existing payment in the order it arrived.
"""

from django.db import migrations, models


def recount(apps, schema_editor):
    FuneralService = apps.get_model("funerals", "FuneralService")
    Payment = apps.get_model("funerals", "Payment")
    for service in FuneralService.objects.all().iterator():
        counted = 0
        for payment in Payment.objects.filter(service=service).order_by("paid_at", "id"):
            room = max(0, service.total_cents - counted)
            applied = min(max(0, payment.amount_cents), room)
            excess = payment.amount_cents - applied
            counted += applied
            if (payment.applied_to_share_cents, payment.excess_cents) != (applied, excess):
                Payment.objects.filter(pk=payment.pk).update(applied_to_share_cents=applied, excess_cents=excess)


class Migration(migrations.Migration):
    dependencies = [
        ("funerals", "0008_rename_demo_mother"),
    ]

    operations = [
        migrations.AddField(
            model_name="funeralservice",
            name="settle_by_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="liquidar antes de"),
        ),
        migrations.RunPython(recount, migrations.RunPython.noop),
    ]
