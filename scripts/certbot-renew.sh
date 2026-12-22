#!/bin/bash
# =============================================================================
# CERTBOT RENEWAL SCRIPT
# Run via cron to automatically renew certificates
# =============================================================================

set -e

DOMAINS="${DOMAINS:-}"
EMAIL="${CERTBOT_EMAIL:-}"
WEBROOT="/var/www/certbot"
STAGING="${CERTBOT_STAGING:-0}"
NGINX_CONTAINER="${NGINX_CONTAINER:-nginx}"

STAGING_FLAG=""
if [[ "$STAGING" == "1" ]]; then
    STAGING_FLAG="--staging"
fi

echo "[$(date)] Starting certificate renewal check..."

certbot renew \
    --webroot \
    --webroot-path="$WEBROOT" \
    --non-interactive \
    --quiet \
    $STAGING_FLAG \
    --deploy-hook "docker kill --signal=HUP $NGINX_CONTAINER"

echo "[$(date)] Certificate renewal check completed"