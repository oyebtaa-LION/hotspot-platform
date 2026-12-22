"""Small Stripe HTTP adapter and Stripe-Signature verifier (no Stripe SDK)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Mapping

import httpx

from app.core.config import settings


class StripeError(RuntimeError):
    pass


class StripeConfigurationError(StripeError):
    pass


def is_checkout_configured() -> bool:
    return bool(settings.STRIPE_BILLING_ENABLED and settings.STRIPE_SECRET_KEY and settings.STRIPE_SUCCESS_URL and settings.STRIPE_CANCEL_URL)


def is_webhook_configured() -> bool:
    return bool(settings.STRIPE_BILLING_ENABLED and settings.STRIPE_WEBHOOK_SECRET)


def build_signature(payload: bytes, timestamp: int, secret: str) -> str:
    return hmac.new(secret.encode(), str(timestamp).encode() + b"." + payload, hashlib.sha256).hexdigest()


def verify_signature(payload: bytes, header: str | None, *, now: int | None = None) -> bool:
    """Verify any v1 digest and enforce Stripe's timestamp tolerance."""
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret or not header:
        return False
    fields: dict[str, list[str]] = {}
    for item in header.split(","):
        key, sep, value = item.strip().partition("=")
        if sep:
            fields.setdefault(key, []).append(value)
    try:
        timestamp = int(fields["t"][0])
    except (KeyError, ValueError, IndexError):
        return False
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > settings.STRIPE_WEBHOOK_TOLERANCE_SECONDS:
        return False
    expected = build_signature(payload, timestamp, secret)
    return any(hmac.compare_digest(expected, candidate) for candidate in fields.get("v1", []))


async def create_checkout_session(
    *, amount_minor: int, currency: str, success_url: str, cancel_url: str,
    metadata: Mapping[str, str], idempotency_key: str | None = None,
    description: str = "Hotspot subscription",
) -> dict[str, Any]:
    if not settings.STRIPE_SECRET_KEY:
        raise StripeConfigurationError("Stripe secret key is not configured")
    form = {
        "mode": "payment", "success_url": success_url, "cancel_url": cancel_url,
        "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": currency.lower(),
        "line_items[0][price_data][unit_amount]": str(amount_minor),
        "line_items[0][price_data][product_data][name]": description,
    }
    for key, value in metadata.items():
        form[f"metadata[{key}]"] = str(value)
        form[f"payment_intent_data[metadata][{key}]"] = str(value)
    headers = {"Authorization": f"Bearer {settings.STRIPE_SECRET_KEY}", "Stripe-Version": settings.STRIPE_API_VERSION}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{settings.STRIPE_BASE_URL}/v1/checkout/sessions", data=form, headers=headers)
    except httpx.HTTPError as exc:
        raise StripeError(f"Stripe request failed: {exc}") from exc
    try:
        body = response.json()
    except Exception as exc:
        raise StripeError(f"Stripe returned non-JSON response (HTTP {response.status_code})") from exc
    if response.status_code >= 300:
        message = ((body.get("error") or {}).get("message") if isinstance(body, dict) else None) or f"HTTP {response.status_code}"
        raise StripeError(f"Stripe API error: {message}")
    if not body.get("id") or not body.get("url"):
        raise StripeError("Stripe response omitted Checkout Session id or URL")
    return body


def event_json(payload: bytes) -> dict[str, Any]:
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StripeError("Invalid Stripe webhook JSON") from exc
    if not isinstance(value, dict) or not value.get("id") or not value.get("type"):
        raise StripeError("Invalid Stripe event envelope")
    return value
