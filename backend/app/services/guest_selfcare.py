"""Guest self-care authentication and tenant-scoped identity helpers."""
from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from jose import JWTError, jwt

from app.core.config import settings

GUEST_TOKEN_ROLE = "radius_guest"
GUEST_TOKEN_MINUTES = 30


def create_guest_token(*, tenant_id: str, username: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": username,
        "tenant_id": tenant_id,
        "role": GUEST_TOKEN_ROLE,
        "type": "guest_access",
        "iat": now,
        "exp": now + timedelta(minutes=GUEST_TOKEN_MINUTES),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_guest_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your self-care session is invalid or has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if payload.get("type") != "guest_access" or payload.get("role") != GUEST_TOKEN_ROLE:
        raise HTTPException(status_code=401, detail="Invalid guest session.")
    if not payload.get("tenant_id") or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Incomplete guest session.")
    return payload


def credentials_match(provided: str, stored: str) -> bool:
    return bool(provided and stored) and hmac.compare_digest(provided, stored)


def validate_new_password(password: str) -> str:
    if len(password) < 8:
        raise HTTPException(status_code=422, detail="Use at least 8 characters.")
    if len(password) > 64:
        raise HTTPException(status_code=422, detail="Use no more than 64 characters.")
    return password
