"""
Celery Configuration for Hotspot Platform
Background task processing with Redis broker
"""
from kombu import Queue

from app.core.config import settings


# Broker settings
broker_url = settings.CELERY_BROKER_URL
result_backend = settings.CELERY_RESULT_BACKEND

# Task settings
task_serializer = "json"
result_serializer = "json"
accept_content = ["json"]
timezone = "UTC"
enable_utc = True

# Task routing
task_routes = {
    "app.tasks.vouchers.*": {"queue": "vouchers"},
    "app.tasks.nas.*": {"queue": "nas"},
    "app.tasks.billing.*": {"queue": "billing"},
    "app.tasks.notifications.*": {"queue": "notifications"},
    "app.tasks.maintenance.*": {"queue": "maintenance"},
}

# Queue definitions
task_queues = (
    Queue("default", routing_key="default"),
    Queue("vouchers", routing_key="vouchers"),
    Queue("nas", routing_key="nas"),
    Queue("billing", routing_key="billing"),
    Queue("notifications", routing_key="notifications"),
    Queue("maintenance", routing_key="maintenance"),
)

# Worker settings
worker_prefetch_multiplier = 4
worker_max_tasks_per_child = 1000
worker_disable_rate_limits = False

# Task execution settings
task_acks_late = True
task_reject_on_worker_lost = True
task_track_started = True

# Result settings
result_expires = 3600  # 1 hour
result_compression = "gzip"

# Beat schedule (periodic tasks)
beat_schedule = {
    # Refresh tenant materialized view every 30 seconds
    "refresh-tenant-mv": {
        "task": "app.tasks.maintenance.refresh_tenant_mv",
        "schedule": 30.0,
    },
    # Check expired subscriptions every 5 minutes
    "check-expired-subscriptions": {
        "task": "app.tasks.billing.check_expired_subscriptions",
        "schedule": 300.0,
    },
    # Send expiry notifications daily at 9 AM
    "send-expiry-notifications": {
        "task": "app.tasks.notifications.send_expiry_notifications",
        "schedule": "crontab(hour=9, minute=0)",
    },
    # Cleanupcoming vouchers cleanup daily at 3 AM
    "cleanup-expired-vouchers": {
        "task": "app.tasks.vouchers.cleanup_expired_vouchers",
        "schedule": "crontab(hour=3, minute=0)",
    },
    # Sync NAS devices every 15 minutes
    "sync-nas-devices": {
        "task": "app.tasks.nas.sync_all_nas_devices",
        "schedule": 900.0,
    },
}

# Monitoring
worker_send_task_events = True
task_send_sent_event = True

# Security
worker_hijack_root_logger = False
worker_log_color = False