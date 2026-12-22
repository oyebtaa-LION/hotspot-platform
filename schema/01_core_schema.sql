-- =============================================================================
-- MULTI-TENANT CLOUD HOTSPOT MANAGEMENT PLATFORM
-- Core PostgreSQL Schema (PostgreSQL 15+)
-- =============================================================================
-- Design Principles:
--   1. Multi-tenancy via tenant_id on ALL tables (row-level security ready)
--   2. SaaS billing state drives RADIUS authorization at the query layer
--   3. Zero JOINs in hot path - views + partial indexes for authorization
--   4. Immutable audit trails for billing/payment events
-- =============================================================================

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "citext";

-- =============================================================================
-- ENUMS (Type-safe, indexable, self-documenting)
-- =============================================================================
CREATE TYPE tenant_status AS ENUM ('active', 'suspended', 'cancelled', 'trial');
CREATE TYPE subscription_status AS ENUM ('active', 'past_due', 'suspended', 'cancelled', 'trialing', 'incomplete');
CREATE TYPE billing_interval AS ENUM ('monthly', 'quarterly', 'yearly');
CREATE TYPE plan_tier AS ENUM ('starter', 'professional', 'enterprise', 'custom');
CREATE TYPE package_type AS ENUM ('voucher', 'username_password', 'social_login', 'mac_auth');
CREATE TYPE voucher_status AS ENUM ('unused', 'used', 'expired', 'revoked', 'printing');
CREATE TYPE nas_type AS ENUM ('mikrotik', 'ubiquiti', 'cisco', 'aruba', 'generic');
CREATE TYPE payment_provider AS ENUM ('stripe', 'paddle', 'manual', 'bank_transfer');
CREATE TYPE webhook_event_type AS ENUM (
    'subscription.created', 'subscription.updated', 'subscription.cancelled',
    'subscription.past_due', 'subscription.recovered', 'invoice.paid',
    'invoice.payment_failed', 'customer.updated'
);

-- =============================================================================
-- 1. TENANTS (Network Operators / B2B Customers)
-- =============================================================================
CREATE TABLE tenants (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email           CITEXT NOT NULL UNIQUE,
    company_name    VARCHAR(255) NOT NULL,
    contact_name    VARCHAR(255),
    phone           VARCHAR(50),
    address_line1   VARCHAR(255),
    address_line2   VARCHAR(255),
    city            VARCHAR(100),
    state_province  VARCHAR(100),
    postal_code     VARCHAR(20),
    country         CHAR(2) DEFAULT 'NG', -- ISO 3166-1 alpha-2
    timezone        VARCHAR(50) DEFAULT 'Africa/Lagos',
    locale          VARCHAR(10) DEFAULT 'en',
    status          tenant_status NOT NULL DEFAULT 'trial',
    trial_ends_at   TIMESTAMPTZ,
    settings        JSONB NOT NULL DEFAULT '{
        "branding": {"logo_url": null, "primary_color": "#2563eb"},
        "notifications": {"email_on_voucher_low": true, "email_on_expiry": true},
        "radius": {"default_session_timeout": 3600, "default_idle_timeout": 600}
    }'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at      TIMESTAMPTZ
);

CREATE INDEX idx_tenants_status ON tenants(status) WHERE deleted_at IS NULL;
CREATE INDEX idx_tenants_email ON tenants(email) WHERE deleted_at IS NULL;

