#!/bin/bash
# =============================================================================
# FREERADIUS ENTRYPOINT - Dynamic Configuration
# Generates config from environment variables
# =============================================================================

set -e

CONFIG_DIR="/etc/freeradius/3.0"

# Function to substitute environment variables in config files
substitute_env() {
    local file="$1"
    if [[ -f "$file" ]]; then
        # Use envsubst to replace ${VAR} patterns
        envsubst < "$file" > "$file.tmp" && mv "$file.tmp" "$file"
    fi
}

# Substitute in SQL module config
substitute_env "$CONFIG_DIR/mods-available/sql"

# Substitute in radiusd.conf
substitute_env "$CONFIG_DIR/radiusd.conf"

# Substitute in clients.conf
substitute_env "$CONFIG_DIR/clients.conf"

# Substitute in queries.conf
substitute_env "$CONFIG_DIR/mods-config/sql/main/postgresql/queries.conf"

# Generate dynamic clients from database if needed
if [[ "${DYNAMIC_CLIENTS:-true}" == "true" ]]; then
    echo "Dynamic clients enabled - FreeRADIUS will read from SQL"
fi

# Set up logging
mkdir -p /var/log/freeradius
chown -R freerad:freerad /var/log/freeradius

# Run config test
echo "Testing FreeRADIUS configuration..."
radiusd -C

echo "FreeRADIUS configuration complete"