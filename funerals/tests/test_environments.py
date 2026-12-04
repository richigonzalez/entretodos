"""Staging vs production: settings per environment, simulated charges, email redirect, build seeding."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core import mail
from django.core.management import call_command
from django.urls import reverse

from conftest import make_staff
from funerals import emails, services
from funerals.models import FuneralService, Payment, PaymentRequest
from pey.simulated import SimulatedPeyClient, is_simulated

ROOT = Path(__file__).resolve().parents[2]
SECRET = "settings-test-only-" + "x" * 40


def load_settings(**env: str) -> dict:
    """Imports config.settings in a clean process with only the given environment."""
    code = (
        "import json, config.settings as s; print(json.dumps({k: getattr(s, k) for k in "
        "['APP_ENV','IS_PRODUCTION','PEY_LIVE','SITE_URL','ALLOWED_HOSTS','CSRF_TRUSTED_ORIGINS','EMAIL_BACKEND',"
        "'EMAIL_REDIRECT_TO','DEBUG','ENV_LABEL']}))"
    )
    base = {"PATH": os.environ.get("PATH", ""), "DJANGO_SECRET_KEY": SECRET}
    out = subprocess.run([sys.executable, "-c", code], env={**base, **env}, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    return json.loads(out.stdout)


VERCEL_HOSTS = {
    "VERCEL": "1",
    "VERCEL_URL": "entretodos-abc123-richi.vercel.app",
    "VERCEL_PROJECT_PRODUCTION_URL": "entretodos-psi.vercel.app",
}


def test_production_charges_for_real_and_only_trusts_its_own_hosts():
    conf = load_settings(**VERCEL_HOSTS, VERCEL_ENV="production", RESEND_API_KEY="re_x")
    assert conf["IS_PRODUCTION"] and conf["PEY_LIVE"]
    assert conf["DEBUG"] is False
    assert conf["SITE_URL"] == "https://entretodos-psi.vercel.app"
    assert ".vercel.app" not in conf["ALLOWED_HOSTS"]
    assert set(conf["ALLOWED_HOSTS"]) == {"entretodos-psi.vercel.app", "entretodos-abc123-richi.vercel.app"}
    assert conf["CSRF_TRUSTED_ORIGINS"] == ["https://entretodos-psi.vercel.app"]
    assert conf["EMAIL_BACKEND"].endswith("smtp.EmailBackend")


def test_staging_never_charges_even_if_asked_to():
    conf = load_settings(
        **VERCEL_HOSTS,
        VERCEL_ENV="preview",
        VERCEL_BRANCH_URL="entretodos-git-develop-richi.vercel.app",
        PEY_LIVE="1",
        RESEND_API_KEY="re_x",
        EMAIL_REDIRECT_TO="qa@example.com",
    )
    assert conf["PEY_LIVE"] is False
    assert conf["ENV_LABEL"] == "Staging"
    assert conf["SITE_URL"] == "https://entretodos-git-develop-richi.vercel.app"
    assert "entretodos-git-develop-richi.vercel.app" in conf["ALLOWED_HOSTS"]
    assert conf["EMAIL_REDIRECT_TO"] == ["qa@example.com"]


def test_staging_without_a_redirect_inbox_only_logs_email():
    conf = load_settings(**VERCEL_HOSTS, VERCEL_ENV="preview", RESEND_API_KEY="re_x")
    assert conf["EMAIL_BACKEND"].endswith("console.EmailBackend")


def test_a_malformed_field_encryption_key_stops_startup():
    with pytest.raises(subprocess.CalledProcessError) as exc:
        load_settings(DJANGO_DEBUG="1", FIELD_ENCRYPTION_KEY="not-a-fernet-key")
    assert "FIELD_ENCRYPTION_KEY must be a Fernet key" in exc.value.stderr


def test_site_url_setting_wins_and_local_can_opt_in_to_real_pey():
    staging = load_settings(**VERCEL_HOSTS, VERCEL_ENV="preview", SITE_URL="https://entretodos-staging.vercel.app/")
    assert staging["SITE_URL"] == "https://entretodos-staging.vercel.app"
    assert "entretodos-staging.vercel.app" in staging["ALLOWED_HOSTS"]
    local = load_settings(DJANGO_DEBUG="1", PEY_LIVE="1")
    assert local["APP_ENV"] == "local" and local["PEY_LIVE"] is True
    assert "localhost" in local["ALLOWED_HOSTS"]
    assert load_settings(DJANGO_DEBUG="1")["PEY_LIVE"] is False


# ---------------------------------------------------------------- simulated charges


@pytest.fixture
def staging(settings):
    settings.PEY_LIVE = False
    settings.ENV_LABEL = "Staging"
    return settings


def test_simulated_client_never_returns_a_payable_qr():
    client = SimulatedPeyClient()
    qr = client.create_qr(amount_cents=100, concept="x", num_ref="1", expiration_seconds=0, metadata={})
    assert is_simulated(qr.id) and qr.qr_string.startswith("SIMULADO|")
    link = client.create_payment_link(
        amount_cents=100, success_url="https://a/ok", back_url="https://a/back", client_reference_id="1", metadata={}
    )
    assert link.url == "https://a/back"
    assert client.list_transactions() == ([], None)
    assert client.list_qr_transactions("sim-1") == ([], None)
    assert client.get_transaction("sim-1")["status"] == "PENDING"
    assert client.get_payment_link("sim-1")["transactions"] == []


def test_staging_charges_without_a_pey_key_and_simulates_the_payment(db, staging, home, service):
    home.pey_api_key_enc = ""
    home.save()
    jorge = service.contributors.get(name="Jorge Treviño")
    req = services.request_push(jorge, "staff")
    assert is_simulated(req.pey_transaction_id)
    payment = services.simulate_payment(req)
    req.refresh_from_db()
    jorge.refresh_from_db()
    assert req.status == PaymentRequest.PAID
    assert payment.tracking_key == "SIMULADO" and payment.amount_cents == jorge.share_cents
    assert jorge.pending_cents == 0
    with pytest.raises(services.NotAllowed, match="ya no está pendiente"):
        services.simulate_payment(req)


def test_simulated_payments_do_not_exist_in_production(db, settings, service, pey):
    jorge = service.contributors.get(name="Jorge Treviño")
    req = services.request_push(jorge, "staff")
    with pytest.raises(services.NotAllowed, match="solo existen en staging"):
        services.simulate_payment(req)
    settings.PEY_LIVE = False
    with pytest.raises(services.NotAllowed, match="no es simulado"):
        services.simulate_payment(req)  # a real pey id never gets paid by the simulator


def test_staging_connection_test_completes_with_a_simulated_payment(db, staging, home, staff_client):
    response = staff_client.post(reverse("connection_test"))
    assert "Simular pago" in response.content.decode()
    req = PaymentRequest.objects.get(service__is_test=True)
    response = staff_client.post(reverse("simulate_payment", args=[req.pk]))
    assert response.url == reverse("connection")
    home.refresh_from_db()
    assert home.pey_key_validated_at is not None


def test_contributor_simulates_a_qr_payment_from_their_page(db, staging, client, service):
    jorge = service.contributors.get(name="Jorge Treviño")
    qr = client.post(reverse("contributor_qr", args=[jorge.token])).content.decode()
    assert "Este QR es simulado" in qr
    page = client.get(jorge.get_absolute_url()).content.decode()
    assert "Los cobros son simulados" in page  # environment banner
    assert "Cobro simulado:" in page and "con código QR" in page
    client.post(reverse("contributor_simulate", args=[jorge.token]))
    assert "Tu veladora ya está encendida" in client.get(jorge.get_absolute_url()).content.decode()


def test_simulated_card_payment_returns_to_the_page(db, staging, client, service):
    jorge = service.contributors.get(name="Jorge Treviño")
    response = client.post(reverse("contributor_card", args=[jorge.token]))
    assert response.url.endswith(jorge.get_absolute_url())
    response = client.post(reverse("contributor_simulate", args=[jorge.token]))
    assert Payment.objects.get(contributor=jorge).method == "card"


def test_contributor_simulate_without_pending_request_and_in_production(db, staging, client, service):
    jorge = service.contributors.get(name="Jorge Treviño")
    client.post(reverse("contributor_simulate", args=[jorge.token]))
    assert not Payment.objects.exists()
    staging.PEY_LIVE = True
    assert client.post(reverse("contributor_simulate", args=[jorge.token])).status_code == 404


def test_staff_simulates_from_the_service_page_but_only_for_their_home(db, staging, client, service, other_home, make_service):
    jorge = service.contributors.get(name="Jorge Treviño")
    req = services.request_push(jorge, "staff")
    owner = make_staff(service.home, "duena@example.com")
    client.force_login(owner)
    page = client.get(service.get_absolute_url()).content.decode()
    assert "Cobros simulados" in page and reverse("simulate_payment", args=[req.pk]) in page

    outsider = make_staff(other_home, "otra@example.com")
    client.force_login(outsider)
    assert client.post(reverse("simulate_payment", args=[req.pk])).status_code == 404

    client.force_login(owner)
    response = client.post(reverse("simulate_payment", args=[req.pk]))
    assert response.url == service.get_absolute_url()
    service.refresh_from_db()
    assert service.status in (FuneralService.COLLECTING, FuneralService.CONFIRMED)
    assert client.post(reverse("simulate_payment", args=[req.pk])).status_code == 302  # already paid: error message, no crash

    staging.PEY_LIVE = True
    assert client.post(reverse("simulate_payment", args=[req.pk])).status_code == 404


def test_staging_never_stores_pey_keys(db, staging, home, staff_client):
    before = home.pey_api_key_enc
    page = staff_client.get(reverse("connection")).content.decode()
    assert "no hay conexión con pey" in page and "Pega tu API key" not in page
    staff_client.post(reverse("connection"), {"api_key": "sk_live_real", "webhook_secret": ""})
    home.refresh_from_db()
    assert home.pey_api_key_enc == before
    assert home.connection_state == "simulated"


def test_production_has_no_environment_banner(client, db):
    assert "Los cobros son simulados" not in client.get("/").content.decode()


# ---------------------------------------------------------------- email


def test_staging_redirects_every_email_and_marks_the_subject(settings):
    settings.EMAIL_REDIRECT_TO = ["qa@example.com"]
    settings.EMAIL_SUBJECT_PREFIX = "[Staging] "
    msg = emails.Email("Servicio confirmado", "texto", "<p>html</p>").message(["duena@funeraria.mx", "asesor@funeraria.mx"])
    assert msg.to == ["qa@example.com"]
    assert msg.subject == "[Staging] Servicio confirmado"
    assert msg.extra_headers["X-EntreTodos-Original-To"] == "duena@funeraria.mx, asesor@funeraria.mx"
    msg.send()
    assert mail.outbox[0].to == ["qa@example.com"]


def test_production_email_goes_to_the_real_recipients():
    msg = emails.Email("Servicio confirmado", "texto", "<p>html</p>").message(["duena@funeraria.mx"])
    assert msg.to == ["duena@funeraria.mx"] and msg.subject == "Servicio confirmado"
    assert "X-EntreTodos-Original-To" not in msg.extra_headers


# ---------------------------------------------------------------- demo data and build


def test_seed_without_demo_password_never_prints_one(db, settings, monkeypatch, capsys):
    from django.contrib.auth import get_user_model

    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    settings.DEBUG = False
    call_command("seed_demo")
    out = capsys.readouterr().out
    assert "Contraseña generada" not in out and "Sin DEMO_PASSWORD" in out
    assert not get_user_model().objects.get(username="demo@entretodos.mx").has_usable_password()


def test_seed_uses_demo_password_and_local_debug_can_generate_one(db, settings, monkeypatch, capsys):
    from django.contrib.auth import get_user_model

    monkeypatch.setenv("DEMO_PASSWORD", "una-clave-de-demo-larga")
    call_command("seed_demo")
    assert "Contraseña tomada de DEMO_PASSWORD" in capsys.readouterr().out
    assert get_user_model().objects.get(username="demo@entretodos.mx").check_password("una-clave-de-demo-larga")

    monkeypatch.delenv("DEMO_PASSWORD")
    settings.DEBUG = True
    call_command("seed_demo", "--reset")
    assert "Contraseña generada" in capsys.readouterr().out


@pytest.fixture
def build(monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts"))
    import vercel_build

    sys.path.pop(0)
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(vercel_build, "run", lambda *args, env: calls.append(args))
    for key in ("SEED_DEMO", "VERCEL_ENV", "DATABASE_URL_UNPOOLED", "POSTGRES_URL_NON_POOLING", "POSTGRES_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://example/db")
    return vercel_build, calls


@pytest.mark.parametrize(
    ("env", "seed_call"),
    [
        ({}, None),
        ({"SEED_DEMO": "0", "VERCEL_ENV": "production"}, None),
        ({"SEED_DEMO": "1"}, ("seed_demo",)),
        ({"SEED_DEMO": "reset", "VERCEL_ENV": "preview"}, ("seed_demo", "--reset")),
        ({"SEED_DEMO": "reset", "VERCEL_ENV": "production"}, ("seed_demo",)),
    ],
)
def test_build_seeds_demo_data_only_where_asked(build, monkeypatch, env, seed_call):
    vercel_build, calls = build
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert vercel_build.main() == 0
    assert calls[:2] == [("migrate", "--noinput"), ("createcachetable",)]
    assert (calls[2] if len(calls) > 2 else None) == seed_call


def test_build_without_database_skips_everything(build, monkeypatch):
    vercel_build, calls = build
    monkeypatch.delenv("DATABASE_URL")
    assert vercel_build.main() == 0
    assert calls == []
