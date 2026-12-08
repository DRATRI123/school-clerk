"""Payment providers.

A provider creates an order for the amount the server computed, verifies what the
gateway sends back, and can fetch a payment from the gateway. The browser's "payment
succeeded" callback is never trusted alone: a subscription is activated only after the
server has verified the gateway signature (and fetched the payment) or received a
signed webhook (see :mod:`app.billing.service`).

* :class:`ManualProvider` - bank transfer, cheque or UPI. There is nothing to verify
  online; a product-owner admin confirms the reference.
* :class:`RazorpayProvider` - Razorpay's REST API (https://razorpay.com/docs/api/):
  ``POST /v1/orders``, ``GET /v1/payments/{id}`` with HTTP basic auth (key id, key
  secret). Checkout signature = HMAC-SHA256(key_secret, "order_id|payment_id") in hex;
  webhook ``X-Razorpay-Signature`` = HMAC-SHA256(webhook_secret, raw request body) in hex.
  Tests inject an ``httpx`` transport so no network is used.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Protocol

import httpx


class ProviderError(Exception):
    pass


class PaymentProvider(Protocol):
    name: str

    @property
    def enabled(self) -> bool: ...

    def create_order(self, amount_paise: int, receipt: str, notes: dict) -> dict: ...

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool: ...

    def verify_webhook(self, body: bytes, signature: str) -> bool: ...

    def fetch_payment(self, payment_id: str) -> dict: ...


def _hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class ManualProvider:
    """Offline payments: the order is a local reference; confirmation is a human act."""

    name = "manual"
    enabled = True

    def create_order(self, amount_paise: int, receipt: str, notes: dict) -> dict:
        return {"id": f"manual_{uuid.uuid4().hex[:20]}", "amount": amount_paise, "currency": "INR", "receipt": receipt}

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool:
        return False  # a manual payment can only be confirmed by a product-owner admin

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        return False

    def fetch_payment(self, payment_id: str) -> dict:
        raise ProviderError("Manual payments cannot be fetched from a gateway")


class RazorpayProvider:
    name = "razorpay"

    def __init__(
        self,
        key_id: str | None,
        key_secret: str | None,
        webhook_secret: str | None = None,
        *,
        base_url: str = "https://api.razorpay.com/v1",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15.0,
    ):
        self.key_id = key_id
        self._secret = key_secret
        self._webhook_secret = webhook_secret
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.key_id and self._secret)

    @property
    def webhooks_enabled(self) -> bool:
        return bool(self._webhook_secret)

    def _client(self) -> httpx.Client:
        if not self.enabled:
            raise ProviderError("Razorpay is not configured")
        return httpx.Client(
            base_url=self.base_url, auth=(self.key_id, self._secret), transport=self._transport, timeout=self._timeout
        )

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            with self._client() as c:
                r = c.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Razorpay request failed: {exc.__class__.__name__}") from exc
        if r.status_code >= 400:
            try:
                desc = r.json().get("error", {}).get("description")
            except ValueError:
                desc = None
            raise ProviderError(f"Razorpay error {r.status_code}: {desc or 'request rejected'}")
        return r.json()

    def create_order(self, amount_paise: int, receipt: str, notes: dict) -> dict:
        if amount_paise < 100:
            raise ProviderError("Razorpay orders must be at least ₹1")
        body = {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt[:40],
            "notes": {k: str(v)[:256] for k, v in list(notes.items())[:15]},
        }
        return self._call("POST", "/orders", json=body)

    def verify_payment_signature(self, order_id: str, payment_id: str, signature: str) -> bool:
        if not self._secret or not (order_id and payment_id and signature):
            return False
        expected = _hmac_hex(self._secret, f"{order_id}|{payment_id}".encode())
        return hmac.compare_digest(expected, signature)

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        if not self._webhook_secret or not signature:
            return False
        return hmac.compare_digest(_hmac_hex(self._webhook_secret, body), signature)

    def fetch_payment(self, payment_id: str) -> dict:
        if not payment_id.replace("_", "").isalnum():
            raise ProviderError("Invalid payment id")
        return self._call("GET", f"/payments/{payment_id}")


def get_provider(settings, transport: httpx.BaseTransport | None = None) -> RazorpayProvider | ManualProvider:
    """Razorpay when its keys are configured, otherwise manual payments only."""
    rp = razorpay_provider(settings, transport)
    return rp if rp.enabled else ManualProvider()


def razorpay_provider(settings, transport: httpx.BaseTransport | None = None) -> RazorpayProvider:
    return RazorpayProvider(
        settings.razorpay_key_id,
        settings.razorpay_key_secret,
        settings.razorpay_webhook_secret,
        base_url=settings.razorpay_api_base,
        transport=transport,
    )
