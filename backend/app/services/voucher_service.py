"""Voucher creation and local export services."""
from __future__ import annotations

import csv
import hashlib
import secrets
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.db.session import get_db_context
from app.models import Voucher, VoucherBatch, VoucherStatus


class VoucherService:
    @staticmethod
    def _code(length: int, charset: str) -> str:
        return "".join(secrets.choice(charset) for _ in range(length))

    @staticmethod
    def _hash(code: str) -> str:
        return hashlib.sha256(code.encode("utf-8")).hexdigest()

    @classmethod
    async def generate_batch(cls, batch_id: UUID) -> None:
        async with get_db_context() as db:
            batch = await db.scalar(select(VoucherBatch).where(VoucherBatch.id == batch_id))
            if batch is None:
                raise ValueError("Voucher batch not found")
            if batch.status == "completed":
                return

            batch.status = "generating"
            await db.flush()
            created: list[Voucher] = []
            seen: set[str] = set()
            try:
                for _ in range(batch.quantity):
                    while True:
                        raw = f"{batch.prefix or ''}{cls._code(batch.code_length, batch.code_charset)}{batch.suffix or ''}"
                        if raw not in seen:
                            seen.add(raw)
                            break
                    created.append(Voucher(
                        tenant_id=batch.tenant_id,
                        package_id=batch.package_id,
                        batch_id=batch.id,
                        code=raw,
                        code_hash=cls._hash(raw),
                        status=VoucherStatus.UNUSED,
                        metadata_json={},
                    ))
                db.add_all(created)
                batch.generated_count = len(created)
                batch.status = "completed"
                batch.completed_at = datetime.now(timezone.utc)
                await db.commit()
            except Exception as exc:
                await db.rollback()
                batch.status = "failed"
                batch.error_message = str(exc)[:1000]
                db.add(batch)
                await db.commit()
                raise

    @classmethod
    async def export_batch(cls, batch_id: UUID, format: str) -> str:
        if format != "csv":
            raise ValueError("Only CSV voucher export is enabled in this deployment")
        async with get_db_context() as db:
            batch = await db.scalar(select(VoucherBatch).where(VoucherBatch.id == batch_id))
            if batch is None:
                raise ValueError("Voucher batch not found")
            vouchers = (await db.scalars(select(Voucher).where(Voucher.batch_id == batch_id).order_by(Voucher.created_at))).all()
            out_dir = Path(settings.STORAGE_LOCAL_PATH) / "exports"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"vouchers_{batch.id}.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["code", "status", "expires_at"])
                writer.writerows((voucher.code, str(voucher.status.value if hasattr(voucher.status, 'value') else voucher.status), voucher.expires_at or "") for voucher in vouchers)
            batch.exported_at = datetime.now(timezone.utc)
            batch.export_format = format
            await db.commit()
            return str(path)