-- =============================================================================
-- 2. SAAS PLANS (Pricing tiers managed by Superadmin)
-- =============================================================================
CREATE TABLE saas_plans (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name                    VARCHAR(100) NOT NULL UNIQUE,
    tier                    plan_tier NOT NULL DEFAULT 'starter',
    description             TEXT,
    price_monthly_cents     INTEGER NOT NULL DEFAULT 0, -- Stored in cents (kobo)
    price_yearly_cents      INTEGER NOT NULL DEFAULT 0,
    currency                CHAR(3) NOT NULL DEFAULT 'NGN',
    -- Quotas / Limits
    max_routers             INTEGER NOT NULL DEFAULT 5,
    max_locations           INTEGER NOT NULL DEFAULT 3,
    max_packages            INTEGER NOT NULL DEFAULT 10,
    max_vouchers_per_month  INTEGER NOT NULL DEFAULT 10000,
    max_concurrent_users    INTEGER NOT NULL DEFAULT 500,
    -- Feature flags
    features                JSONB NOT NULL DEFAULT '{
        "api_access": false,
        "custom_branding": false,
        "advanced_analytics": false,
        "webhook_notifications": false,
        "white_label_portal": false,
        "multi_admin": false
    }'::jsonb,
    stripe_price_id_monthly VARCHAR(100),
    stripe_price_id_yearly  VARCHAR(100),
    paddle_price_id_monthly VARCHAR(100),
    paddle_price_id_yearly  VARCHAR(100),
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order              INTEGER NOT NULL DEFAULT 0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_saas_plans_tier_active ON saas_plans(tier, is_active);

-- =============================================================================
-- 3. TENANT SUBSCRIPTIONS (Billing state - drives RADIUS gate)
-- =============================================================================
CREATE TABLE tenant_subscriptions (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    saas_plan_id            UUID NOT NULL REFERENCES saas_plans(id) ON DELETE RESTRICT,
    -- Billing cycle
    status                  subscription_status NOT NULL DEFAULT 'incomplete',
    billing_interval        billing_interval NOT NULL DEFAULT 'monthly',
    current_period_start    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    current_period_end      TIMESTAMPTZ NOT NULL, -- CRITICAL: Expiry timestamp for RADIUS gate
    trial_ends_at           TIMESTAMPTZ,
    cancelled_at            TIMESTAMPTZ,
    cancel_at_period_end    BOOLEAN NOT NULL DEFAULT FALSE,
    -- Payment provider linkage
    payment_provider        payment_provider NOT NULL DEFAULT 'stripe',
    provider_customer_id    VARCHAR(255),
    provider_subscription_id VARCHAR(255),
    provider_price_id       VARCHAR(255),
    -- Usage tracking (for metered billing / quota enforcement)
    usage_routers           INTEGER NOT NULL DEFAULT 0,
    usage_locations         INTEGER NOT NULL DEFAULT 0,
    usage_vouchers_this_period INTEGER NOT NULL DEFAULT 0,
    usage_reset_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Metadata
    metadata                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Critical partial indexes for the RADIUS authorization hot path
CREATE INDEX idx_tenant_subscriptions_tenant_active
    ON tenant_subscriptions(tenant_id)
    WHERE status IN ('active', 'trialing') AND current_period_end > NOW();

CREATE INDEX idx_tenant_subscriptions_expiry_check
    ON tenant_subscriptions(tenant_id, current_period_end)
    WHERE status IN ('active', 'trialing', 'past_due');

CREATE INDEX idx_tenant_subscriptions_provider_sub
    ON tenant_subscriptions(provider_subscription_id)
    WHERE provider_subscription_id IS NOT NULL;

-- =============================================================================
-- 4. LOCATIONS (Physical hotspot sites per tenant)
-- =============================================================================
CREATE TABLE locations (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name                VARCHAR(255) NOT NULL,
    description         TEXT,
    address_line1       VARCHAR(255),
    address_line2       VARCHAR(255),
    city                VARCHAR(100),
    state_province      VARCHAR(100),
    country             CHAR(2) DEFAULT 'NG',
    latitude            NUMERIC(10, 8),
    longitude           NUMERIC(11, 8),
    timezone            VARCHAR(50) DEFAULT 'Africa/Lagos',
    -- Captive portal customization per location
    portal_settings     JSONB NOT NULL DEFAULT '{
        "theme": "default",
        "logo_url": null,
        "background_url": null,
        "terms_url": null,
        "privacy_url": null,
        "custom_css": "",
        "supported_languages": ["en"],
        "default_language": "en",
        "show_social_login": false,
        "social_providers": []
    }'::jsonb,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at          TIMESTAMPTZ
);

