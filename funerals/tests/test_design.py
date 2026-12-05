"""Veladoras, template helpers, error pages and the versioned demo seed."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from funerals import presenters, services
from funerals.management.commands import seed_demo
from funerals.models import FuneralHome, FuneralService, SeedMarker
from funerals.templatetags.entretodos import mxn_short, pct_of, phone, when

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("5512345678", "55 1234 5678"), ("6141234567", "614 123 4567"), ("+52 1 33 1234 5678", "+52 1 33 1234 5678"), ("", ""), (None, "")],
)
def test_phone_filter(raw, expected):
    assert phone(raw) == expected


def test_money_and_pct_filters():
    assert mxn_short(2_800_000) == "$28,000"
    assert mxn_short(150_050) == "$1,500.50"
    assert pct_of(1, 3) == 33
    assert pct_of(5, 0) == 0
    assert pct_of(10, 5) == 100


def test_when_filter_mentions_the_day_only_when_not_today():
    now = timezone.now()
    assert when(now).startswith("a las ")
    later = when(now + timedelta(days=3))
    assert later.startswith("el ") and " a las " in later
    assert when(None) == ""


def test_candles_respect_family_privacy(service, staff_user):
    laura, jorge, marta = (service.contributors.get(name=n) for n in ("Laura Treviño", "Jorge Treviño", "Marta Garza"))
    services.record_manual_payment(service, laura, laura.share_cents, "cash", "", staff_user)
    services.set_excused(marta, True, "Andrea")
    rows = presenters.contributor_rows(service)

    hidden = presenters.candles(rows, me=jorge, show_names=False)
    assert [c["name"] for c in hidden] == ["", "Tú"]
    assert [c["state"] for c in hidden] == ["lit", "unlit"]
    assert all(c["detail"] == "" for c in hidden)

    shown = presenters.candles(rows, show_names=True, show_amounts=True)
    assert [c["name"] for c in shown] == ["Laura", "Jorge"]
    assert shown[0]["detail"] == "$10,000"
    assert presenters.candles_label(rows) == "1 de 2 familiares ya cooperaron"


def test_contributor_page_renders_veladoras(client, service):
    body = client.get(service.contributors.get(name="Jorge Treviño").get_absolute_url()).content.decode()
    assert body.count('class="veladora ') >= 3
    assert "Tú" in body
    assert 'property="og:title"' in body


def test_landing_has_animated_example(client):
    body = client.get("/").content.decode()
    assert "data-stage" in body
    assert body.count("data-stage-candle") == 6


def test_custom_404_page(client):
    response = client.get("/no-existe/")
    assert response.status_code == 404
    assert "Esta página no existe." in response.content.decode()


def test_dashboard_summary(staff_client, service):
    body = staff_client.get("/panel/").content.decode()
    assert "por cobrar" in body
    assert "familiares ya cooperaron" in body


def test_seed_reseeds_on_new_version_and_keeps_pey_connection(db, monkeypatch):
    call_command("seed_demo")
    home = FuneralHome.objects.get(name=seed_demo.DEMO_HOME)
    home.pey_api_key = "sk_live_demo"
    home.pey_webhook_secret = "whsec_" + "QUJD" * 8
    home.save()
    token = home.webhook_token

    call_command("seed_demo")  # same version: untouched
    assert FuneralHome.objects.get(pk=home.pk).pey_api_key == "sk_live_demo"

    monkeypatch.setattr(seed_demo, "DEMO_VERSION", seed_demo.DEMO_VERSION + 1)
    call_command("seed_demo")
    reseeded = FuneralHome.objects.get(name=seed_demo.DEMO_HOME)
    assert reseeded.pk != home.pk
    assert reseeded.pey_api_key == "sk_live_demo"
    assert reseeded.webhook_token == token
    assert SeedMarker.objects.get(name="demo").version == seed_demo.DEMO_VERSION
    assert FuneralService.objects.filter(home=reseeded).count() == 8


def test_seed_includes_a_jury_service_that_charges_one_peso_for_real(db, client, monkeypatch):
    from funerals import services as svc
    from funerals.models import Contributor, FuneralService

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    assert jury.is_demo is False
    assert jury.payments_only and jury.home.connection_locked
    assert jury.payment_deadline_at is None
    assert jury.status == FuneralService.COLLECTING
    people = list(jury.contributors.order_by("id"))
    assert len(people) == len(seed_demo.JURY_PEOPLE) == 12
    assert {p.share_cents for p in people} == {seed_demo.JURY_SHARE_CENTS}
    assert all(not p.phone_last4 for p in people)  # nobody gets a push at a made-up number
    assert Contributor.objects.get(token="jurado-2").name == "Arturo Ramos"
    assert jury.deposit_required_cents == 360  # confirmed after the fourth peso

    page = client.get("/a/jurado-2/").content.decode()
    assert "se cobra de verdad con CoDi" in page
    assert "Demostración con datos ficticios" not in page
    assert client.get("/f/jurado/").status_code == 200  # no phone on the coordinator: no 4-digit check

    calls = []
    monkeypatch.setattr(svc, "client_for", lambda home: calls.append(home) or (_ for _ in ()).throw(svc.NotAllowed("x")))
    client.post("/a/jurado-2/qr/")
    assert calls, "the jury service must reach pey, unlike the demo services"


def test_migration_flags_the_jury_service_seeded_before_the_locks(db):
    import importlib

    from django.apps import apps

    from funerals.models import FuneralService

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    FuneralService.objects.filter(pk=jury.pk).update(payments_only=False, payment_deadline_at=timezone.now(), status="draft")
    FuneralHome.objects.filter(pk=jury.home_id).update(connection_locked=False)
    other = FuneralHome.objects.create(name="Otra funeraria", email=seed_demo.DEMO_EMAIL)  # same address, no demo user

    importlib.import_module("funerals.migrations.0005_flag_existing_jury_demo").flag(apps, None)

    jury.refresh_from_db()
    assert jury.payments_only and jury.home.connection_locked and jury.payment_deadline_at is None
    assert jury.status == FuneralService.COLLECTING
    assert not FuneralService.objects.exclude(pk=jury.pk).filter(payments_only=True).exists()
    other.refresh_from_db()
    assert not other.connection_locked


# ---------------------------------------------------------------- the demo stays usable over the judging days


def _seeded_days_ago(days: float):
    """Seeds the demo and pretends that happened `days` ago, as in production."""
    call_command("seed_demo")
    home = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN).home
    assert home.demo_clock_at is not None
    FuneralHome.objects.filter(pk=home.pk).update(demo_clock_at=home.demo_clock_at - timedelta(days=days))
    home.refresh_from_db()
    return home


def test_demo_clock_moves_fictional_dates_and_leaves_real_payments_alone(db, staff_user):
    from funerals.models import Activity, Payment, PaymentRequest

    home = _seeded_days_ago(3)
    main = FuneralService.objects.get(family_token=seed_demo.DEMO_FAMILY_TOKEN)
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    real = services.record_manual_payment(jury, None, 100, "cash", "", staff_user)  # stands in for a judge's peso
    before = {
        "created": main.created_at,
        "wake": main.wake_starts_at,
        "paid": Payment.objects.filter(service=main).order_by("pk").first().paid_at,
        "expires": PaymentRequest.objects.filter(service=main, status="pending").first().expires_at,
        "activity": Activity.objects.filter(service=main).order_by("pk").first().created_at,
        "jury_wake": jury.wake_starts_at,
        "jury_created": jury.created_at,
    }

    moved = services.advance_demo_clock(home)
    assert moved is not None and abs(moved - timedelta(days=3)) < timedelta(minutes=1)

    main.refresh_from_db()
    jury.refresh_from_db()
    real.refresh_from_db()
    assert main.created_at - before["created"] == moved
    assert main.wake_starts_at - before["wake"] == moved
    assert Payment.objects.filter(service=main).order_by("pk").first().paid_at - before["paid"] == moved
    assert PaymentRequest.objects.filter(service=main, status="pending").first().expires_at - before["expires"] == moved
    assert Activity.objects.filter(service=main).order_by("pk").first().created_at - before["activity"] == moved
    assert jury.wake_starts_at - before["jury_wake"] == moved
    assert jury.created_at == before["jury_created"]
    assert real.paid_at > timezone.now() - timedelta(minutes=1)  # real money keeps its real time

    assert services.advance_demo_clock(home) is None  # nothing left to move


def test_demo_clock_never_touches_a_real_funeral_home(service):
    home = service.home
    assert home.demo_clock_at is None
    created = service.created_at
    assert services.advance_demo_clock(home) is None
    service.refresh_from_db()
    assert service.created_at == created


def test_demo_pages_show_upcoming_wakes_days_after_seeding(db, client):
    _seeded_days_ago(8)
    main = FuneralService.objects.get(family_token=seed_demo.DEMO_FAMILY_TOKEN)
    written = main.wake_starts_at - timedelta(days=8)  # the wake as it was written eight days ago
    FuneralService.objects.filter(pk=main.pk).update(wake_starts_at=written)
    assert written < timezone.now()

    client.get(f"/a/{seed_demo.DEMO_CONTRIBUTOR_TOKEN}/")

    main.refresh_from_db()
    assert main.wake_starts_at > timezone.now()


def test_migration_starts_the_clock_from_the_jury_service(db):
    import importlib

    from django.apps import apps

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    home = jury.home
    FuneralHome.objects.filter(pk=home.pk).update(demo_clock_at=None)
    other = FuneralHome.objects.create(name="Otra funeraria", email=seed_demo.DEMO_EMAIL)  # same address, no demo user

    importlib.import_module("funerals.migrations.0006_demo_clock").start_clock(apps, None)

    home.refresh_from_db()
    other.refresh_from_db()
    assert home.demo_clock_at == jury.created_at
    assert other.demo_clock_at is None


def _pay_every_share(service, staff_user):
    from funerals.models import Payment

    for person in service.contributors.all():
        services.record_manual_payment(service, person, person.share_cents, "cash", "", staff_user)
    service.refresh_from_db()
    assert service.status == FuneralService.SETTLED
    return Payment.objects.filter(service=service).count()


def test_a_fully_paid_jury_service_opens_a_new_round_on_the_same_links(db, client, staff_user):
    from funerals.models import Contributor

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    paid = _pay_every_share(jury, staff_user)

    assert "Gracias" in client.get("/a/jurado-2/").content.decode()  # the last payer still sees their receipt
    assert "estos mismos enlaces abren una nueva" in client.get("/f/jurado/").content.decode()  # nobody is left wondering
    FuneralService.objects.filter(pk=jury.pk).update(settled_at=timezone.now() - timedelta(minutes=20))

    page = client.get("/f/jurado/").content.decode()
    assert "reunidos de $12" in page
    current = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    assert current.pk != jury.pk
    assert current.payments_only and current.status == FuneralService.COLLECTING
    assert current.home.connection_locked
    assert current.deposit_required_cents == 360
    assert [c.token for c in current.contributors.order_by("id")] == [f"jurado-{n}" for n in range(1, 13)]
    assert {c.share_cents for c in current.contributors.all()} == {seed_demo.JURY_SHARE_CENTS}
    assert not any(c.phone_last4 for c in current.contributors.all())

    jury.refresh_from_db()
    assert jury.status == FuneralService.SETTLED and jury.family_token == "jurado-r1"
    assert jury.payments.count() == paid  # the paid round keeps its history
    assert Contributor.objects.get(token="jurado-2-r1").service_id == jury.pk
    assert "Tu celular" in client.get("/a/jurado-2/").content.decode()  # a fresh share to pay


def test_jury_round_renews_once_even_when_two_visitors_arrive_together(db, staff_user):
    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    _pay_every_share(jury, staff_user)
    later = timezone.now() + timedelta(minutes=20)
    stale_copy = FuneralService.objects.get(pk=jury.pk)
    assert services.renew_jury_round(jury, now=later) is not None
    assert services.renew_jury_round(stale_copy, now=later) is None
    assert FuneralService.objects.filter(payments_only=True).count() == 2


def test_regular_services_are_never_renewed(service, staff_user):
    _pay_every_share(service, staff_user)
    assert services.renew_jury_round(service, now=timezone.now() + timedelta(days=1)) is None


def test_the_panel_opens_the_next_jury_round(db, client, staff_user):
    from django.contrib.auth import get_user_model

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    _pay_every_share(jury, staff_user)
    FuneralService.objects.filter(pk=jury.pk).update(settled_at=timezone.now() - timedelta(minutes=20))
    client.force_login(get_user_model().objects.get(username=seed_demo.DEMO_EMAIL))
    page = client.get("/panel/").content.decode()
    current = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    assert current.pk != jury.pk and current.status == FuneralService.COLLECTING
    assert "Rosario Quintero Ávila" in page  # listed again under "En curso"
    client.get("/panel/")
    assert FuneralService.objects.filter(payments_only=True).count() == 2  # renewed once, old rounds left alone


def test_a_paid_jury_page_keeps_checking_for_the_next_round(db, client, staff_user):
    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    _pay_every_share(jury, staff_user)
    assert "/f/jurado/estado/" in client.get("/f/jurado/").content.decode()
    FuneralService.objects.filter(pk=jury.pk).update(settled_at=timezone.now() - timedelta(minutes=20))
    response = client.get("/f/jurado/estado/", {"v": "old"})
    assert response.status_code == 200 and response["HX-Refresh"] == "true"


def test_migration_forgets_phones_kept_on_jury_links(db):
    import importlib

    from django.apps import apps

    from funerals.models import Contributor

    call_command("seed_demo")
    jury = FuneralService.objects.get(family_token=seed_demo.JURY_FAMILY_TOKEN)
    judge = jury.contributors.get(token="jurado-3")
    judge.phone = "5512345678"
    judge.save()
    regular = Contributor.objects.exclude(service__payments_only=True).exclude(phone_last4="").first()

    importlib.import_module("funerals.migrations.0007_forget_jury_phones").forget(apps, None)

    judge.refresh_from_db()
    regular.refresh_from_db()
    assert judge.phone_last4 == "" and judge.phone_enc == ""
    assert regular.phone_last4  # other families keep theirs


@pytest.mark.django_db
def test_demo_mother_is_renamed_in_place_without_touching_real_services():
    import importlib

    from django.apps import apps

    call_command("seed_demo")
    demo = FuneralService.objects.get(family_token=seed_demo.DEMO_FAMILY_TOKEN)
    FuneralService.objects.filter(pk=demo.pk).update(deceased_name="Rosa María Treviño Garza")
    real = FuneralService.objects.exclude(pk=demo.pk).first()
    FuneralService.objects.filter(pk=real.pk).update(deceased_name="Rosa María Treviño Garza")

    importlib.import_module("funerals.migrations.0008_rename_demo_mother").rename(apps, None)

    demo.refresh_from_db()
    real.refresh_from_db()
    assert demo.deceased_name == "Rosa María Garza de Treviño"
    assert real.deceased_name == "Rosa María Treviño Garza"


def test_sheet_links_do_not_repaint_buttons():
    """A .btn inside .sheet keeps its colours: a bare `.sheet a` colour once made a primary button luto on luto."""
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "static/funerals/css/app.css").read_text()
    assert ".sheet a { color" not in css
    assert ".sheet a:not(.btn) { color: var(--luto); }" in css
    # Same trap one level up: the dark page painted «Enviar por WhatsApp» cera on the light sheet,
    # and the receipt link luto on the dark "paid" sheet.
    assert ".noche a { color" not in css
    assert ".noche a:not(.btn) { color: var(--cera); }" in css
    assert ".sheet--paid a:not(.btn) { color: var(--flama-hot); }" in css
