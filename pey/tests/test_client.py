import json

import httpx
import pytest

from pey import client as pey_client
from pey.client import PeyClient, PeyError, PeyUnavailable, from_pey_amount, to_pey_amount


def make(handler):
    return PeyClient("sk_live_x", base_url="https://api.pey.test", transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(pey_client.time, "sleep", lambda _: None)


@pytest.mark.parametrize(("cents", "amount"), [(1, 0.01), (150_050, 1500.5), (2_800_000, 28000.0)])
def test_amount_round_trip(cents, amount):
    assert to_pey_amount(cents) == amount
    assert from_pey_amount(amount) == cents


def test_from_pey_amount_handles_strings_and_garbage():
    assert from_pey_amount("100.50") == 10_050
    assert from_pey_amount(None) == 0


def test_create_qr_sends_expected_payload_and_auth():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = request.read()
        return httpx.Response(201, json={"id": "qr_1", "qrString": "QR", "qrImage": "data:image/png;base64,AA"})

    result = make(handler).create_qr(amount_cents=150_000, concept="Serv FS-1", num_ref="12", expiration_seconds=60, metadata={"a": "1"})

    assert seen["auth"] == "Bearer sk_live_x"
    payload = json.loads(seen["body"])
    assert payload == {
        "amount": 1500.0,
        "concept": "Serv FS-1",
        "numRef": "12",
        "generateImage": True,
        "metadata": {"a": "1"},
        "expiration": 360,
    }
    assert (result.id, result.qr_string) == ("qr_1", "QR")


def test_create_qr_without_expiration_omits_field():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.read()))
        return httpx.Response(201, json={"id": "qr", "qrString": "Q"})

    make(handler).create_qr(amount_cents=100, concept="c", num_ref="1", expiration_seconds=0, metadata={})
    assert "expiration" not in bodies[0]


def test_create_push_returns_ids():
    def handler(request):
        assert request.url.path == "/codi/pn"
        return httpx.Response(200, json={"transactionId": "t1", "codiId": "c1"})

    result = make(handler).create_push(amount_cents=100, phone="5500000001", concept="c", num_ref="1", expiration_seconds=1800, metadata={})
    assert (result.transaction_id, result.codi_id) == ("t1", "c1")


def test_error_body_is_parsed():
    def handler(request):
        return httpx.Response(400, json={"error": {"type": "INVALID_PARAMETER", "message": "phoneNumber invalid", "requestId": "req_9"}})

    with pytest.raises(PeyError) as info:
        make(handler).create_push(amount_cents=100, phone="1", concept="c", num_ref="1", expiration_seconds=360, metadata={})
    assert (info.value.type, info.value.status, info.value.request_id) == ("INVALID_PARAMETER", 400, "req_9")
    assert not info.value.retryable


def test_auth_error_without_body_gets_fallback_type():
    with pytest.raises(PeyError) as info:
        make(lambda r: httpx.Response(401, text="nope")).list_transactions()
    assert info.value.auth_error
    assert info.value.type == "FORBIDDEN"


def test_reads_are_retried_on_5xx():
    attempts = []

    def handler(request):
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(503, json={})
        return httpx.Response(200, json={"id": "t", "status": "PAID"})

    assert make(handler).get_transaction("t")["status"] == "PAID"
    assert len(attempts) == 3


def test_creations_are_never_retried():
    attempts = []

    def handler(request):
        attempts.append(1)
        return httpx.Response(503, json={})

    with pytest.raises(PeyError):
        make(handler).create_qr(amount_cents=100, concept="c", num_ref="1", expiration_seconds=0, metadata={})
    assert len(attempts) == 1


def test_network_failure_raises_unavailable():
    def handler(request):
        raise httpx.ConnectTimeout("timeout", request=request)

    with pytest.raises(PeyUnavailable):
        make(handler).get_payment_link("pl_1")


def test_non_json_success_is_unavailable():
    with pytest.raises(PeyUnavailable):
        make(lambda r: httpx.Response(200, text="<html>")).get_transaction("t")


def test_pagination_token_is_forwarded():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("nextToken"))
        return httpx.Response(200, json={"items": [{"id": "a"}, "junk"], "nextToken": "tok2"})

    items, token = make(handler).list_transactions("tok1")
    assert seen == ["tok1"]
    assert items == [{"id": "a"}]
    assert token == "tok2"


def test_empty_next_token_is_none():
    items, token = make(lambda r: httpx.Response(200, json={"items": [], "nextToken": ""})).list_qr_transactions("qr")
    assert (items, token) == ([], None)
