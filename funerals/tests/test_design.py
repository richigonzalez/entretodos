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
