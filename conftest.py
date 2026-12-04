"""Shared fixtures: a fake pey API (httpx.MockTransport), tenants and signed webhooks."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from standardwebhooks.webhooks import Webhook

from pey.client import PeyClient

PEY_URL = "https://api.pey.test"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"entretodos-test-webhook-secret!!").decode()

Handler = Callable[[httpx.Request, Any], tuple[int, Any]]


class FakePey:
    """In-memory pey. Records every call; responses can be overridden per (method, path)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.overrides: dict[tuple[str, str], Handler | tuple[int, Any]] = {}
        self.counter = 0

    def on(self, method: str, path: str, response: Handler | tuple[int, Any]) -> None:
        self.overrides[(method, path)] = response

    def calls_to(self, method: str, path: str) -> list[Any]:
        return [body for m, p, body in self.calls if m == method and p == path]

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        override = self.overrides.get((request.method, path))
        if override is not None:
            status, data = override(request, body) if callable(override) else override
            return httpx.Response(status, json=data)
        self.counter += 1
        n = self.counter
        if request.method == "POST" and path == "/codi/pn":
            return httpx.Response(201, json={"transactionId": f"txn_pn_{n}", "codiId": f"codi_{n}"})
        if request.method == "POST" and path == "/codi/qr":
            return httpx.Response(201, json={"id": f"qr_{n}", "qrString": '{"TYP":19,"v":{"DEV":"test"}}', "qrImage": None})
        if request.method == "POST" and path == "/payment-link/create":
            return httpx.Response(201, json={"id": f"pl_{n}", "url": f"https://pay.pey.test/l/{n}"})
        if path == "/transaction/api-key":
            return httpx.Response(200, json={"items": [], "nextToken": None})
        if path.startswith("/transaction/codi/qr/"):
            return httpx.Response(200, json={"items": []})
        if path.startswith("/payment-link/"):
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "status": "ACTIVE", "transactions": []})
        if path.startswith("/transaction/"):
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "status": "PENDING"})
        return httpx.Response(404, json={"error": {"type": "NOT_FOUND", "message": "not found"}})

    def client(self, api_key: str = "sk_test") -> PeyClient:
        return PeyClient(api_key, base_url=PEY_URL, transport=httpx.MockTransport(self.handler))


@pytest.fixture(autouse=True)
def _test_settings(settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.PEY_BASE_URL = PEY_URL
    settings.CRON_SECRET = "cron-secret-for-tests"
    settings.SITE_URL = "https://entretodos.test"
    # Tests describe production behavior; simulated-payment tests switch this off themselves.
    settings.PEY_LIVE = True
    settings.EMAIL_REDIRECT_TO = []
    settings.EMAIL_SUBJECT_PREFIX = ""
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    from django.core.cache import cache

    cache.clear()


@pytest.fixture
def pey(monkeypatch) -> FakePey:
    fake = FakePey()
    from funerals import services
    from funerals.views import staff

    monkeypatch.setattr(services, "client_for", lambda home: _connected(home, fake))
    monkeypatch.setattr(staff, "PeyClient", lambda api_key, base_url=None: fake.client(api_key))
    return fake


def _connected(home, fake: FakePey) -> PeyClient:
    from funerals.services import NotAllowed

    if not home.is_connected:
        raise NotAllowed("La funeraria todavía no conecta su cuenta de pey.")
    return fake.client(home.pey_api_key)


@pytest.fixture
def home(db):
    from funerals.models import FuneralHome

    h = FuneralHome(name="Funerales San Ángel", phone="5500000000", email="hola@example.com")
    h.pey_api_key = "sk_test_home"
    h.pey_webhook_secret = WEBHOOK_SECRET
    h.save()
    return h


@pytest.fixture
def other_home(db):
    from funerals.models import FuneralHome

    h = FuneralHome(name="Capillas del Norte")
    h.pey_api_key = "sk_test_other"
    h.save()
    return h


def make_staff(home, email: str = "asesora@example.com"):
    from django.contrib.auth import get_user_model

    from funerals.models import Membership

    user = get_user_model().objects.create_user(username=email, email=email, password="una-clave-larga-123", first_name="Andrea")
    Membership.objects.create(user=user, home=home, role=Membership.OWNER)
    return user


@pytest.fixture
def staff_user(home):
    return make_staff(home)


@pytest.fixture
def staff_client(client, staff_user):
    client.force_login(staff_user)
    return client


@pytest.fixture
def make_service(home, staff_user):
    from funerals import services

    def _make(total_cents: int = 3_000_000, people=None, coordinator=("Laura Treviño", "hija", "5500000001"), target_home=None, user=None):
        return services.create_service(
            target_home or home,
            user or staff_user,
            services.NewService(
                deceased_name="Rosa María Garza de Treviño",
                service_type="cremacion",
                lines=[("Velación y cremación", total_cents)],
                deposit_pct=30,
                deadline=None,
                coordinator=coordinator,
                people=people if people is not None else [("Jorge Treviño", "hijo", "5500000002"), ("Marta Garza", "hermana", "")],
            ),
        )

    return _make


@pytest.fixture
def service(make_service):
    return make_service()


def signed_headers(payload: dict, secret: str = WEBHOOK_SECRET, msg_id: str = "msg_1") -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload).encode()
    now = datetime.now(tz=UTC)
    signature = Webhook(secret).sign(msg_id, now, body.decode())
    headers = {
        "HTTP_WEBHOOK_ID": msg_id,
        "HTTP_WEBHOOK_TIMESTAMP": str(int(now.timestamp())),
        "HTTP_WEBHOOK_SIGNATURE": signature,
    }
    return body, headers


def qr_webhook(qr_id: str, amount: float, txn: str = "txn_qr_1", metadata: dict | None = None) -> dict:
    return {
        "type": "codi.qr.payment_received",
        "transactionId": txn,
        "codiQrId": qr_id,
        "amount": amount,
        "concept": "Funerales San Angel Serv FS-26001",
        "datePaid": 1796250000,
        "numRef": "12",
        "metadata": {
            "clabe": "012180000000000019",
            "bankCode": 40012,
            "trackingKey": "0192191042",
            "externalMetadata": metadata or {},
        },
    }


def pn_webhook(txn: str, amount: float, metadata: dict | None = None) -> dict:
    return {
        "type": "codi.pn.payment_received",
        "transactionId": txn,
        "amount": amount,
        "datePaid": 1796250000,
        "numRef": "7",
        "metadata": {"clabe": "012180000000000027", "bankCode": 40012, "trackingKey": "0192191099", "externalMetadata": metadata or {}},
    }
