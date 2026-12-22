"""RADIUS credential provisioning from hotspot packages.

This is the enforcement bridge for per-device bandwidth / session / quota
controls (backlog B6). When a guest redeems a voucher or a user account is
activated, we write the RADIUS authorization rows that FreeRADIUS reads on the
hot path:

  radcheck  -> Cleartext-Password (authentication)
  radreply  -> reply attributes enforced by the NAS:
                 - Mikrotik-Rate-Limit    (e.g. "2M/10M")   from up/down speed
                 - Session-Timeout        (seconds)         from session_timeout
                 - Idle-Timeout           (seconds)         from idle_timeout
                 - Mikrotik-Total-Limit   (bytes)           from data_limit
                 - Simultaneous-Use       (count)           from simultaneous_devices
                 - plus any custom package.radius_attributes JSONB

Everything is written with raw SQL against the live production schema and sets
the RLS `app.current_tenant_id` session var so the `tenant_isolation` policy on
rad* tables permits the write.

Rationale for RADIUS-native enforcement (vs. only MikroTik API CoA):
- Works for ANY RADIUS-speaking NAS, not just MikroTik with reachable API.
- Zero dependency on outbound API reachability at redemption time.
- Attributes are applied at the next Access-Request automatically.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("radius.provisioning")


def build_reply_attributes(package: Dict[str, Any]) -> list[tuple[str, str, str]]:
    """Translate a package row (dict) into a list of (attribute, op, value)
    RADIUS reply tuples. Only includes attributes the package actually defines."""
    attrs: list[tuple[str, str, str]] = []

    down = package.get("download_speed")  # bits/sec
    up = package.get("upload_speed")
    # Prefer an explicit mikrotik_rate_limit string if provided.
    rate_limit = package.get("mikrotik_rate_limit")
    if not rate_limit and (down or up):
        # MikroTik rate-limit format is "rx/tx" from the CLIENT's perspective:
        # rx = client download... but Mikrotik-Rate-Limit is "tx/rx" = up/down.
        # We emit "upload/download" which is the documented order.
        def _fmt(bps: Optional[int]) -> str:
            if not bps:
                return "0"
            # Represent in the largest clean unit.
            if bps % 1_000_000 == 0:
                return f"{bps // 1_000_000}M"
            if bps % 1_000 == 0:
                return f"{bps // 1_000}k"
            return str(bps)
        rate_limit = f"{_fmt(up)}/{_fmt(down)}"
    if rate_limit:
        attrs.append(("Mikrotik-Rate-Limit", ":=", str(rate_limit)))

    session_timeout = package.get("session_timeout")
    if session_timeout:
        attrs.append(("Session-Timeout", ":=", str(int(session_timeout))))

    idle_timeout = package.get("idle_timeout")
    if idle_timeout:
        attrs.append(("Idle-Timeout", ":=", str(int(idle_timeout))))

    data_limit = package.get("data_limit")  # bytes
    if data_limit:
        # MikroTik total limit (bytes across up+down).
        attrs.append(("Mikrotik-Total-Limit", ":=", str(int(data_limit))))

    sim = package.get("simultaneous_devices")
    if sim and int(sim) > 0:
        attrs.append(("Simultaneous-Use", ":=", str(int(sim))))

    # Custom attributes from the package JSONB (attribute -> value).
    custom = package.get("radius_attributes") or {}
    if isinstance(custom, dict):
        for k, v in custom.items():
            attrs.append((str(k), ":=", str(v)))

    return attrs


async def provision_radius_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID | str,
    username: str,
    password: str,
    package: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create/replace radcheck + radreply rows for a username.

    Idempotent: existing rows for the username within the tenant are removed
    first so re-provisioning yields a clean attribute set.
    Returns a summary of what was written."""
    tenant_id = str(tenant_id)

    # RLS: allow writes to tenant-scoped rad* tables.
    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )

    # Clear any prior authorization for this username (idempotent re-provision).
    await db.execute(
        sql_text(
            "DELETE FROM radcheck WHERE tenant_id = CAST(:tid AS uuid) AND username = :u"
        ),
        {"tid": tenant_id, "u": username},
    )
    await db.execute(
        sql_text(
            "DELETE FROM radreply WHERE tenant_id = CAST(:tid AS uuid) AND username = :u"
        ),
        {"tid": tenant_id, "u": username},
    )

    # Authentication row.
    await db.execute(
        sql_text(
            """
            INSERT INTO radcheck (tenant_id, username, attribute, op, value, created_at)
            VALUES (CAST(:tid AS uuid), :u, 'Cleartext-Password', ':=', :pw, now())
            """
        ),
        {"tid": tenant_id, "u": username, "pw": password},
    )

    # Reply attributes from the package.
    reply_attrs = build_reply_attributes(package or {})
    for attribute, op, value in reply_attrs:
        await db.execute(
            sql_text(
                """
                INSERT INTO radreply (tenant_id, username, attribute, op, value, created_at)
                VALUES (CAST(:tid AS uuid), :u, :attr, :op, :val, now())
                """
            ),
            {"tid": tenant_id, "u": username, "attr": attribute, "op": op, "val": value},
        )

    await db.commit()
    return {
        "username": username,
        "reply_attributes": [{"attribute": a, "op": o, "value": v} for a, o, v in reply_attrs],
        "attribute_count": len(reply_attrs),
    }


async def deprovision_radius_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID | str,
    username: str,
) -> None:
    """Remove all RADIUS authorization for a username (e.g. on expiry/revoke)."""
    tenant_id = str(tenant_id)
    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await db.execute(
        sql_text("DELETE FROM radcheck WHERE tenant_id = CAST(:tid AS uuid) AND username = :u"),
        {"tid": tenant_id, "u": username},
    )
    await db.execute(
        sql_text("DELETE FROM radreply WHERE tenant_id = CAST(:tid AS uuid) AND username = :u"),
        {"tid": tenant_id, "u": username},
    )
    await db.commit()
