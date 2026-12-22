#!/bin/bash
# =============================================================================
# NGINX ENTRYPOINT - Runtime Configuration
# Substitutes environment variables in nginx configs
# =============================================================================

set -e

# Function to substitute environment variables in config files
substitute_env() {
    local file="$1"
    if [[ -f "$file" ]]; then
        # Create a temporary file with substituted values
        envsubst '${ADMIN_DOMAIN} ${PORTAL_DOMAIN} ${API_DOMAIN} ${SSL_CERT_PATH} ${SSL_KEY_PATH}' < "$file" > "$file.tmp"
        mv "$file.tmp" "$file"
    fi
}

# Substitute in main config
substitute_env "/etc/nginx/nginx.conf"

# Substitute in all server configs
for config in /etc/nginx/conf.d/*.conf; do
    substitute_env "$config"
done

# Test nginx configuration
echo "Testing Nginx configuration..."
nginx -t

echo "Nginx configuration complete"