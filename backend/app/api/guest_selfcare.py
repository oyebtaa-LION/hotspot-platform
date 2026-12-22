"""Phase 7 guest self-care portal.

Guest identity is the existing tenant-scoped RADIUS username. Every query binds
both tenant_id and username from a signed guest JWT; callers cannot select a
different tenant or account through request parameters.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.guest_selfcare import (
    GUEST_TOKEN_MINUTES,
    create_guest_token,
    credentials_match,
    decode_guest_token,
    validate_new_password,
)

router = APIRouter(prefix="/portal/self-care", tags=["Guest Self-Care"])
templates = Jinja2Templates(directory="app/templates")
bearer = HTTPBearer(auto_error=False)


class GuestLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=64)
    nasid: str = Field(..., min_length=1, max_length=100)


class GuestPasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=64)
    new_password: str = Field(..., min_length=8, max_length=64)


async def _resolve_nas(db: AsyncSession, nasid: str):
    return (await db.execute(
        sql_text(
            """
            SELECT n.id, n.tenant_id, n.name, n.location,
                   t.company_name,
                   COALESCE(l.name, n.name) AS location_name,
                   COALESCE(l.portal_settings, '{}'::jsonb) AS portal_settings
            FROM nas n
            LEFT JOIN tenants t ON t.id = n.tenant_id
            LEFT JOIN locations l ON CAST(l.id AS text) = n.location
            WHERE (CAST(n.id AS text) = :nasid OR n.name = :nasid)
              AND n.deleted_at IS NULL
            LIMIT 1
            """
        ),
        {"nasid": nasid},
    )).mappings().first()


async def current_guest(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)],
) -> dict:
    if not credentials:
        raise HTTPException(status_code=401, detail="Sign in to self-care first.")
    return decode_guest_token(credentials.credentials)


async def _set_tenant(db: AsyncSession, tenant_id: str) -> None:
    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )


@router.get("", response_class=HTMLResponse)
async def self_care_page(
    request: Request,
    nasid: str = Query(..., min_length=1, max_length=100),
    db: AsyncSession = Depends(get_db),
):
    nas = await _resolve_nas(db, nasid)
    if not nas:
        raise HTTPException(status_code=404, detail="Access point not found.")
    branding = {
        "brand_name": nas.get("company_name") or "Hotspot WiFi",
        "primary_color": "#166534",
        "accent_color": "#0f172a",
        "logo_url": None,
        "footer_text": "Secure guest self-care",
    }
    branding.update(nas.get("portal_settings") or {})
    return templates.TemplateResponse(
        "portal/self_care.html",
        {
            "request": request,
            "nasid": str(nas["id"]),
            "location_name": nas.get("location_name"),
            "portal": branding,
        },
    )


@router.post("/api/login")
async def self_care_login(body: GuestLoginRequest, db: AsyncSession = Depends(get_db)):
    nas = await _resolve_nas(db, body.nasid)
    if not nas:
        raise HTTPException(status_code=401, detail="Invalid access point or credentials.")
    tenant_id = str(nas["tenant_id"])
    await _set_tenant(db, tenant_id)
    credential = (await db.execute(
        sql_text(
            """
            SELECT value
            FROM radcheck
            WHERE tenant_id = CAST(:tid AS uuid)
              AND username = :username
              AND attribute = 'Cleartext-Password'
            LIMIT 1
            """
        ),
        {"tid": tenant_id, "username": body.username},
    )).mappings().first()
    if not credential or not credentials_match(body.password, credential["value"]):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    token = create_guest_token(tenant_id=tenant_id, username=body.username)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": GUEST_TOKEN_MINUTES * 60,
        "username": body.username,
        "tenant": nas.get("company_name"),
        "location": nas.get("location_name"),
    }


@router.get("/api/summary")
async def self_care_summary(
    guest: dict = Depends(current_guest),
    db: AsyncSession = Depends(get_db),
):
    tenant_id, username = guest["tenant_id"], guest["sub"]
    await _set_tenant(db, tenant_id)
    row = (await db.execute(
        sql_text(
            """
            SELECT v.id AS voucher_id, v.code, v.status, v.used_at, v.expires_at,
                   v.used_by_mac, v.bytes_used, v.session_time,
                   p.name AS package_name, p.description AS package_description,
                   p.data_limit, p.session_timeout, p.uptime_limit,
                   p.download_speed, p.upload_speed, p.simultaneous_devices,
                   COALESCE(a.total_sessions, 0) AS total_sessions,
                   COALESCE(a.total_bytes, 0) AS total_bytes,
                   COALESCE(a.total_seconds, 0) AS total_seconds,
                   COALESCE(a.active_sessions, 0) AS active_sessions,
                   a.last_seen
            FROM vouchers v
            LEFT JOIN hotspot_packages p ON p.id = v.package_id
            LEFT JOIN LATERAL (
                SELECT count(*) AS total_sessions,
                       COALESCE(sum(COALESCE(r.acctinputoctets,0) + COALESCE(r.acctoutputoctets,0)),0) AS total_bytes,
                       COALESCE(sum(COALESCE(r.acctsessiontime,0)),0) AS total_seconds,
                       count(*) FILTER (WHERE r.acctstoptime IS NULL) AS active_sessions,
                       max(COALESCE(r.acctupdatetime, r.acctstarttime)) AS last_seen
                FROM radacct r
                WHERE r.tenant_id = v.tenant_id
                  AND r.username = :username
            ) a ON true
            WHERE v.tenant_id = CAST(:tid AS uuid)
              AND (v.used_by_username = :username OR v.code = :username)
              AND v.deleted_at IS NULL
            ORDER BY v.used_at DESC NULLS LAST, v.created_at DESC
            LIMIT 1
            """
        ),
        {"tid": tenant_id, "username": username},
    )).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No self-care profile was found for this account.")
    result = dict(row)
    result["username"] = username
    result["is_expired"] = bool(row["expires_at"] and row["expires_at"] <= datetime.now(timezone.utc))
    data_limit = row["data_limit"] or 0
    result["data_remaining"] = max(0, data_limit - row["total_bytes"]) if data_limit else None
    return result


@router.get("/api/sessions")
async def self_care_sessions(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    guest: dict = Depends(current_guest),
    db: AsyncSession = Depends(get_db),
):
    tenant_id, username = guest["tenant_id"], guest["sub"]
    await _set_tenant(db, tenant_id)
    count = (await db.execute(
        sql_text("SELECT count(*) FROM radacct WHERE tenant_id=CAST(:tid AS uuid) AND username=:username"),
        {"tid": tenant_id, "username": username},
    )).scalar_one()
    rows = (await db.execute(
        sql_text(
            """
            SELECT acctsessionid, acctstarttime, acctupdatetime, acctstoptime,
                   COALESCE(acctsessiontime,0) AS duration_seconds,
                   COALESCE(acctinputoctets,0) AS upload_bytes,
                   COALESCE(acctoutputoctets,0) AS download_bytes,
                   COALESCE(acctinputoctets,0)+COALESCE(acctoutputoctets,0) AS total_bytes,
                   framedipaddress, callingstationid AS device_mac,
                   acctterminatecause, (acctstoptime IS NULL) AS active
            FROM radacct
            WHERE tenant_id=CAST(:tid AS uuid) AND username=:username
            ORDER BY acctstarttime DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {"tid": tenant_id, "username": username, "limit": limit, "offset": (page - 1) * limit},
    )).mappings().all()
    return {"items": [dict(r) for r in rows], "page": page, "limit": limit, "total": count}


