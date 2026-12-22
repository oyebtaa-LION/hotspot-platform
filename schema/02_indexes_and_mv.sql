-- =============================================================================
-- MIGRATION: Materialized View & Indexes for RADIUS Hot Path Performance
-- =============================================================================
-- Run AFTER core schema (01_core_schema.sql)
-- =============================================================================

-- =============================================================================
-- MATERIALIZED VIEW: Active Tenant Subscriptions
-- Refreshed every 30 seconds via pg_cron for sub-minute subscription changes
-- =============================================================================
CREATE MATERIALIZED VIEW mv_tenant_active_subscriptions AS
SELECT ts.tenant_id
FROM tenant_subscriptions ts
INNER JOIN tenants t ON ts.tenant_id = t.id
WHERE ts.status = 'active'
  AND ts.current_period_end > NOW()
  AND t.status = 'active'
  AND t.deleted_at IS NULL;

CREATE UNIQUE INDEX idx_mv_tenant_active_subs ON mv_tenant_active_subscriptions(tenant_id);

-- =============================================================================
-- REFRESH FUNCTION (for pg_cron)
-- =============================================================================
CREATE OR REPLACE FUNCTION refresh_mv_tenant_active_subscriptions()
RETURNS void LANGUAGE sql AS $$
    REFRESH MATERIALIZED VIEW CONCURRENTLY mv_tenant_active_subscriptions;
$$;

-- Schedule via pg_cron (run after pg_cron extension is created)
-- SELECT cron.schedule('refresh-tenant-subs-mv', '*/30 * * * *', 'SELECT refresh_mv_tenant_active_subscriptions();');

-- =============================================================================
-- CORE INDEXES FOR RADIUS HOT PATH
-- =============================================================================

-- radcheck: Primary lookup by tenant + username (authorize_check_query)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radcheck_tenant_username 
    ON radcheck(tenant_id, username);

-- radreply: Reply attributes by tenant + username (authorize_reply_query)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radreply_tenant_username 
    ON radreply(tenant_id, username);

-- radgroupcheck: Group check items
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radgroupcheck_tenant_group 
    ON radgroupcheck(tenant_id, groupname);

-- radgroupreply: Group reply attributes
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radgroupreply_tenant_group 
    ON radgroupreply(tenant_id, groupname);

-- radusergroup: User-to-group mapping
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radusergroup_tenant_user 
    ON radusergroup(tenant_id, username);

-- NAS lookup: Critical for tenant resolution (get_tenant_id_query)
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_nas_tenant_nasname 
    ON nas(tenant_id, nasname);

-- =============================================================================
-- PARTITIONED RADACCT INDEXES (Run on each partition after creation)
-- =============================================================================
-- These are templates - run against each partition or use pg_partman

-- Active sessions index (simultaneous_use_query - CRITICAL)
-- CREATE INDEX ON radacct_YYYY_MM (tenant_id, username) WHERE acctstoptime IS NULL;

-- Session lookup by unique ID (accounting updates)
-- CREATE INDEX ON radacct_YYYY_MM (tenant_id, acctuniqueid) WHERE acctstoptime IS NULL;

-- Time-range queries (reporting)
-- CREATE INDEX ON radacct_YYYY_MM (tenant_id, acctstarttime);