CREATE INDEX idx_locations_tenant_active ON locations(tenant_id, is_active) WHERE deleted_at IS NULL;

-- =============================================================================
-- 5. NETWORK ACCESS SERVERS (NAS / Routers) - Multi-tenant isolation
-- =============================================================================
CREATE TABLE nas_devices (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    location_id         UUID REFERENCES locations(id) ON DELETE SET NULL,
    name                VARCHAR(255) NOT NULL,
    nas_type            nas_type NOT NULL DEFAULT 'mikrotik',
    ip_address          INET NOT NULL, -- NAS IP (for RADIUS client auth)
    secret              VARCHAR(255) NOT NULL, -- RADIUS shared secret (encrypted at rest)
    coa_port            INTEGER NOT NULL DEFAULT 3799, -- Change of Authorization port
    coa_secret          VARCHAR(255), -- CoA secret (can differ from RADIUS secret)
    -- MikroTik specific
    mikrotik_api_host   INET,
    mikrotik_api_port   INTEGER DEFAULT 8728,
    mikrotik_api_user   VARCHAR(100),
    mikrotik_api_pass   VARCHAR(255), -- Encrypted
    mikrotik_use_ssl    BOOLEAN DEFAULT FALSE,
    -- Configuration
    description         TEXT,
    tags                TEXT[] DEFAULT '{}',
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at          TIMESTAMPTZ,
    UNIQUE (tenant_id, ip_address) -- One NAS per IP per tenant
);

CREATE INDEX idx_nas_devices_tenant_active ON nas_devices(tenant_id, is_active) WHERE deleted_at IS NULL;
CREATE INDEX idx_nas_devices_ip ON nas_devices(ip_address) WHERE deleted_at IS NULL;

-- =============================================================================
-- 6. HOTSPOT PACKAGES (Tenant-defined Wi-Fi access profiles)
-- =============================================================================
CREATE TABLE hotspot_packages (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    location_id             UUID REFERENCES locations(id) ON DELETE SET NULL, -- NULL = global to tenant
    name                    VARCHAR(255) NOT NULL,
    description             TEXT,
    package_type            package_type NOT NULL DEFAULT 'voucher',
    -- Pricing (for voucher sales)
    price_cents             INTEGER NOT NULL DEFAULT 0,
    currency                CHAR(3) NOT NULL DEFAULT 'NGN',
    -- RADIUS Attributes (mapped to MikroTik / standard RADIUS)
    -- Speed limits (format: "5M/10M" = 5Mbps down / 10Mbps up)
    rate_limit_download     VARCHAR(50), -- e.g., "5M", "10M", "1G"
    rate_limit_upload       VARCHAR(50),
    -- Session limits
    session_timeout         INTEGER, -- Seconds (0 = unlimited)
    idle_timeout            INTEGER, -- Seconds
    simultaneous_use        INTEGER NOT NULL DEFAULT 1, -- Max concurrent devices
    -- Volume caps
    volume_limit_bytes      BIGINT, -- Total bytes (0 = unlimited)
    volume_limit_daily_bytes BIGINT, -- Daily reset cap
    -- Validity
    validity_days           INTEGER NOT NULL DEFAULT 1, -- Voucher validity from first use
    validity_hours          INTEGER NOT NULL DEFAULT 0, -- Additional hours
    -- RADIUS Reply Attributes (JSON for flexibility)
    radius_reply            JSONB NOT NULL DEFAULT '{}'::jsonb, -- e.g., {"Mikrotik-Address-List": "vip_users"}
    -- MikroTik specific generated attributes (computed on save)
    mikrotik_rate_limit     VARCHAR(100) GENERATED ALWAYS AS (
        CASE
            WHEN rate_limit_download IS NOT NULL AND rate_limit_upload IS NOT NULL
            THEN rate_limit_download || '/' || rate_limit_upload
            WHEN rate_limit_download IS NOT NULL
            THEN rate_limit_download || '/' || rate_limit_download
            ELSE NULL
        END
    ) STORED,
    -- Access control
    allowed_nas_ids         UUID[] DEFAULT '{}', -- Empty = all tenant NAS
    blocked_nas_ids         UUID[] DEFAULT '{}',
    -- Scheduling
    time_restrictions       JSONB DEFAULT '[]'::jsonb, -- [{"days":[1,2,3], "start":"08:00", "end":"22:00"}]
    -- Status
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order              INTEGER NOT NULL DEFAULT 0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at              TIMESTAMPTZ,
    UNIQUE (tenant_id, name)
);

