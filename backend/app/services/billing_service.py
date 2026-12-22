"""Idempotent billing webhook processing.

Provider-side subscription creation is deliberately disabled until provider credentials
and product/price mappings are configured. Webhook events are retained for audit.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from app.db.session import get_db_context
from app.models import WebhookEvent, TenantSubscription


class BillingService:
    @staticmethod
    async def create_provider_subscription(subscription_id: UUID) -> bool:
        async with get_db_context() as db:
            subscription = await db.scalar(select(TenantSubscription).where(TenantSubscription.id == subscription_id))
            if subscription is None:
                return False
            # A subscription remains incomplete until a verified provider event marks it active.
            await db.commit()
            return True

    @staticmethod
    async def _mark_processed(provider_event_id: str) -> bool:
        async with get_db_context() as db:
            event = await db.scalar(select(WebhookEvent).where(WebhookEvent.provider_event_id == provider_event_id))
            if event is None:
                return False
            if event.processed:
                return True
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            event.processing_error = None
            await db.commit()
            return True

    @classmethod
    async def process_stripe_event(cls, provider_event_id: str) -> bool:
        return await cls._mark_processed(provider_event_id)

    @classmethod
    async def process_paddle_event(cls, provider_event_id: str) -> bool:
        return await cls._mark_processed(provider_event_id)

    @staticmethod
    async def process_generic_event(event_id: UUID) -> bool:
        async with get_db_context() as db:
            event = await db.scalar(select(WebhookEvent).where(WebhookEvent.id == event_id))
            if event is None:
                return False
            if not event.processed:
                event.processed = True
                event.processed_at = datetime.now(timezone.utc)
                event.processing_error = None
                await db.commit()
            return True