-- =============================================================================
-- TENANT SUBSCRIPTION INDEXES (Billing automation
-- =============================================================================
-- Already created in core schema as partial indexes:
-- idx_tenant_subscriptions_tenant_active (status active + period valid)
-- idx_tenant_subscriptions_expiry_check (expiry monitoring)

-- =============================================================================
-- RADPOSTAUTH INDEXES (Authentication logging)
-- =============================================================================
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radpostauth_tenant_time 
    ON radpostauth(tenant_id, authdate DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_radpostauth_username 
    ON radpostauth(username, authdate DESC);

-- =============================================================================
-- VOUCHER INDEXES
-- =============================================================================
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_vouchers_tenant_package_status 
    ON vouchers(tenant_id, package_id, status);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_vouchers_code_hash_lookup 
    ON vouchers(code_hash) WHERE status = 'unused';

-- =============================================================================
-- USER ACCOUNTS INDEXES
-- =============================================================================
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_user_accounts_tenant_username 
    ON user_accounts(tenant_id, username) WHERE deleted_at IS NULL;

-- =============================================================================
-- AUDIT LOG INDEXES (Partitioned - created per partition)
-- =============================================================================
-- Template for each partition:
-- CREATE INDEX ON audit_logs_YYYY_MM (tenant_id, created_at DESC);
-- CREATE INDEX ON audit_logs_YYYY_MM (resource_type, resource_id);

-- =============================================================================
-- WEBHOOK EVENTS INDEXES
-- =============================================================================
-- Already created in core schema:
-- idx_webhook_events_tenant
-- idx_webhook_events_unprocessed

-- =============================================================================
-- STATISTICS TARGETS (Improve planner estimates)
-- =============================================================================
ALTER TABLE radcheck ALTER COLUMN tenant_id SET STATISTICS 1000;
ALTER TABLE radcheck ALTER COLUMN username SET STATISTICS 1000;
ALTER TABLE radreply ALTER COLUMN tenant_id SET STATISTICS 1000;
ALTER TABLE radreply ALTER COLUMN username SET STATISTICS 1000;
ALTER TABLE radacct_2025_01 ALTER COLUMN tenant_id SET STATISTICS 1000;
ALTER TABLE radacct_2025_01 ALTER COLUMN username SET STATISTICS 1000;
-- Repeat for other partitions...

-- =============================================================================
-- AUTOVACUUM TUNING FOR HIGH-WRITE TABLES
-- =============================================================================
ALTER TABLE radacct_2025_01 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_02 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_03 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_04 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_05 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_06 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_07 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_08 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_09 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_10 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_11 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE radacct_2025_12 SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02);

-- Voucher batches (bulk inserts)
ALTER TABLE vouchers SET (autovacuum_vacuum_scale_factor = 0.1, autovacuum_analyze_scale_factor = 0.05);
ALTER TABLE voucher_batches SET (autovacuum_vacuum_scale_factor = 0.1, autovacuum_analyze_scale_factor = 0.05);

-- =============================================================================
-- ROW LEVEL SECURITY (RLS) POLICIES - ENABLE FOR MULTI-TENANT ISOLATION
-- =============================================================================
-- Enable RLS on all tenant-scoped tables
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE locations ENABLE ROW LEVEL SECURITY;
ALTER TABLE nas_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE hotspot_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE vouchers ENABLE ROW LEVEL SECURITY;
ALTER TABLE voucher_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE radcheck ENABLE ROW LEVEL SECURITY;
ALTER TABLE radreply ENABLE ROW LEVEL SECURITY;
ALTER TABLE radgroupcheck ENABLE ROW LEVEL SECURITY;
ALTER TABLE radgroupreply ENABLE ROW LEVEL SECURITY;
ALTER TABLE radusergroup ENABLE ROW LEVEL SECURITY;
ALTER TABLE nas ENABLE ROW LEVEL SECURITY;
ALTER TABLE radacct ENABLE ROW LEVEL SECURITY;
ALTER TABLE radpostauth ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_events ENABLE ROW LEVEL SECURITY;

-- Policy: Tenants can only see their own data
-- Superadmin role bypasses RLS (BYPASSRLS)

CREATE POLICY tenant_isolation ON tenants
    FOR ALL TO tenant_role
    USING (id = current_setting('app.current_tenant_id')::UUID)
    WITH CHECK (id = current_setting('app.current_tenant_id')::UUID);

CREATE POLICY tenant_subs_isolation ON tenant_subscriptions
    FOR ALL TO tenant_role
    USING (tenant_id = current_setting('app.current_tenant_id')::UUID)
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id')::UUID);

-- Repeat for all tenant-scoped tables...
-- (Full RLS policies in separate migration 03_rls_policies.sql)

-- =============================================================================
-- FUNCTION: Set tenant context for RLS
-- =============================================================================
CREATE OR REPLACE FUNCTION set_tenant_context(tenant_uuid UUID)
RETURNS void LANGUAGE sql AS $$
    SET LOCAL app.current_tenant_id = tenant_uuid;
$$;

CREATE OR REPLACE FUNCTION clear_tenant_context()
RETURNS void LANGUAGE sql AS $$
    RESET app.current_tenant_id;
$$;