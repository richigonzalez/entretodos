"""Verification (Standard Webhooks) and parsing of pey webhook payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from .client import from_pey_amount

TYPE_QR = "codi.qr.payment_received"
TYPE_PUSH = "codi.pn.payment_received"
TYPE_LINK = "payment_link.status_updated"


class InvalidSignature(Exception):
    pass


def verify(secret: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    """Verifies the signature against the raw body and returns the decoded payload."""
    if not secret:
        raise InvalidSignature("Webhook secret is not configured.")
    lowered = {k.lower(): v for k, v in headers.items()}
    needed = {k: lowered.get(k, "") for k in ("webhook-id", "webhook-timestamp", "webhook-signature")}
    try:
        payload = Webhook(secret).verify(body, needed)
    except (WebhookVerificationError, ValueError) as exc:
        raise InvalidSignature(str(exc)) from exc
    if not isinstance(payload, dict):
        raise InvalidSignature("Payload is not a JSON object.")
    return payload


@dataclass(frozen=True)
class PaymentEvent:
    transaction_id: str
    source: str  # qr | push | link
    base_cents: int
    fee_cents: int
    gross_cents: int
    method: str  # CODI | CARD
    date_paid: int
    pey_ref: str
    tracking_key: str = ""
    num_ref: str = ""
    payer_clabe: str = ""
    payer_bank: str = ""
    metadata: dict[str, str] = field(default_factory=dict)

    def meta(self, key: str) -> str:
        return self.metadata.get(key, "")


def _build(transaction_id: str, source: str, data: dict[str, Any], ref: str) -> PaymentEvent:
    gross = from_pey_amount(data.get("amount", 0))
    breakdown = data.get("amountBreakdown") if isinstance(data.get("amountBreakdown"), dict) else {}
    base = from_pey_amount(breakdown["base"]) if "base" in breakdown else gross
    fee = from_pey_amount(breakdown["fee"]) if "fee" in breakdown else 0
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    external = metadata.get("externalMetadata") if isinstance(metadata.get("externalMetadata"), dict) else {}
    return PaymentEvent(
        transaction_id=transaction_id,
        source=source,
        base_cents=base,
        fee_cents=fee,
        gross_cents=gross,
        method=str(data.get("paymentMethod") or "CODI"),
        date_paid=int(data.get("datePaid") or 0),
        pey_ref=ref,
        tracking_key=str(metadata.get("trackingKey") or ""),
        num_ref=str(data.get("numRef") or ""),
        payer_clabe=str(metadata.get("clabe") or ""),
        payer_bank=str(metadata.get("bankCode") or ""),
        metadata={str(k): str(v) for k, v in external.items() if isinstance(v, (str, int, float, bool))},
    )


def parse(payload: dict[str, Any]) -> list[PaymentEvent]:
    """Turns a webhook payload into payment events. Unknown types yield nothing."""
    kind = payload.get("type")
    if kind in (TYPE_QR, TYPE_PUSH):
        txn = str(payload.get("transactionId") or "")
        if not txn:
            return []
        is_qr = kind == TYPE_QR
        ref = str(payload.get("codiQrId") or "") if is_qr else txn
        return [_build(txn, "qr" if is_qr else "push", {**payload, "paymentMethod": "CODI"}, ref)]
    if kind == TYPE_LINK:
        link_id = str(payload.get("paymentLinkId") or "")
        events = []
        for item in payload.get("transactions") or []:
            if isinstance(item, dict) and item.get("transactionId"):
                events.append(_build(str(item["transactionId"]), "link", item, link_id))
        return events
    return []


def from_transaction(item: dict[str, Any], fallback_ref: str = "") -> PaymentEvent | None:
    """Converts a transaction object (GET /transaction/*) into an event when it is paid."""
    if item.get("status") != "PAID":
        return None
    txn = str(item.get("id") or item.get("transactionId") or "")
    if not txn:
        return None
    source = {"PAYMENT_LINK": "link", "API_CODI_PN": "push"}.get(str(item.get("payableType") or ""), "qr")
    return _build(txn, source, item, str(item.get("payableId") or fallback_ref))
