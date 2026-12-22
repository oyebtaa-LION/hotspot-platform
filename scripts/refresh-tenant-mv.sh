#!/usr/bin/env bash
# =============================================================================
# MATERIALIZED VIEW REFRESH SCRIPT FOR FREERADIUS MULTI-TENANT
# Runs every 30 seconds via systemd timer or cron
# =============================================================================
# Location: /usr/local/bin/refresh-tenant-mv.sh
# Systemd: /etc/systemd/system/refresh-tenant-mv.service + .timer
# =============================================================================

set -euo pipefail

# Configuration
DB_HOST="${POSTGRES_HOST:-postgresql}"
DB_PORT="${POSTGRES_PORT:-5432}"
DB_NAME="${POSTGRES_DB:-hotspot}"
DB_USER="${POSTGRES_USER:-freeradius}"
DB_PASSWORD="${POSTGRES_PASSWORD}"
MV_NAME="mv_tenant_active_subscriptions"
LOCK_FILE="/var/lock/refresh-tenant-mv.lock"
LOG_FILE="/var/log/freeradius/mv-refresh.log"
MAX_RUNTIME=25  # seconds (must be < 30s interval)

# Logging function
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

# Ensure log directory exists
mkdir -p "$(dirname "$LOG_FILE")"
mkdir -p "$(dirname "$LOCK_FILE")"

# Prevent overlapping runs
exec 200>"$LOCK_FILE"
flock -n 200 || {
    log "WARN: Previous refresh still running, skipping"
    exit 0
}

log "INFO: Starting materialized view refresh for $MV_NAME"

START_TIME=$(date +%s)

# Refresh concurrently (non-blocking reads)
if PGPASSWORD="$DB_PASSWORD" psql \
    -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
    -c "REFRESH MATERIALIZED VIEW CONCURRENTLY $MV_NAME;" \
    >> "$LOG_FILE" 2>&1; then
    
    END_TIME=$(date +%s)
    DURATION=$((END_TIME - START_TIME))
    log "INFO: Refresh completed successfully in ${DURATION}s"
else
    END_TIME=$(date +%s)
    DURATION=$((END_TIME - START_TIME))
    log "ERROR: Refresh failed after ${DURATION}s"
    exit 1
fi

# Optional: Log MV statistics
ROW_COUNT=$(PGPASSWORD="$DB_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "SELECT count(*) FROM $MV_NAME;" 2>/dev/null | xargs)
log "INFO: MV now contains $ROW_COUNT active tenant subscriptions"

exit 0