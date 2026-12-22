"""Paystack payment integration service.

Implements a complete, production-oriented Paystack flow for the multi-tenant
hotspot SaaS billing:

  1. initialize_transaction()  -> creates a Paystack transaction, returns the
     hosted authorization_url the tenant is redirected to.
  2. verify_transaction()      -> server-side verification of a reference after
     the customer returns from Paystack (never trust the client redirect alone).
  3. activate_subscription_from_payment() -> on a verified successful charge,
     mark the tenant subscription active, extend the period, and write an
     invoice + audit record.
  4. verify_webhook_signature()-> validates the X-Paystack-Signature HMAC-SHA512
     header against the raw request body using the secret key.
  5. handle_webhook_event()    -> idempotent processing of charge.success and
     related events, reconciling against verify_transaction().

Design notes
------------
- All amounts are handled in the smallest currency unit (kobo/cents) at the
  Paystack boundary and converted to major units for our numeric(10,2) columns.
- Idempotency is enforced by the unique (provider, event_id) index on
  webhook_events and by re-verifying the transaction reference before applying
  any state change.
- Raw SQL is used against the live production schema (tenant_subscriptions,
  invoices, webhook_events) for deployment compatibility.
- Secret key is read from settings.PAYSTACK_SECRET_KEY; when unset the service
  reports a clear "not configured" error instead of making live calls.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Optional

import httpx
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

logger = logging.getLogger("paystack")

# Zero-decimal currencies would go here; Paystack's supported currencies
# (NGN, GHS, ZAR, USD, KES) are all 2-decimal, so we use a flat x100 factor.
SUBUNIT_FACTOR = 100


class PaystackError(Exception):
    """Raised for configuration or API errors surfaced to the caller."""


class PaystackService:
    # ---- configuration ---------------------------------------------------

    @staticmethod
    def _secret_key() -> str:
        key = settings.PAYSTACK_SECRET_KEY
        if not key:
            raise PaystackError(
                "Paystack is not configured: set PAYSTACK_SECRET_KEY in the environment."
            )
        return key

    @staticmethod
    def is_configured() -> bool:
        return bool(settings.PAYSTACK_SECRET_KEY)

    @classmethod
    def _headers(cls) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {cls._secret_key()}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _to_subunit(amount_major: Decimal | float | int) -> int:
        return int(round(Decimal(str(amount_major)) * SUBUNIT_FACTOR))

    @staticmethod
    def _to_major(amount_subunit: int) -> Decimal:
        return (Decimal(amount_subunit) / SUBUNIT_FACTOR).quantize(Decimal("0.01"))

    # ---- HTTP ------------------------------------------------------------

    @classmethod
    async def _post(cls, path: str, json: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{settings.PAYSTACK_BASE_URL}{path}"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=json, headers=cls._headers())
        return cls._parse(resp)

    @classmethod
    async def _get(cls, path: str) -> Dict[str, Any]:
        url = f"{settings.PAYSTACK_BASE_URL}{path}"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(url, headers=cls._headers())
        return cls._parse(resp)

    @staticmethod
    def _parse(resp: httpx.Response) -> Dict[str, Any]:
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            raise PaystackError(f"Paystack returned non-JSON response (HTTP {resp.status_code})")
        if resp.status_code >= 400 or not body.get("status", False):
            msg = body.get("message", f"HTTP {resp.status_code}")
            raise PaystackError(f"Paystack API error: {msg}")
        return body

    # ---- 1. initialize --------------------------------------------------

    @classmethod
    async def initialize_transaction(
        cls,
        *,
        email: str,
        amount_major: Decimal | float | int,
        currency: Optional[str] = None,
        reference: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        callback_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Initialize a Paystack transaction. Returns a dict with
        authorization_url, access_code and reference."""
        reference = reference or f"hsp_{uuid.uuid4().hex}"
        payload: Dict[str, Any] = {
            "email": email,
            "amount": cls._to_subunit(amount_major),
            "currency": currency or settings.PAYSTACK_DEFAULT_CURRENCY,
            "reference": reference,
            "metadata": metadata or {},
        }
        cb = callback_url or settings.PAYSTACK_CALLBACK_URL
        if cb:
            payload["callback_url"] = cb

        body = await cls._post("/transaction/initialize", payload)
        data = body.get("data", {})
        return {
            "authorization_url": data.get("authorization_url"),
            "access_code": data.get("access_code"),
            "reference": data.get("reference", reference),
        }

    # ---- 2. verify -------------------------------------------------------

    @classmethod
    async def verify_transaction(cls, reference: str) -> Dict[str, Any]:
        """Server-side verification of a transaction reference. Returns the
        normalized result: status, amount_major, currency, customer, metadata."""
        body = await cls._get(f"/transaction/verify/{reference}")
        data = body.get("data", {})
        return {
            "reference": data.get("reference", reference),
            "status": data.get("status"),  # 'success', 'failed', 'abandoned'
            "amount_major": cls._to_major(int(data.get("amount", 0))),
            "currency": data.get("currency"),
            "paid_at": data.get("paid_at") or data.get("paidAt"),
            "customer_email": (data.get("customer") or {}).get("email"),
            "customer_code": (data.get("customer") or {}).get("customer_code"),
            "metadata": data.get("metadata") or {},
            "raw": data,
        }

    # ---- 3. activate subscription from a verified payment ---------------

    @classmethod
    async def activate_subscription_from_payment(
        cls,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID | str,
        reference: str,
        verified: Dict[str, Any],
        interval: str = "month",
    ) -> Dict[str, Any]:
        """Given a *verified successful* transaction, activate/extend the
        tenant's subscription and record an invoice. Idempotent on reference:
        if an invoice for this reference already exists, it is a no-op."""
        tenant_id = str(tenant_id)
        now = datetime.now(timezone.utc)

        # Idempotency guard: has this reference already been settled?
        existing = await db.execute(
            sql_text(
                "SELECT id FROM invoices WHERE provider = 'paystack' "
                "AND provider_invoice_id = :ref LIMIT 1"
            ),
            {"ref": reference},
        )
        if existing.first():
            return {"status": "already_processed", "reference": reference}

        # Extend the current subscription period.
        period_days = 365 if interval in ("year", "annual", "yearly") else 30
        period_end = now + timedelta(days=period_days)

        sub_row = (
            await db.execute(
                sql_text(
                    "SELECT id, current_period_end FROM tenant_subscriptions "
                    "WHERE tenant_id = CAST(:tid AS uuid) "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"tid": tenant_id},
            )
        ).mappings().first()

        subscription_id = None
        if sub_row:
            subscription_id = sub_row["id"]
            # If the subscription is still active in the future, stack the new
            # period on top of the existing end date.
            base = sub_row["current_period_end"]
            if base and base > now:
                period_end = base + timedelta(days=period_days)
            await db.execute(
                sql_text(
                    """
                    UPDATE tenant_subscriptions
                    SET status = 'active',
                        provider = 'paystack',
                        payment_provider = 'paystack',
                        current_period_start = :start,
                        current_period_end = :end,
                        cancel_at_period_end = false,
                        updated_at = :now
                    WHERE id = :sid
                    """
                ),
                {"start": now, "end": period_end, "now": now, "sid": subscription_id},
            )

        # Record a paid invoice for the payment.
        invoice_id = uuid.uuid4()
        invoice_number = f"INV-{now.strftime('%Y%m')}-{reference[-8:].upper()}"
        amount = verified["amount_major"]
        await db.execute(
            sql_text(
                """
                INSERT INTO invoices (
                    id, tenant_id, subscription_id, provider, provider_invoice_id,
                    invoice_number, status, currency, amount_due, amount_paid,
                    amount_remaining, period_start, period_end, paid_at,
                    metadata, created_at, updated_at
                ) VALUES (
                    :id, CAST(:tenant_id AS uuid), :subscription_id, 'paystack', :ref,
                    :invoice_number, 'paid', :currency, :amount, :amount,
                    0, :period_start, :period_end, :paid_at,
                    CAST(:metadata AS jsonb), :now, :now
                )
                """
            ),
            {
                "id": invoice_id,
                "tenant_id": tenant_id,
                "subscription_id": subscription_id,
                "ref": reference,
                "invoice_number": invoice_number,
                "currency": verified.get("currency") or settings.PAYSTACK_DEFAULT_CURRENCY,
                "amount": amount,
                "period_start": now,
                "period_end": period_end,
                "paid_at": now,
                "metadata": __import__("json").dumps(
                    {"paystack_reference": reference, "customer_email": verified.get("customer_email")}
                ),
                "now": now,
            },
        )
        await db.commit()

        return {
            "status": "activated",
            "reference": reference,
            "invoice_id": str(invoice_id),
            "subscription_id": str(subscription_id) if subscription_id else None,
            "period_end": period_end.isoformat(),
            "amount": str(amount),
        }

    # ---- 4. webhook signature -------------------------------------------

    @staticmethod
    def verify_webhook_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
        """Validate the X-Paystack-Signature (HMAC-SHA512 of the raw body using
        the secret key). Returns True only on an exact constant-time match."""
        secret = settings.PAYSTACK_SECRET_KEY
        if not secret or not signature_header:
            return False
        computed = hmac.new(
            secret.encode("utf-8"), raw_body, hashlib.sha512
        ).hexdigest()
        return hmac.compare_digest(computed, signature_header)

    # ---- 5. webhook event handling --------------------------------------

    @classmethod
    async def handle_webhook_event(
        cls,
        db: AsyncSession,
        *,
        event: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Process a Paystack webhook event body idempotently.

        Currently handles 'charge.success' by re-verifying the reference and
        activating the subscription. Other events are recorded but not acted
        upon. The caller is responsible for having already stored the
        webhook_events row (for the audit trail + unique-index idempotency)."""
        event_type = event.get("event")
        data = event.get("data") or {}
        reference = data.get("reference")

        if event_type != "charge.success" or not reference:
            return {"status": "ignored", "event": event_type}

        # Re-verify server-side; never trust the webhook body's status alone.
        verified = await cls.verify_transaction(reference)
        if verified.get("status") != "success":
            return {"status": "unverified", "reference": reference}

        # Resolve tenant from transaction metadata.
        meta = verified.get("metadata") or {}
        tenant_id = meta.get("tenant_id")
        interval = meta.get("interval", "month")
        if not tenant_id:
            return {"status": "no_tenant_in_metadata", "reference": reference}

        result = await cls.activate_subscription_from_payment(
            db,
            tenant_id=tenant_id,
            reference=reference,
            verified=verified,
            interval=interval,
        )
        return result
