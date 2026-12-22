"""Consent-aware campaign scheduling and delivery tasks."""
import asyncio
import json
import os
import smtplib
from email.message import EmailMessage

from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.tasks.celery_app import celery_app


def _task_database():
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _set_tenant(db: AsyncSession, tenant_id: str) -> None:
    await db.execute(sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": tenant_id})


def _email_configured() -> bool:
    return bool(os.getenv("SMTP_HOST") and os.getenv("SMTP_USER") and os.getenv("SMTP_PASSWORD"))


def _sms_configured() -> bool:
    return bool(os.getenv("SMS_PROVIDER") and os.getenv("SMS_API_KEY"))


def _send_email(destination: str, subject: str | None, content: str) -> None:
    message = EmailMessage()
    message["From"] = os.getenv("EMAIL_FROM", "noreply@hotspot-platform.com")
    message["To"] = destination
    message["Subject"] = subject or "Message"
    message.set_content(content)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
        if os.getenv("SMTP_TLS", "true").lower() == "true":
            smtp.starttls()
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(message)


@celery_app.task(name="hotspot.marketing.dispatch_campaign", queue="default")
def dispatch_campaign(campaign_id: str):
    async def run():
        engine, session_factory = _task_database()
        try:
            async with session_factory() as db:
                campaign = (await db.execute(
                    sql_text("SELECT id,tenant_id,channel,subject,content,status FROM campaigns WHERE id=CAST(:id AS uuid)"),
                    {"id": campaign_id},
                )).mappings().first()
                if not campaign or campaign["status"] not in ("scheduled", "running"):
                    return {"status": "ignored"}

                tenant_id = str(campaign["tenant_id"])
                await _set_tenant(db, tenant_id)
                if campaign["status"] == "scheduled":
                    claimed = (await db.execute(
                        sql_text("UPDATE campaigns SET status='running',started_at=COALESCE(started_at,now()),updated_at=now() WHERE id=:id AND status='scheduled' RETURNING id"),
                        {"id": campaign["id"]},
                    )).first()
                    if not claimed:
                        return {"status": "ignored"}
                    await db.commit()
                    await _set_tenant(db, tenant_id)

                recipients = (await db.execute(
                    sql_text("""
                        SELECT r.id,r.destination,m.email_consent,m.sms_consent,m.unsubscribed_at
                        FROM campaign_recipients r
                        JOIN marketing_contacts m ON m.id=r.contact_id
                        WHERE r.campaign_id=:campaign_id AND r.status='queued'
                        ORDER BY r.queued_at FOR UPDATE SKIP LOCKED
                    """),
                    {"campaign_id": campaign["id"]},
                )).mappings().all()

                counts: dict[str, int] = {}
                for recipient in recipients:
                    allowed = recipient["unsubscribed_at"] is None and (
                        recipient["email_consent"] if campaign["channel"] == "email" else recipient["sms_consent"]
                    )
                    delivery_status = "blocked"
                    code = "consent_withdrawn" if not allowed else "provider_not_configured"
                    error = "Recipient has unsubscribed or withdrawn consent." if not allowed else f"{campaign['channel'].upper()} provider is not configured."
                    provider = None
                    if allowed and campaign["channel"] == "email" and _email_configured():
                        try:
                            _send_email(recipient["destination"], campaign["subject"], campaign["content"])
                            delivery_status, code, error, provider = "sent", None, None, "smtp"
                        except Exception as exc:
                            delivery_status, code, error = "failed", "provider_error", str(exc)[:500]
                    elif allowed and campaign["channel"] == "sms" and _sms_configured():
                        code, error = "adapter_not_implemented", "SMS credentials exist but no provider adapter is selected."

                    await db.execute(sql_text("""
                        UPDATE campaign_recipients
                        SET status=:status,provider=:provider,error_code=:code,error_message=:error,
                            sent_at=CASE WHEN :was_sent THEN now() ELSE sent_at END,updated_at=now()
                        WHERE id=:id
                    """), {"status": delivery_status, "provider": provider, "code": code, "error": error,
                            "was_sent": delivery_status == "sent", "id": recipient["id"]})
                    await db.execute(sql_text("""
                        INSERT INTO campaign_events(tenant_id,campaign_id,recipient_id,event_type,metadata)
                        VALUES(CAST(:tid AS uuid),:campaign_id,:recipient_id,:event_type,CAST(:metadata AS jsonb))
                    """), {"tid": tenant_id, "campaign_id": campaign["id"], "recipient_id": recipient["id"],
                            "event_type": delivery_status, "metadata": json.dumps({"source": "worker", "error_code": code})})
                    counts[delivery_status] = counts.get(delivery_status, 0) + 1

                await db.execute(sql_text("UPDATE campaigns SET status='completed',completed_at=now(),updated_at=now() WHERE id=:id"), {"id": campaign["id"]})
                await db.commit()
                return {"status": "completed", "counts": counts}
        finally:
            await engine.dispose()

    return asyncio.run(run())


@celery_app.task(name="hotspot.marketing.scan_due", queue="default")
def scan_due():
    async def run():
        engine, session_factory = _task_database()
        try:
            async with session_factory() as db:
                ids = (await db.execute(sql_text("SELECT id FROM campaigns WHERE status='scheduled' AND scheduled_at<=now() ORDER BY scheduled_at LIMIT 100"))).scalars().all()
                for campaign_id in ids:
                    dispatch_campaign.delay(str(campaign_id))
                return len(ids)
        finally:
            await engine.dispose()

    return asyncio.run(run())


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "marketing-due-every-minute": {"task": "hotspot.marketing.scan_due", "schedule": 60.0},
}
