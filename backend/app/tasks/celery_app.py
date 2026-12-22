"""Celery configuration for asynchronous platform work."""
from __future__ import annotations

import os
from celery import Celery

broker_url = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6380/1")
result_backend = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6380/2")

celery_app = Celery(
    "hotspot_platform",
    broker=broker_url,
    backend=result_backend,
    include=["app.tasks.marketing", "app.tasks.accounting"],
)
celery_app.conf.update(
    task_default_queue="default",
    task_acks_late=True,
    worker_prefetch_multiplier=4,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)


@celery_app.task(name="hotspot.health.ping")
def ping() -> dict[str, str]:
    """Small operational task used to verify broker/worker readiness."""
    return {"status": "ok"}
