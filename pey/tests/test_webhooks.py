import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
from standardwebhooks.webhooks import Webhook

from pey.webhooks import InvalidSignature, from_transaction, parse, verify

SECRET = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()


def sign(body: bytes, when: datetime | None = None, msg_id: str = "msg_1") -> dict[str, str]:
    when = when or datetime.now(tz=UTC)
    return {
        "Webhook-Id": msg_id,
        "Webhook-Timestamp": str(int(when.timestamp())),
        "Webhook-Signature": Webhook(SECRET).sign(msg_id, when, body.decode()),
    }


def test_verify_accepts_valid_signature_with_any_header_case():
    body = json.dumps({"type": "codi.qr.payment_received"}).encode()
    assert verify(SECRET, sign(body), body)["type"] == "codi.qr.payment_received"


def test_verify_rejects_tampered_body():
    body = b'{"amount": 1}'
    headers = sign(body)
    with pytest.raises(InvalidSignature):
        verify(SECRET, headers, b'{"amount": 1000}')


def test_verify_rejects_old_timestamp():
    body = b"{}"
    with pytest.raises(InvalidSignature):
        verify(SECRET, sign(body, datetime.now(tz=UTC) - timedelta(hours=1)), body)


def test_verify_requires_secret_and_object_payload():
    with pytest.raises(InvalidSignature):
        verify("", {}, b"{}")
    body = b"[1, 2]"
    with pytest.raises(InvalidSignature):
        verify(SECRET, sign(body), body)


def test_parse_qr_event():
    payload = {
        "type": "codi.qr.payment_received",
        "transactionId": "t1",
        "codiQrId": "qr1",
        "amount": 150,
        "datePaid": 1790724818,
        "numRef": "345",
        "metadata": {
            "clabe": "012180001234567891",
            "bankCode": 40012,
            "trackingKey": "019",
            "externalMetadata": {"et_request": "9", "n": 5},
        },
    }
    (event,) = parse(payload)
    assert (event.transaction_id, event.source, event.pey_ref) == ("t1", "qr", "qr1")
    assert (event.base_cents, event.fee_cents, event.method) == (15_000, 0, "CODI")
    assert event.meta("et_request") == "9"
    assert event.meta("n") == "5"
    assert event.payer_bank == "40012"
    assert event.tracking_key == "019"


def test_parse_push_event_uses_transaction_as_reference():
    (event,) = parse({"type": "codi.pn.payment_received", "transactionId": "t2", "amount": 100.5})
    assert (event.source, event.pey_ref, event.base_cents) == ("push", "t2", 10_050)


def test_parse_payment_link_uses_base_amount_without_fee():
    payload = {
        "type": "payment_link.status_updated",
        "paymentLinkId": "pl1",
        "transactions": [
            {"transactionId": "t3", "paymentMethod": "CARD", "amount": 103.5, "amountBreakdown": {"base": 100, "fee": 3.5}},
            {"paymentMethod": "CARD"},
        ],
    }
    (event,) = parse(payload)
    assert (event.source, event.pey_ref, event.method) == ("link", "pl1", "CARD")
    assert (event.base_cents, event.fee_cents, event.gross_cents) == (10_000, 350, 10_350)


@pytest.mark.parametrize("payload", [{"type": "something.else"}, {"type": "codi.qr.payment_received"}, {}])
def test_parse_ignores_unknown_or_incomplete(payload):
    assert parse(payload) == []


def test_from_transaction_only_for_paid():
    assert from_transaction({"id": "t", "status": "PENDING"}) is None
    assert from_transaction({"status": "PAID"}) is None
    event = from_transaction({"id": "t", "status": "PAID", "amount": 10, "payableType": "API_CODI_PN", "payableId": "p"})
    assert (event.source, event.pey_ref, event.base_cents) == ("push", "p", 1000)
    link = from_transaction({"id": "t", "status": "PAID", "amount": 10, "payableType": "PAYMENT_LINK"}, "pl9")
    assert (link.source, link.pey_ref) == ("link", "pl9")
