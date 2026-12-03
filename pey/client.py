"""Typed client for the pey CoDi API (https://docs.pey.mx/openapi.json).

Creation calls (QR, push, payment link) are never retried automatically: a timeout after
pey accepted the request could otherwise send the payer two charges.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://api.pey.mx"
CREATE_TIMEOUT = 15.0
READ_TIMEOUT = 10.0
READ_RETRIES = 2


class PeyError(Exception):
    """Non-2xx response from pey ({"error": {"message", "type", "requestId"}})."""

    def __init__(self, type_: str, message: str, status: int, request_id: str | None = None) -> None:
        super().__init__(message)
        self.type = type_
        self.status = status
        self.request_id = request_id

    @property
    def retryable(self) -> bool:
        return self.status == 429 or self.status >= 500

    @property
    def auth_error(self) -> bool:
        return self.status in (401, 403)

    @classmethod
    def from_response(cls, response: httpx.Response) -> PeyError:
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {}
        fallback = {401: "FORBIDDEN", 403: "FORBIDDEN", 404: "NOT_FOUND", 429: "CALL_LIMIT_REACHED", 503: "SERVICE_UNAVAILABLE"}
        type_ = error.get("type") or fallback.get(
            response.status_code, "INTERNAL_SERVER_ERROR" if response.status_code >= 500 else "BAD_REQUEST"
        )
        return cls(
            str(type_),
            str(error.get("message") or f"pey API error (HTTP {response.status_code})"),
            response.status_code,
            error.get("requestId"),
        )


class PeyUnavailable(Exception):
    """Network-level failure (timeout, DNS, TLS) or a non-JSON response."""


def to_pey_amount(cents: int) -> float:
    """MXN number with 2 decimals, as pey expects."""
    return float((Decimal(cents) / 100).quantize(Decimal("0.01")))


def from_pey_amount(value: Any) -> int:
    """Converts a pey JSON number to integer cents without float drift."""
    return int((Decimal(str(value or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class QrResult:
    id: str
    qr_string: str
    qr_image: str | None


@dataclass(frozen=True)
class PushResult:
    transaction_id: str
    codi_id: str


@dataclass(frozen=True)
class LinkResult:
    id: str
    url: str


class PeyClient:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": "EntreTodos/1.0"},
            transport=transport,
            follow_redirects=False,
        )

    # --- creation (never retried) ---

    def create_qr(self, *, amount_cents: int, concept: str, num_ref: str, expiration_seconds: int, metadata: dict[str, str]) -> QrResult:
        payload: dict[str, Any] = {
            "amount": to_pey_amount(amount_cents),
            "concept": concept,
            "numRef": num_ref,
            "generateImage": True,
            "metadata": metadata,
        }
        if expiration_seconds:
            payload["expiration"] = max(360, expiration_seconds)
        data = self._send("POST", "/codi/qr", payload, CREATE_TIMEOUT, retries=0)
        image = data.get("qrImage")
        return QrResult(str(data.get("id", "")), str(data.get("qrString", "")), image if isinstance(image, str) else None)

    def create_push(
        self, *, amount_cents: int, phone: str, concept: str, num_ref: str, expiration_seconds: int, metadata: dict[str, str]
    ) -> PushResult:
        payload = {
            "amount": to_pey_amount(amount_cents),
            "phoneNumber": phone,
            "concept": concept,
            "numRef": num_ref,
            "expiration": max(360, expiration_seconds),
            "metadata": metadata,
        }
        data = self._send("POST", "/codi/pn", payload, CREATE_TIMEOUT, retries=0)
        return PushResult(str(data.get("transactionId", "")), str(data.get("codiId", "")))

    def create_payment_link(
        self, *, amount_cents: int, success_url: str, back_url: str, client_reference_id: str, metadata: dict[str, str]
    ) -> LinkResult:
        payload = {
            "amount": to_pey_amount(amount_cents),
            "successUrl": success_url,
            "backUrl": back_url,
            "clientReferenceId": client_reference_id,
            "metadata": metadata,
            "hasTip": False,
            "isMultiplePayments": False,
        }
        data = self._send("POST", "/payment-link/create", payload, CREATE_TIMEOUT, retries=0)
        return LinkResult(str(data.get("id", "")), str(data.get("url", "")))

    # --- reads (retried on 429/5xx) ---

    def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        return self._send("GET", f"/transaction/{transaction_id}", None, READ_TIMEOUT)

    def get_payment_link(self, link_id: str) -> dict[str, Any]:
        return self._send("GET", f"/payment-link/{link_id}", None, READ_TIMEOUT)

    def list_transactions(self, next_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        params = {"nextToken": next_token} if next_token else None
        return self._page(self._send("GET", "/transaction/api-key", None, READ_TIMEOUT, params=params))

    def list_qr_transactions(self, qr_id: str, next_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        params = {"nextToken": next_token} if next_token else None
        return self._page(self._send("GET", f"/transaction/codi/qr/{qr_id}", None, READ_TIMEOUT, params=params))

    # --- internals ---

    @staticmethod
    def _page(data: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        items = [i for i in data.get("items", []) if isinstance(i, dict)]
        token = data.get("nextToken")
        return items, token if isinstance(token, str) and token else None

    def _send(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
        retries: int = READ_RETRIES,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        attempt = 0
        while True:
            try:
                response = self._client.request(method, path, json=payload, params=params, timeout=timeout)
            except httpx.HTTPError as exc:
                if attempt < retries:
                    attempt += 1
                    time.sleep(0.4 * attempt)
                    continue
                raise PeyUnavailable(str(exc)) from exc

            if response.is_success:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise PeyUnavailable(f"pey returned non-JSON (HTTP {response.status_code})") from exc
                if not isinstance(data, dict):
                    raise PeyUnavailable("Unexpected pey response shape")
                return data

            error = PeyError.from_response(response)
            if error.retryable and attempt < retries:
                attempt += 1
                time.sleep(0.4 * attempt)
                continue
            raise error
