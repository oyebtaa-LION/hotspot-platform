#!/bin/bash
# =============================================================================
# POSTGRESQL INITIALIZATION SCRIPT
# Runs on first container startup to create database, users, and extensions
# =============================================================================

set -e

# Wait for PostgreSQL to be ready
until pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"; do
    echo "Waiting for PostgreSQL..."
    sleep 2
done

echo "PostgreSQL is ready, running initialization..."

# Create extensions
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- UUID generation
    CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
    CREATE EXTENSION IF NOT EXISTS "pgcrypto";
    
    -- Statistics and monitoring
    CREATE EXTENSION IF NOT EXISTS "pg_stat_statements";
    CREATE EXTENSION IF NOT EXISTS "pg_trgm";
    CREATE EXTENSION IF NOT EXISTS "btree_gin";
    CREATE EXTENSION IF NOT EXISTS "btree_gist";
    
    -- Partitioning support
    CREATE EXTENSION IF NOT EXISTS "pg_partman";
    
    -- JSONB enhancements
    CREATE EXTENSION IF NOT EXISTS "jsonb_plpython3u" || true;
EOSQL

# Create application user with limited privileges
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- Create app user if not exists
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'hotspot_app') THEN
            CREATE ROLE hotspot_app WITH LOGIN PASSWORD '${APP_DB_PASSWORD:-hotspot_app_password}';
        END IF;
    END
    \$\$;
    
    -- Grant schema usage
    GRANT USAGE ON SCHEMA public TO hotspot_app;
    GRANT CREATE ON SCHEMA public TO hotspot_app;
    
    -- Grant default privileges for future tables
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hotspot_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO hotspot_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO hotspot_app;
    
    -- Grant on existing tables (will be run after migrations)
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hotspot_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hotspot_app;
    GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO hotspot_app;
EOSQL

# Create FreeRADIUS database user
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'freeradius') THEN
            CREATE ROLE freeradius WITH LOGIN PASSWORD '${RADIUS_DB_PASSWORD:-freeradius_password}';
        END IF;
    END
    \$\$;
    
    -- Grant minimal privileges for FreeRADIUS
    GRANT USAGE ON SCHEMA public TO freeradius;
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO freeradius;
    GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO freeradius;
    
    -- Specific grants for RADIUS tables
    GRANT SELECT, INSERT, UPDATE ON radacct, radcheck, radreply, radusergroup, radgroupcheck, radgroupreply, radpostauth, nas TO freeradius;
    GRANT USAGE, SELECT ON SEQUENCES radacct_radacctid_seq, radcheck_id_seq, radreply_id_seq, radusergroup_id_seq, radgroupcheck_id_seq, radgroupreply_id_seq, radpostauth_id_seq, nas_id_seq TO freeradius;
EOSQL

# Set up partitioning for radacct (accounting table)
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- This will be created by migrations, but we can set up the partition function
    -- The actual partitioned table creation happens in Alembic migrations
    CREATE SCHEMA IF NOT EXISTS partman;
    GRANT USAGE ON SCHEMA partman TO hotspot_app;
EOSQL

echo "PostgreSQL initialization complete!"