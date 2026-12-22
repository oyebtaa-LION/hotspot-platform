"""Audit logging service for recording admin and tenant actions.

Writes directly via raw SQL against the live production `audit_logs` schema:

    id            uuid  (default uuid_generate_v4())
    tenant_id     uuid  (nullable, RLS tenant_isolation policy)
    user_id       uuid  (nullable, actor)
    action        varchar(100) NOT NULL
    resource_type varchar(100)
    resource_id   uuid
    old_values    jsonb
    new_values    jsonb
    ip_address    varchar(45)
    user_agent    text
    created_at    timestamptz NOT NULL default now()

Notes:
- The table has an RLS policy `tenant_isolation` keyed on
  `current_setting('app.current_tenant_id')`. We SET that session var
  before inserting so tenant-scoped writes are not silently rejected.
- Audit writes must NEVER break the primary operation. Every helper
  swallows exceptions and logs them, returning None on failure.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("audit")

# ActorType is kept as a soft concept only. The live table has no
# actor_type column, so we fold the actor role into the action namespace
# and rely on user_id + tenant_id for attribution.


async def write_audit_log(
    db: AsyncSession,
    *,
    action: str,
    resource_type: str,
    tenant_id: Optional[uuid.UUID | str] = None,
    actor_id: Optional[uuid.UUID | str] = None,
    resource_id: Optional[uuid.UUID | str] = None,
    old_values: Optional[Dict[str, Any]] = None,
    new_values: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    actor_type: Any = None,  # accepted for call-site compatibility, unused
) -> Optional[uuid.UUID]:
    """Insert a single audit log row. Never raises — audit failures must not
    break the underlying business operation."""
    audit_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    def _clean(v: Any) -> Any:
        # jsonb column: dump non-serialisable values (datetime, uuid) to str
        if v is None:
            return None
        return json.dumps(v, default=str)

    params = {
        "id": str(audit_id),
        "tenant_id": str(tenant_id) if tenant_id else None,
        "user_id": str(actor_id) if actor_id else None,
        "action": action,
        "resource_type": resource_type,
        "resource_id": str(resource_id) if resource_id else None,
        "old_values": _clean(old_values),
        "new_values": _clean(new_values),
        "ip_address": ip_address,
        "user_agent": user_agent,
        "created_at": now,
    }

    insert_sql = sql_text(
        """
        INSERT INTO audit_logs (
            id, tenant_id, user_id, action, resource_type, resource_id,
            old_values, new_values, ip_address, user_agent, created_at
        ) VALUES (
            CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:user_id AS uuid),
            :action, :resource_type, CAST(:resource_id AS uuid),
            CAST(:old_values AS jsonb), CAST(:new_values AS jsonb),
            :ip_address, :user_agent, :created_at
        )
        """
    )

    try:
        # Satisfy the RLS tenant_isolation policy for tenant-scoped writes.
        if tenant_id:
            await db.execute(
                sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        await db.execute(insert_sql, params)
        await db.commit()
        return audit_id
    except Exception as exc:  # noqa: BLE001 - audit must not break the request
        logger.warning("audit_log write failed for action=%s: %s", action, exc)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None


# ---------------------------------------------------------------------------
# Convenience helpers. All accept keyword args used by routes.py call sites.
# Extra fields (location_data / router_data / tenant_data) are normalised into
# new_values so callers can pass whatever descriptive dict they have.
# ---------------------------------------------------------------------------


async def audit_tenant_created(db, *, tenant_id, actor_id, actor_type=None,
                               tenant_data=None, new_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="tenant.created", resource_type="tenant",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=tenant_id,
        new_values=new_data or tenant_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_tenant_updated(db, *, tenant_id, actor_id, actor_type=None,
                               old_data=None, new_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="tenant.updated", resource_type="tenant",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=tenant_id,
        old_values=old_data, new_values=new_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_tenant_deleted(db, *, tenant_id, actor_id, actor_type=None,
                               old_data=None, tenant_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="tenant.deleted", resource_type="tenant",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=tenant_id,
        old_values=old_data or tenant_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_location_created(db, *, tenant_id, location_id, actor_id,
                                 actor_type=None, location_data=None,
                                 new_data=None, ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="location.created", resource_type="location",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=location_id,
        new_values=new_data or location_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_location_updated(db, *, tenant_id, location_id, actor_id,
                                 actor_type=None, old_data=None, new_data=None,
                                 ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="location.updated", resource_type="location",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=location_id,
        old_values=old_data, new_values=new_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_location_deleted(db, *, tenant_id, location_id, actor_id,
                                 actor_type=None, old_data=None,
                                 ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="location.deleted", resource_type="location",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=location_id,
        old_values=old_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_router_created(db, *, tenant_id, router_id, actor_id,
                               actor_type=None, router_data=None, new_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="router.created", resource_type="router",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=router_id,
        new_values=new_data or router_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_router_updated(db, *, tenant_id, router_id, actor_id,
                               actor_type=None, old_data=None, new_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="router.updated", resource_type="router",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=router_id,
        old_values=old_data, new_values=new_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_router_deleted(db, *, tenant_id, router_id, actor_id,
                               actor_type=None, old_data=None,
                               ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="router.deleted", resource_type="router",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=router_id,
        old_values=old_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_voucher_batch_created(db, *, tenant_id, batch_id, actor_id,
                                      actor_type=None, batch_data=None,
                                      new_data=None, ip_address=None,
                                      user_agent=None):
    return await write_audit_log(
        db, action="voucher_batch.created", resource_type="voucher_batch",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=batch_id,
        new_values=new_data or batch_data,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_user_login(db, *, user_id, tenant_id=None, actor_type=None,
                           ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="user.login", resource_type="user",
        tenant_id=tenant_id, actor_id=user_id, resource_id=user_id,
        ip_address=ip_address, user_agent=user_agent,
    )


async def audit_plan_changed(db, *, subscription_id, tenant_id, actor_id,
                             actor_type=None, old_plan=None, new_plan=None,
                             ip_address=None, user_agent=None):
    return await write_audit_log(
        db, action="subscription.plan_changed", resource_type="subscription",
        tenant_id=tenant_id, actor_id=actor_id, resource_id=subscription_id,
        old_values={"plan": old_plan}, new_values={"plan": new_plan},
        ip_address=ip_address, user_agent=user_agent,
    )
