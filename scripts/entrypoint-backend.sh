#!/bin/bash
# =============================================================================
# BACKEND ENTRYPOINT - Database Migrations & Initialization
# Hotspot Platform - FastAPI Application
# =============================================================================

set -e

# Wait for database to be ready
wait_for_db() {
    echo "Waiting for database..."
    while ! pg_isready -h "${DB_HOST:-postgres}" -p "${DB_PORT:-5432}" -U "${DB_USER:-hotspot}" -d "${DB_NAME:-hotspot}" > /dev/null 2>&1; do
        sleep 2
    done
    echo "Database is ready!"
}

# Wait for Redis to be ready
wait_for_redis() {
    echo "Waiting for Redis..."
    while ! redis-cli -h "${REDIS_HOST:-redis}" -p "${REDIS_PORT:-6379}" -a "${REDIS_PASSWORD}" ping > /dev/null 2>&1; do
        sleep 2
    done
    echo "Redis is ready!"
}

# Run database migrations
run_migrations() {
    echo "Running database migrations..."
    alembic upgrade head
    echo "Migrations completed!"
}

# Create initial superadmin if not exists
create_superadmin() {
    echo "Checking for superadmin user..."
    python -m app.scripts.create_superadmin
}

# Main execution
main() {
    # Wait for dependencies
    wait_for_db
    wait_for_redis
    
    # Run migrations
    run_migrations
    
    # Create superadmin
    create_superadmin
    
    # Start application
    echo "Starting application..."
    exec "$@"
}

main "$@"