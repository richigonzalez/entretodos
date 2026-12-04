"""Security controls: sign-in lockout, signup throttle, field encryption keys and rotation."""

import pytest
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.urls import reverse

from funerals import crypto
from funerals.models import Contributor, FuneralHome

pytestmark = pytest.mark.django_db

PASSWORD = "una-clave-larga-123"  # make_staff's password


def login(client, password: str, username: str = "asesora@example.com", **extra):
    return client.post(reverse("login"), {"username": username, "password": password}, **extra)


def test_login_locks_the_account_after_repeated_failures(client, staff_user, settings):
    for _ in range(settings.LOGIN_MAX_FAILURES):
        assert login(client, "equivocada").status_code == 200
    response = login(client, PASSWORD)  # right password, but locked: not even checked
    assert response.status_code == 429
    assert "Demasiados intentos" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_successful_login_clears_the_account_counter(client, staff_user, settings):
    for _ in range(settings.LOGIN_MAX_FAILURES - 1):
        login(client, "equivocada")
    assert login(client, PASSWORD).status_code == 302
    client.logout()
    for _ in range(settings.LOGIN_MAX_FAILURES - 1):
        login(client, "equivocada")
    assert login(client, PASSWORD).status_code == 302


def test_login_locks_an_address_that_tries_many_accounts(client, settings):
    settings.LOGIN_MAX_FAILURES_PER_IP = 3
    for n in range(3):
        login(client, "equivocada", username=f"persona{n}@example.com")
    assert login(client, "equivocada", username="otra@example.com").status_code == 429


def test_client_ip_trusts_x_real_ip_only_on_vercel(client, settings, staff_user):
    settings.LOGIN_MAX_FAILURES_PER_IP = 2
    settings.ON_VERCEL = True
    for n in range(2):
        login(client, "x", username=f"a{n}@example.com", HTTP_X_REAL_IP="203.0.113.7")
    assert login(client, "x", username="b@example.com", HTTP_X_REAL_IP="203.0.113.7").status_code == 429
    assert login(client, "x", username="b@example.com", HTTP_X_REAL_IP="203.0.113.8").status_code == 200
    settings.ON_VERCEL = False  # off Vercel the header is ignored: every attempt counts against REMOTE_ADDR
    for n in range(2):
        login(client, "x", username=f"c{n}@example.com", HTTP_X_REAL_IP=f"198.51.100.{n}")
    assert login(client, "x", username="d@example.com", HTTP_X_REAL_IP="198.51.100.9").status_code == 429


def test_signup_is_throttled_per_address(client, settings):
    settings.SIGNUPS_PER_HOUR_PER_IP = 1
    data = {"home_name": "Capillas del Valle", "full_name": "Ana López", "email": "ana@example.com", "password": "una-clave-muy-larga-9"}
    assert client.post(reverse("signup"), data).status_code == 302
    client.logout()
    response = client.post(reverse("signup"), {**data, "email": "beto@example.com"})
    assert response.status_code == 429
    assert "demasiadas funerarias" in response.content.decode()
    assert FuneralHome.objects.count() == 1


def test_field_encryption_key_is_used_and_old_values_stay_readable(settings):
    legacy = crypto.encrypt("sk_live_legacy")  # written before FIELD_ENCRYPTION_KEY existed
    key = Fernet.generate_key().decode()
    settings.FIELD_ENCRYPTION_KEYS = [key]
    fresh = crypto.encrypt("sk_live_new")
    assert Fernet(key).decrypt(fresh.encode()) == b"sk_live_new"
    assert crypto.decrypt(legacy) == "sk_live_legacy"
    assert crypto.decrypt("not-a-token") == ""
    assert crypto.rotate("") == "" and crypto.rotate("not-a-token") == "not-a-token"


def test_secret_key_rotation_keeps_stored_values_readable(settings):
    stored = crypto.encrypt("sk_live_abc")
    old = settings.SECRET_KEY
    settings.SECRET_KEY = "a-new-secret-key-" + "y" * 40
    assert crypto.decrypt(stored) == ""
    settings.SECRET_KEY_FALLBACKS = [old]
    assert crypto.decrypt(stored) == "sk_live_abc"


def test_rotate_field_encryption_rewrites_every_secret(settings, home, service, capsys):
    jorge = service.contributors.get(name="Jorge Treviño")
    key = Fernet.generate_key().decode()
    settings.FIELD_ENCRYPTION_KEYS = [key]
    call_command("rotate_field_encryption")
    assert "Registros recifrados" in capsys.readouterr().out
    home.refresh_from_db()
    jorge = Contributor.objects.get(pk=jorge.pk)
    settings.SECRET_KEY_FALLBACKS = []
    settings.SECRET_KEY = "other-" + "z" * 50  # the old derived key is gone: only the new key can read them
    assert home.pey_api_key == "sk_test_home"
    assert jorge.phone == "5500000002"


def test_strangers_cannot_lock_the_shared_demo_account(client, staff_user, home, settings):
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    for n in range(settings.LOGIN_MAX_FAILURES + 2):
        login(client, "equivocada", HTTP_X_REAL_IP=f"203.0.113.{n}", REMOTE_ADDR=f"203.0.113.{n}")
    assert login(client, PASSWORD).status_code == 302


def test_the_shared_demo_account_keeps_the_per_address_limit(client, staff_user, home, settings):
    home.connection_locked = True
    home.save(update_fields=["connection_locked"])
    settings.LOGIN_MAX_FAILURES_PER_IP = 3
    for _ in range(3):
        login(client, "equivocada")
    assert login(client, PASSWORD).status_code == 429
