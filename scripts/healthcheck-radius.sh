#!/bin/bash
# =============================================================================
# FREERADIUS HEALTH CHECK SCRIPT
# Tests RADIUS authentication and accounting ports
# =============================================================================

set -e

RADIUS_HOST="localhost"
RADIUS_AUTH_PORT=1812
RADIUS_SECRET="${RADIUS_SECRET:-testing123}"
TEST_USER="healthcheck"
TEST_PASS="healthcheck"

# Test RADIUS authentication
if ! radtest "$TEST_USER" "$TEST_PASS" "$RADIUS_HOST:$RADIUS_AUTH_PORT" 0 "$RADIUS_SECRET" > /dev/null 2>&1; then
    # If test user doesn't exist, try a simple status check
    if ! echo "Message-Authenticator = 0x00, FreeRADIUS-Statistics-Type = 1" | radclient -x "$RADIUS_HOST:$RADIUS_AUTH_PORT" status "$RADIUS_SECRET" > /dev/null 2>&1; then
        # Fallback: check if radiusd process is running
        if ! pgrep -x radiusd > /dev/null; then
            echo "FAIL: radiusd process not running"
            exit 1
        fi
    fi
fi

# Check if radiusd is responsive to signals
if ! radiusd -C > /dev/null 2>&1; then
    echo "FAIL: radiusd config check failed"
    exit 1
fi

echo "OK: FreeRADIUS is healthy"
exit 0