CREATE INDEX idx_hotspot_packages_tenant_active ON hotspot_packages(tenant_id, is_active) WHERE deleted_at IS NULL;
CREATE INDEX idx_hotspot_packages_location ON hotspot_packages(location_id) WHERE location_id IS NOT NULL;

-- =============================================================================
-- 7. VOUCHERS (Alpha-numeric access codes tied to packages)
-- =============================================================================
CREATE TABLE vouchers (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    package_id              UUID NOT NULL REFERENCES hotspot_packages(id) ON DELETE RESTRICT,
    batch_id                UUID, -- References voucher_batches.id
    code                    VARCHAR(64) NOT NULL, -- The actual voucher code (hashed for security)
    code_hash               VARCHAR(255) NOT NULL, -- bcrypt/argon2 hash of code
    -- Status tracking
    status                  voucher_status NOT NULL DEFAULT 'unused',
    used_by_mac             MACADDR,
    used_by_nas_id          UUID REFERENCES nas_devices(id) ON DELETE SET NULL,
    used_at                 TIMESTAMPTZ,
    expires_at              TIMESTAMPTZ, -- Absolute expiry (creation + validity)
    -- Session tracking (populated by RADIUS accounting)
    session_started_at      TIMESTAMPTZ,
    session_ends_at         TIMESTAMPTZ,
    total_bytes_up          BIGINT DEFAULT 0,
    total_bytes_down        BIGINT DEFAULT 0,
    total_session_time      INTEGER DEFAULT 0, -- Seconds
    -- Printing / distribution
    printed_at              TIMESTAMPTZ,
    printed_by              UUID, -- Admin user ID
    metadata                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Partial indexes for high-performance lookups
CREATE INDEX idx_vouchers_tenant_code_hash ON vouchers(tenant_id, code_hash) WHERE status = 'unused';
CREATE INDEX idx_vouchers_package_status ON vouchers(package_id, status);
CREATE INDEX idx_vouchers_batch ON vouchers(batch_id) WHERE batch_id IS NOT NULL;
CREATE INDEX idx_vouchers_expires ON vouchers(expires_at) WHERE status IN ('unused', 'used') AND expires_at IS NOT NULL;

-- =============================================================================
-- 8. VOUCHER BATCHES (Bulk generation tracking)
-- =============================================================================
CREATE TABLE voucher_batches (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    package_id              UUID NOT NULL REFERENCES hotspot_packages(id) ON DELETE RESTRICT,
    name                    VARCHAR(255) NOT NULL,
    quantity                INTEGER NOT NULL,
    code_length             INTEGER NOT NULL DEFAULT 10,
    code_charset            VARCHAR(64) NOT NULL DEFAULT 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789', -- No ambiguous chars
    prefix                  VARCHAR(20) DEFAULT '',
    suffix                  VARCHAR(20) DEFAULT '',
    status                  VARCHAR(50) NOT NULL DEFAULT 'pending', -- pending, generating, completed, failed
    generated_count         INTEGER NOT NULL DEFAULT 0,
    exported_at             TIMESTAMPTZ,
    exported_by             UUID,
    export_format           VARCHAR(20), -- csv, pdf, qr_pdf
    error_message           TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at            TIMESTAMPTZ
);

CREATE INDEX idx_voucher_batches_tenant ON voucher_batches(tenant_id, created_at DESC);

-- =============================================================================
-- 9. USER ACCOUNTS (Username/password accounts for tenants)
-- =============================================================================
CREATE TABLE user_accounts (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    package_id              UUID NOT NULL REFERENCES hotspot_packages(id) ON DELETE RESTRICT,
    username                CITEXT NOT NULL,
    password_hash           VARCHAR(255) NOT NULL, -- bcrypt/argon2
    email                   CITEXT,
    phone                   VARCHAR(50),
    full_name               VARCHAR(255),
    -- Status
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    is_locked               BOOLEAN NOT NULL DEFAULT FALSE,
    failed_login_attempts   INTEGER NOT NULL DEFAULT 0,
    locked_until            TIMESTAMPTZ,
    last_login_at           TIMESTAMPTZ,
    last_login_nas_id       UUID REFERENCES nas_devices(id) ON DELETE SET NULL,
    -- Validity
    valid_from              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_until             TIMESTAMPTZ,
    -- RADIUS attributes override (per-user)
    radius_reply_override   JSONB DEFAULT '{}'::jsonb,
    metadata                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at              TIMESTAMPTZ,
    UNIQUE (tenant_id, username)
);

CREATE INDEX idx_user_accounts_tenant_active ON user_accounts(tenant_id, is_active) WHERE deleted_at IS NULL;
CREATE INDEX idx_user_accounts_package ON user_accounts(package_id);

-- =============================================================================
-- 10. RADIUS ACCOUNTING (radacct) - Partitioned by month for performance
-- =============================================================================
CREATE TABLE radacct (
    radacctid               BIGSERIAL PRIMARY KEY,
    acctsessionid           VARCHAR(64) NOT NULL,
    acctuniqueid            VARCHAR(64) NOT NULL,
    username                VARCHAR(253) NOT NULL,
    realm                   VARCHAR(64) DEFAULT '',
    nasipaddress            INET NOT NULL,
    nasportid               VARCHAR(253),
    nasporttype             VARCHAR(32),
    acctstarttime           TIMESTAMPTZ NOT NULL,
    acctupdatetime          TIMESTAMPTZ,
    acctstoptime            TIMESTAMPTZ,
    acctinterval            INTEGER,
    acctsessiontime         INTEGER,
    acctauthentic           VARCHAR(32),
    connectinfo_start       VARCHAR(50),
    connectinfo_stop        VARCHAR(50),
    acctinputoctets         BIGINT,
    acctoutputoctets        BIGINT,
    calledstationid         VARCHAR(50), -- MAC address
    callingstationid        VARCHAR(50), -- MAC address
    acctterminatecause      VARCHAR(32),
    servicetype             VARCHAR(32),
    framedprotocol          VARCHAR(32),
    framedipaddress         INET,
    framedipv6address       INET,
    framedipv6prefix        VARCHAR(255),
    delegatedipv6prefix     VARCHAR(255),
    -- Multi-tenant extensions
    tenant_id               UUID NOT NULL,
    package_id              UUID,
    location_id             UUID,
    -- Indexes created on partitions
    CONSTRAINT radacct_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
) PARTITION BY RANGE (acctstarttime);

-- Create monthly partitions (example for 2025-2026)
CREATE TABLE radacct_2025_01 PARTITION OF radacct FOR VALUES FROM ('2025-01-01') TO ('2025-02-01');
CREATE TABLE radacct_2025_02 PARTITION OF radacct FOR VALUES FROM ('2025-02-01') TO ('2025-03-01');
CREATE TABLE radacct_2025_03 PARTITION OF radacct FOR VALUES FROM ('2025-03-01') TO ('2025-04-01');
CREATE TABLE radacct_2025_04 PARTITION OF radacct FOR VALUES FROM ('2025-04-01') TO ('2025-05-01');
CREATE TABLE radacct_2025_05 PARTITION OF radacct FOR VALUES FROM ('2025-05-01') TO ('2025-06-01');
CREATE TABLE radacct_2025_06 PARTITION OF radacct FOR VALUES FROM ('2025-06-01') TO ('2025-07-01');
CREATE TABLE radacct_2025_07 PARTITION OF radacct FOR VALUES FROM ('2025-07-01') TO ('2025-08-01');
CREATE TABLE radacct_2025_08 PARTITION OF radacct FOR VALUES FROM ('2025-08-01') TO ('2025-09-01');
CREATE TABLE radacct_2025_09 PARTITION OF radacct FOR VALUES FROM ('2025-09-01') TO ('2025-10-01');
CREATE TABLE radacct_2025_10 PARTITION OF radacct FOR VALUES FROM ('2025-10-01') TO ('2025-11-01');
CREATE TABLE radacct_2025_11 PARTITION OF radacct FOR VALUES FROM ('2025-11-01') TO ('2025-12-01');
CREATE TABLE radacct_2025_12 PARTITION OF radacct FOR VALUES FROM ('2025-12-01') TO ('2026-01-01');
CREATE TABLE radacct_2026_01 PARTITION OF radacct FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
CREATE TABLE radacct_2026_02 PARTITION OF radacct FOR VALUES FROM ('2026-02-01') TO ('2026-03-01');
CREATE TABLE radacct_2026_03 PARTITION OF radacct FOR VALUES FROM ('2026-03-01') TO ('2026-04-01');
CREATE TABLE radacct_2026_04 PARTITION OF radacct FOR VALUES FROM ('2026-04-01') TO ('2026-05-01');
CREATE TABLE radacct_2026_05 PARTITION OF radacct FOR VALUES FROM ('2026-05-01') TO ('2026-06-01');
CREATE TABLE radacct_2026_06 PARTITION OF radacct FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');
CREATE TABLE radacct_2026_07 PARTITION OF radacct FOR VALUES FROM ('2026-07-01') TO ('2026-08-01');
CREATE TABLE radacct_2026_08 PARTITION OF radacct FOR VALUES FROM ('2026-08-01') TO ('2026-09-01');
CREATE TABLE radacct_2026_09 PARTITION OF radacct FOR VALUES FROM ('2026-09-01') TO ('2026-10-01');
CREATE TABLE radacct_2026_10 PARTITION OF radacct FOR VALUES FROM ('2026-10-01') TO ('2026-11-01');
CREATE TABLE radacct_2026_11 PARTITION OF radacct FOR VALUES FROM ('2026-11-01') TO ('2026-12-01');
CREATE TABLE radacct_2026_12 PARTITION OF radacct FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');

-- Indexes on each partition (created via script in production)
-- CREATE INDEX ON radacct_YYYY_MM (tenant_id, acctstarttime);
-- CREATE INDEX ON radacct_YYYY_MM (username, acctstarttime);
-- CREATE INDEX ON radacct_YYYY_MM (nasipaddress, acctstarttime);
-- CREATE INDEX ON radacct_YYYY_MM (acctuniqueid);

-- =============================================================================
-- 11. RADCHECK (FreeRADIUS auth credentials) - Multi-tenant
-- =============================================================================
CREATE TABLE radcheck (
    id          BIGSERIAL PRIMARY KEY,
    username    VARCHAR(253) NOT NULL,
    attribute   VARCHAR(64) NOT NULL DEFAULT 'Cleartext-Password',
    op          VARCHAR(2) NOT NULL DEFAULT ':=',
    value       VARCHAR(253) NOT NULL,
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    entity_type VARCHAR(20) NOT NULL, -- 'voucher', 'user_account', 'mac_auth'
    entity_id   UUID NOT NULL, -- References vouchers.id or user_accounts.id
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_radcheck_tenant_username ON radcheck(tenant_id, username);
CREATE INDEX idx_radcheck_entity ON radcheck(entity_type, entity_id);

-- =============================================================================
-- 12. RADREPLY (Per-user RADIUS reply attributes)
-- =============================================================================
CREATE TABLE radreply (
    id          BIGSERIAL PRIMARY KEY,
    username    VARCHAR(253) NOT NULL,
    attribute   VARCHAR(64) NOT NULL,
    op          VARCHAR(2) NOT NULL DEFAULT ':=',
    value       VARCHAR(253) NOT NULL,
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    entity_type VARCHAR(20) NOT NULL,
    entity_id   UUID NOT NULL,
    priority    INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_radreply_tenant_username ON radreply(tenant_id, username);
CREATE INDEX idx_radreply_entity ON radreply(entity_type, entity_id);

-- =============================================================================
-- 13. RADGROUPREPLY (Group-based reply attributes per tenant)
-- =============================================================================
CREATE TABLE radgroupreply (
    id          BIGSERIAL PRIMARY KEY,
    groupname   VARCHAR(64) NOT NULL,
    attribute   VARCHAR(64) NOT NULL,
    op          VARCHAR(2) NOT NULL DEFAULT ':=',
    value       VARCHAR(253) NOT NULL,
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    priority    INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_radgroupreply_tenant_group ON radgroupreply(tenant_id, groupname);

-- =============================================================================
-- 14. RADUSERGROUP (User to group mapping)
-- =============================================================================
CREATE TABLE radusergroup (
    id          BIGSERIAL PRIMARY KEY,
    username    VARCHAR(253) NOT NULL,
    groupname   VARCHAR(64) NOT NULL,
    priority    INTEGER NOT NULL DEFAULT 0,
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_radusergroup_tenant_user ON radusergroup(tenant_id, username);
CREATE UNIQUE INDEX idx_radusergroup_unique ON radusergroup(tenant_id, username, groupname);

-- =============================================================================
-- 15. NAS TABLE (FreeRADIUS client compatibility)
-- =============================================================================
CREATE TABLE nas (
    id          INTEGER PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    nasname     VARCHAR(255) NOT NULL,
    shortname   VARCHAR(64),
    type        VARCHAR(30) DEFAULT 'other',
    ports       INTEGER,
    secret      VARCHAR(60) NOT NULL,
    server      VARCHAR(64),
    community   VARCHAR(50),
    description VARCHAR(200),
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_nas_tenant_nasname ON nas(tenant_id, nasname);

-- =============================================================================
-- 16. WEBHOOK EVENTS (Audit trail for payment provider events)
-- =============================================================================
CREATE TABLE webhook_events (
    id                      UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    payment_provider        payment_provider NOT NULL,
    event_type              webhook_event_type NOT NULL,
    provider_event_id       VARCHAR(255) NOT NULL, -- Stripe event ID, etc.
    tenant_id               UUID REFERENCES tenants(id) ON DELETE SET NULL,
    subscription_id         UUID REFERENCES tenant_subscriptions(id) ON DELETE SET NULL,
    payload                 JSONB NOT NULL,
    processed               BOOLEAN NOT NULL DEFAULT FALSE,
    processed_at            TIMESTAMPTZ,
    processing_error        TEXT,
    retry_count             INTEGER NOT NULL DEFAULT 0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (payment_provider, provider_event_id)
);

CREATE INDEX idx_webhook_events_tenant ON webhook_events(tenant_id, created_at DESC);
CREATE INDEX idx_webhook_events_unprocessed ON webhook_events(processed, retry_count) WHERE NOT processed AND retry_count < 5;

-- =============================================================================
-- 17. AUDIT LOG (Immutable system events)
-- =============================================================================
CREATE TABLE audit_logs (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID REFERENCES tenants(id) ON DELETE SET NULL,
    actor_type      VARCHAR(20) NOT NULL, -- 'superadmin', 'tenant_admin', 'system', 'webhook'
    actor_id        UUID, -- User ID or system identifier
    action          VARCHAR(100) NOT NULL,
    resource_type   VARCHAR(50) NOT NULL,
    resource_id     UUID,
    old_values      JSONB,
    new_values      JSONB,
    ip_address      INET,
    user_agent      TEXT,
    request_id      UUID,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
) PARTITION BY RANGE (created_at);

-- Monthly audit partitions
CREATE TABLE audit_logs_2025_01 PARTITION OF audit_logs FOR VALUES FROM ('2025-01-01') TO ('2025-02-01');
CREATE TABLE audit_logs_2025_02 PARTITION OF audit_logs FOR VALUES FROM ('2025-02-01') TO ('2025-03-01');
CREATE TABLE audit_logs_2025_03 PARTITION OF audit_logs FOR VALUES FROM ('2025-03-01') TO ('2025-04-01');
CREATE TABLE audit_logs_2025_04 PARTITION OF audit_logs FOR VALUES FROM ('2025-04-01') TO ('2025-05-01');
CREATE TABLE audit_logs_2025_05 PARTITION OF audit_logs FOR VALUES FROM ('2025-05-01') TO ('2025-06-01');
CREATE TABLE audit_logs_2025_06 PARTITION OF audit_logs FOR VALUES FROM ('2025-06-01') TO ('2025-07-01');
CREATE TABLE audit_logs_2025_07 PARTITION OF audit_logs FOR VALUES FROM ('2025-07-01') TO ('2025-08-01');
CREATE TABLE audit_logs_2025_08 PARTITION OF audit_logs FOR VALUES FROM ('2025-08-01') TO ('2025-09-01');
CREATE TABLE audit_logs_2025_09 PARTITION OF audit_logs FOR VALUES FROM ('2025-09-01') TO ('2025-10-01');
CREATE TABLE audit_logs_2025_10 PARTITION OF audit_logs FOR VALUES FROM ('2025-10-01') TO ('2025-11-01');
CREATE TABLE audit_logs_2025_11 PARTITION OF audit_logs FOR VALUES FROM ('2025-11-01') TO ('2025-12-01');
CREATE TABLE audit_logs_2025_12 PARTITION OF audit_logs FOR VALUES FROM ('2025-12-01') TO ('2026-01-01');
CREATE TABLE audit_logs_2026_01 PARTITION OF audit_logs FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
CREATE TABLE audit_logs_2026_02 PARTITION OF audit_logs FOR VALUES FROM ('2026-02-01') TO ('2026-03-01');
CREATE TABLE audit_logs_2026_03 PARTITION OF audit_logs FOR VALUES FROM ('2026-03-01') TO ('2026-04-01');
CREATE TABLE audit_logs_2026_04 PARTITION OF audit_logs FOR VALUES FROM ('2026-04-01') TO ('2026-05-01');
CREATE TABLE audit_logs_2026_05 PARTITION OF audit_logs FOR VALUES FROM ('2026-05-01') TO ('2026-06-01');
CREATE TABLE audit_logs_2026_06 PARTITION OF audit_logs FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');
CREATE TABLE audit_logs_2026_07 PARTITION OF audit_logs FOR VALUES FROM ('2026-07-01') TO ('2026-08-01');
CREATE TABLE audit_logs_2026_08 PARTITION OF audit_logs FOR VALUES FROM ('2026-08-01') TO ('2026-09-01');
CREATE TABLE audit_logs_2026_09 PARTITION OF audit_logs FOR VALUES FROM ('2026-09-01') TO ('2026-10-01');
CREATE TABLE audit_logs_2026_10 PARTITION OF audit_logs FOR VALUES FROM ('2026-10-01') TO ('2026-11-01');
CREATE TABLE audit_logs_2026_11 PARTITION OF audit_logs FOR VALUES FROM ('2026-11-01') TO ('2026-12-01');
CREATE TABLE audit_logs_2026_12 PARTITION OF audit_logs FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');

CREATE INDEX idx_audit_logs_tenant ON audit_logs(tenant_id, created_at DESC);
CREATE INDEX idx_audit_logs_resource ON audit_logs(resource_type, resource_id);