"""A stand-in for PeyClient that never leaves the process.

Used everywhere except production (see settings.PEY_LIVE): staging and local copies create
requests that look like pey's, but no bank ever sees them and no money moves. Testers mark a
request as paid with the "Simular pago" buttons, which go through the same code as a webhook.
"""

from __future__ import annotations

import secrets
from typing import Any

from .client import LinkResult, PushResult, QrResult

SIMULATED_PREFIX = "sim-"
SIMULATED_QR_PREFIX = "SIMULADO|"


def simulated_id() -> str:
    return SIMULATED_PREFIX + secrets.token_hex(8)


def is_simulated(reference: str) -> bool:
    return reference.startswith(SIMULATED_PREFIX)


class SimulatedPeyClient:
    """Same methods as PeyClient. Creation returns fake ids; reads report nothing paid."""

    def create_qr(self, *, amount_cents: int, concept: str, num_ref: str, expiration_seconds: int, metadata: dict[str, str]) -> QrResult:
        qr_id = simulated_id()
        # Not a CoDi payload: a banking app that scans it finds nothing to pay.
        return QrResult(qr_id, f"{SIMULATED_QR_PREFIX}{qr_id}|{amount_cents}", None)

    def create_push(
        self, *, amount_cents: int, phone: str, concept: str, num_ref: str, expiration_seconds: int, metadata: dict[str, str]
    ) -> PushResult:
        return PushResult(simulated_id(), simulated_id())

    def create_payment_link(
        self, *, amount_cents: int, success_url: str, back_url: str, client_reference_id: str, metadata: dict[str, str]
    ) -> LinkResult:
        # There is no hosted checkout: the payer goes back to their page, where staging offers "Simular pago".
        return LinkResult(simulated_id(), back_url)

    def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        return {"id": transaction_id, "status": "PENDING"}

    def get_payment_link(self, link_id: str) -> dict[str, Any]:
        return {"id": link_id, "status": "ACTIVE", "transactions": []}

    def list_transactions(self, next_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        return [], None

    def list_qr_transactions(self, qr_id: str, next_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        return [], None
