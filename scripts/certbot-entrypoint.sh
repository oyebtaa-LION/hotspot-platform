#!/bin/bash
# =============================================================================
# CERTBOT ENTRYPOINT - SSL Certificate Management
# Obtains and renews Let's Encrypt certificates
# =============================================================================

set -e

# Configuration
DOMAINS="${DOMAINS:-}"
EMAIL="${CERTBOT_EMAIL:-}"
WEBROOT="/var/www/certbot"
CERT_DIR="/etc/letsencrypt"
NGINX_CONTAINER="${NGINX_CONTAINER:-nginx}"
STAGING="${CERTBOT_STAGING:-0}"

# Validate required variables
if [[ -z "$DOMAINS" ]]; then
    echo "ERROR: DOMAINS environment variable is required"
    exit 1
fi

if [[ -z "$EMAIL" ]]; then
    echo "ERROR: CERTBOT_EMAIL environment variable is required"
    exit 1
fi

# Convert comma-separated domains to certbot format
DOMAIN_ARGS=""
for DOMAIN in $(echo "$DOMAINS" | tr ',' ' '); do
    DOMAIN_ARGS="$DOMAIN_ARGS -d $DOMAIN"
done

# Staging flag
STAGING_FLAG=""
if [[ "$STAGING" == "1" ]]; then
    STAGING_FLAG="--staging"
    echo "Using Let's Encrypt STAGING environment"
fi

# Function to obtain certificates
obtain_certificates() {
    echo "Obtaining certificates for: $DOMAINS"
    
    certbot certonly \
        --webroot \
        --webroot-path="$WEBROOT" \
        $DOMAIN_ARGS \
        --email "$EMAIL" \
        --agree-tos \
        --non-interactive \
        --no-eff-email \
        --expand \
        $STAGING_FLAG \
        --keep-until-expiring
}

# Function to renew certificates
renew_certificates() {
    echo "Attempting certificate renewal..."
    certbot renew \
        --webroot \
        --webroot-path="$WEBROOT" \
        --non-interactive \
        --quiet \
        $STAGING_FLAG \
        --deploy-hook "nginx -s reload"
}

# Function to reload nginx
reload_nginx() {
    echo "Reloading Nginx..."
    docker kill --signal=HUP "$NGINX_CONTAINER" 2>/dev/null || true
}

# Initial certificate obtain
if [[ ! -d "$CERT_DIR/live/$(echo $DOMAINS | cut -d',' -f1)" ]]; then
    obtain_certificates
    reload_nginx
else
    echo "Certificates already exist, checking renewal..."
    renew_certificates
    reload_nginx
fi

# Start cron for automatic renewal
echo "Starting certificate renewal cron job..."
echo "0 0,12 * * * root /usr/local/bin/certbot-renew.sh >> /var/log/certbot-renew.log 2>&1" > /etc/cron.d/certbot-renew
chmod 644 /etc/cron.d/certbot-renew
cron -f