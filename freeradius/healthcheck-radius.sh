#!/bin/sh
set -eu
# A nonexistent local test user must receive a signed RADIUS response. radtest
# returns non-zero for Access-Reject, so evaluate its output rather than status.
output="$(radtest healthcheck healthcheck 127.0.0.1 0 "${RADIUS_SECRET}" 2>&1 || true)"
printf '%s\n' "$output" | grep -Eq 'Access-Reject|Access-Accept'
