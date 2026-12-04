"""Adds "liquidar antes de" and moves payments to the suggested-amount model.

Before, a payment above a relative's share was counted as "de más". Now anyone may give more
or less than suggested: only what goes over the service total is set aside to return. This
recounts every existing payment in the order it arrived.
"""

from django.db import migrations, models


def recount(apps, schema_editor):
    from funerals import domain  # pure functions, no models: safe to use from a migration

    FuneralService = apps.get_model("funerals", "FuneralService")
    Contributor = apps.get_model("funerals", "Contributor")
    Payment = apps.get_model("funerals", "Payment")
    for service in FuneralService.objects.all().iterator():
        counted = 0
        given: dict[int, int] = {}
        for payment in Payment.objects.filter(service=service).order_by("paid_at", "id"):
            room = max(0, service.total_cents - counted)
            applied = min(max(0, payment.amount_cents), room)
            excess = payment.amount_cents - applied
            counted += applied
            if payment.contributor_id:
                given[payment.contributor_id] = given.get(payment.contributor_id, 0) + payment.amount_cents
            if (payment.applied_to_share_cents, payment.excess_cents) != (applied, excess):
                Payment.objects.filter(pk=payment.pk).update(applied_to_share_cents=applied, excess_cents=excess)
        # Recompute what is suggested to each relative under the new rules, so links and
        # WhatsApp messages do not keep showing amounts from the old model.
        people = list(Contributor.objects.filter(service=service))
        members = [
            domain.Member(
                id=c.pk,
                is_coordinator=c.role == "coordinator",
                excused=c.excused,
                paid_cents=given.get(c.pk, 0),
                current_share_cents=c.share_cents,
                custom_share_cents=c.custom_share_cents,
            )
            for c in people
        ]
        shares = domain.compute_shares(service.total_cents, members, service.split_mode, counted)
        for c in people:
            if shares.get(c.pk, 0) != c.share_cents:
                Contributor.objects.filter(pk=c.pk).update(share_cents=shares.get(c.pk, 0))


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
