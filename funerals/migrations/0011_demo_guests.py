"""Shows people outside the family on the production demo, which is never reseeded.

Staging and local get the same four cooperations from seed_demo (DEMO_VERSION 7). Production keeps
its demo data, so this adds them to the fictional main service only: two people by link, with
their words, and two scans of the wake-room screen. Nothing is charged: the ids are fictional and
the demo service refuses every real charge.
"""

from datetime import timedelta

from django.db import migrations
from django.db.models import Sum
from django.utils import timezone

GIFTS = [
    # name, words, cents, channel, hours ago
    ("Patricia Ríos", "Rosa María siempre nos recibió con un café. Un abrazo a toda la familia.", 100_000, "codi_push", 0.8),
    ("Compañeros de trabajo de Jorge", "Con cariño, de parte de todo el equipo.", 250_000, "codi_qr", 0.6),
    ("", "", 60_000, "sala", 0.4),
    ("", "", 40_000, "sala", 0.2),
]


def add_guests(apps, schema_editor):
    from funerals import domain  # pure functions, no models: safe to use from a migration

    FuneralService = apps.get_model("funerals", "FuneralService")
    Contributor = apps.get_model("funerals", "Contributor")
    PaymentRequest = apps.get_model("funerals", "PaymentRequest")
    Payment = apps.get_model("funerals", "Payment")
    Activity = apps.get_model("funerals", "Activity")

    service = FuneralService.objects.filter(family_token="demo-familia", is_demo=True).select_related("home").first()
    if service is None or Contributor.objects.filter(service=service, role="guest").exists():
        return
    now = timezone.now()
    counted = Payment.objects.filter(service=service).aggregate(t=Sum("applied_to_share_cents"))["t"] or 0
    for n, (name, words, cents, channel, hours_ago) in enumerate(GIFTS, start=1):
        at_sala = channel == "sala"
        guest = None
        if not at_sala:
            guest = Contributor.objects.create(service=service, name=name, role="guest", share_cents=cents, message=words)
        req = PaymentRequest.objects.create(
            service=service,
            contributor=guest,
            channel="codi_qr" if at_sala else channel,
            amount_cents=0 if at_sala else cents,
            concept=domain.concept(service.home.name, service.folio),
            num_ref=str(9_000_000 + n),
            status="expired" if at_sala else "paid",
            created_by="sala" if at_sala else "invitado",
            pey_qr_id=f"demo-guest-qr-{n}" if channel != "codi_push" else "",
            pey_transaction_id=f"demo-guest-pn-{n}" if channel == "codi_push" else "",
            expires_at=now - timedelta(minutes=1),
        )
        paid_at = now - timedelta(hours=hours_ago)
        applied = min(cents, max(0, service.total_cents - counted))
        counted += applied
        payment = Payment.objects.create(
            service=service,
            contributor=guest,
            request=req,
            source="webhook",
            method="codi",
            pey_transaction_id=f"demo-txn-guest-{n}",
            amount_cents=cents,
            applied_to_share_cents=applied,
            excess_cents=cents - applied,
            paid_at=paid_at,
            tracking_key=f"DEMO90000000{n:02d}",
            num_ref=req.num_ref,
            payer_bank="DEMO",
            payer_clabe_last4=f"{4100 + n}",
        )
        Payment.objects.filter(pk=payment.pk).update(receipt_number=f"{service.folio}-{payment.pk}")
        amount = domain.format_mxn(cents)
        message = f"Alguien cooperó con {amount} desde la sala." if at_sala else f"{name} cooperó con {amount} (no es de la familia)."
        activity = Activity.objects.create(service=service, actor="Sala de velación" if at_sala else name, action="payment", message=message)
        Activity.objects.filter(pk=activity.pk).update(created_at=paid_at)

    # What arrived lowers what is suggested to the relatives who have not given yet.
    family = list(Contributor.objects.filter(service=service).exclude(role="guest"))
    given = {
        row["contributor"]: row["t"]
        for row in Payment.objects.filter(service=service, contributor__in=family).values("contributor").annotate(t=Sum("amount_cents"))
    }
    members = [
        domain.Member(
            id=c.pk,
            is_coordinator=c.role == "coordinator",
            excused=c.excused,
            paid_cents=given.get(c.pk, 0),
            current_share_cents=c.share_cents,
            custom_share_cents=c.custom_share_cents,
        )
        for c in family
    ]
    shares = domain.compute_shares(service.total_cents, members, service.split_mode, counted)
    for c in family:
        if shares.get(c.pk, 0) != c.share_cents:
            Contributor.objects.filter(pk=c.pk).update(share_cents=shares.get(c.pk, 0))


class Migration(migrations.Migration):
    dependencies = [
        ("funerals", "0010_guest_cooperation"),
    ]

    operations = [migrations.RunPython(add_guests, migrations.RunPython.noop)]
