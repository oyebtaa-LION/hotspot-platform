"""Password and voucher security helpers."""
from __future__ import annotations

import hashlib
from passlib.context import CryptContext

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def get_password_hash(password: str) -> str:
    return _pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _pwd_context.verify(password, password_hash)


def hash_voucher(code: str) -> str:
    return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()