@router.get("/api/usage")
async def self_care_usage(
    days: int = Query(30, ge=1, le=365),
    guest: dict = Depends(current_guest),
    db: AsyncSession = Depends(get_db),
):
    tenant_id, username = guest["tenant_id"], guest["sub"]
    await _set_tenant(db, tenant_id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await db.execute(
        sql_text(
            """
            SELECT date_trunc('day', acctstarttime)::date AS day,
                   count(*) AS sessions,
                   COALESCE(sum(COALESCE(acctinputoctets,0)),0) AS upload_bytes,
                   COALESCE(sum(COALESCE(acctoutputoctets,0)),0) AS download_bytes,
                   COALESCE(sum(COALESCE(acctsessiontime,0)),0) AS duration_seconds
            FROM radacct
            WHERE tenant_id=CAST(:tid AS uuid) AND username=:username
              AND acctstarttime >= :since
            GROUP BY 1 ORDER BY 1
            """
        ),
        {"tid": tenant_id, "username": username, "since": since},
    )).mappings().all()
    return {"days": days, "series": [dict(r) for r in rows]}


@router.get("/api/vouchers")
async def self_care_vouchers(
    guest: dict = Depends(current_guest),
    db: AsyncSession = Depends(get_db),
):
    tenant_id, username = guest["tenant_id"], guest["sub"]
    await _set_tenant(db, tenant_id)
    rows = (await db.execute(
        sql_text(
            """
            SELECT v.id, v.code, v.status, v.used_at, v.expires_at,
                   v.bytes_used, v.session_time, v.used_by_mac,
                   p.name AS package_name, p.data_limit, p.session_timeout,
                   p.download_speed, p.upload_speed
            FROM vouchers v
            LEFT JOIN hotspot_packages p ON p.id = v.package_id
            WHERE v.tenant_id=CAST(:tid AS uuid)
              AND (v.used_by_username=:username OR v.code=:username)
              AND v.deleted_at IS NULL
            ORDER BY v.created_at DESC
            """
        ),
        {"tid": tenant_id, "username": username},
    )).mappings().all()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/password")
async def self_care_change_password(
    body: GuestPasswordRequest,
    guest: dict = Depends(current_guest),
    db: AsyncSession = Depends(get_db),
):
    tenant_id, username = guest["tenant_id"], guest["sub"]
    new_password = validate_new_password(body.new_password)
    await _set_tenant(db, tenant_id)
    credential = (await db.execute(
        sql_text(
            """
            SELECT value FROM radcheck
            WHERE tenant_id=CAST(:tid AS uuid) AND username=:username
              AND attribute='Cleartext-Password'
            FOR UPDATE
            """
        ),
        {"tid": tenant_id, "username": username},
    )).mappings().first()
    if not credential or not credentials_match(body.current_password, credential["value"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    if credentials_match(new_password, credential["value"]):
        raise HTTPException(status_code=422, detail="Choose a different password.")
    await db.execute(
        sql_text(
            """
            UPDATE radcheck SET value=:password
            WHERE tenant_id=CAST(:tid AS uuid) AND username=:username
              AND attribute='Cleartext-Password'
            """
        ),
        {"tid": tenant_id, "username": username, "password": new_password},
    )
    await db.execute(
        sql_text(
            """
            UPDATE vouchers SET password=:password, updated_at=now()
            WHERE tenant_id=CAST(:tid AS uuid)
              AND (used_by_username=:username OR code=:username)
              AND deleted_at IS NULL
            """
        ),
        {"tid": tenant_id, "username": username, "password": new_password},
    )
    await db.commit()
    return {"status": "updated", "message": "Your hotspot password has been changed."}
