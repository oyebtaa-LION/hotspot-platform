"""Add PMS integration, event, guest-voucher and folio-post tables.

Revision ID: 007
Revises: 006
Create Date: 2026-07-30
"""
from alembic import op

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS pms_integrations (
        id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        location_id uuid REFERENCES locations(id) ON DELETE SET NULL,
        package_id uuid NOT NULL REFERENCES hotspot_packages(id) ON DELETE RESTRICT,
        name varchar(150) NOT NULL,
        provider varchar(30) NOT NULL CHECK (provider IN ('opera','ids','custom')),
        status varchar(30) NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','error')),
        webhook_token_hash varchar(64) NOT NULL,
        webhook_token_prefix varchar(12) NOT NULL,
        config jsonb NOT NULL DEFAULT '{}'::jsonb,
        auto_issue_voucher boolean NOT NULL DEFAULT true,
        align_expiry_to_checkout boolean NOT NULL DEFAULT true,
        folio_posting_enabled boolean NOT NULL DEFAULT false,
        last_event_at timestamptz,
        last_error text,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        deleted_at timestamptz,
        UNIQUE (tenant_id, name)
    );
    CREATE INDEX IF NOT EXISTS ix_pms_integrations_tenant ON pms_integrations(tenant_id, status) WHERE deleted_at IS NULL;

    CREATE TABLE IF NOT EXISTS pms_events (
        id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        integration_id uuid NOT NULL REFERENCES pms_integrations(id) ON DELETE CASCADE,
        event_id varchar(255) NOT NULL,
        event_type varchar(30) NOT NULL CHECK (event_type IN ('check_in','check_out','reservation_update','folio_result')),
        reservation_id varchar(255),
        payload jsonb NOT NULL,
        status varchar(30) NOT NULL DEFAULT 'received' CHECK (status IN ('received','processed','ignored','failed')),
        result jsonb NOT NULL DEFAULT '{}'::jsonb,
        error text,
        received_at timestamptz NOT NULL DEFAULT now(),
        processed_at timestamptz,
        UNIQUE (integration_id, event_id)
    );
    CREATE INDEX IF NOT EXISTS ix_pms_events_tenant_received ON pms_events(tenant_id, received_at DESC);
    CREATE INDEX IF NOT EXISTS ix_pms_events_reservation ON pms_events(integration_id, reservation_id);

    CREATE TABLE IF NOT EXISTS guest_vouchers (
        id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        integration_id uuid NOT NULL REFERENCES pms_integrations(id) ON DELETE CASCADE,
        location_id uuid REFERENCES locations(id) ON DELETE SET NULL,
        voucher_id uuid NOT NULL REFERENCES vouchers(id) ON DELETE RESTRICT,
        reservation_id varchar(255) NOT NULL,
        guest_reference varchar(255),
        guest_name varchar(255),
        room_number varchar(100),
        arrival_at timestamptz,
        departure_at timestamptz,
        status varchar(30) NOT NULL DEFAULT 'active' CHECK (status IN ('active','checked_out','cancelled','expired')),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (integration_id, reservation_id)
    );
    CREATE INDEX IF NOT EXISTS ix_guest_vouchers_tenant_status ON guest_vouchers(tenant_id, status);

    CREATE TABLE IF NOT EXISTS folio_posts (
        id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
        tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
        integration_id uuid NOT NULL REFERENCES pms_integrations(id) ON DELETE CASCADE,
        guest_voucher_id uuid NOT NULL REFERENCES guest_vouchers(id) ON DELETE CASCADE,
        reservation_id varchar(255) NOT NULL,
        external_reference varchar(255),
        amount numeric(12,2) NOT NULL CHECK (amount >= 0),
        currency varchar(3) NOT NULL,
        description varchar(255) NOT NULL,
        status varchar(30) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','posted','failed','cancelled')),
        attempts integer NOT NULL DEFAULT 0,
        request_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        response_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        last_error text,
        posted_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_folio_posts_tenant_status ON folio_posts(tenant_id, status, created_at DESC);

    -- Public webhooks must resolve an integration before tenant context is known.
    -- Expose only the minimum token-routing fields through a fixed-search-path
    -- SECURITY DEFINER function; never return provider config or tenant data.
    CREATE OR REPLACE FUNCTION resolve_pms_webhook(p_id uuid)
    RETURNS TABLE(id uuid, tenant_id uuid, provider varchar, status varchar,
                  webhook_token_hash varchar, package_id uuid, location_id uuid,
                  auto_issue_voucher boolean, align_expiry_to_checkout boolean,
                  folio_posting_enabled boolean)
    LANGUAGE sql SECURITY DEFINER STABLE SET search_path = public AS $$
      SELECT i.id,i.tenant_id,i.provider,i.status,i.webhook_token_hash,
             i.package_id,i.location_id,i.auto_issue_voucher,
             i.align_expiry_to_checkout,i.folio_posting_enabled
      FROM pms_integrations i
      WHERE i.id=p_id AND i.status='active' AND i.deleted_at IS NULL
      LIMIT 1
    $$;
    REVOKE ALL ON FUNCTION resolve_pms_webhook(uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION resolve_pms_webhook(uuid) TO hotspot;

    ALTER TABLE pms_integrations ENABLE ROW LEVEL SECURITY;
    ALTER TABLE pms_events ENABLE ROW LEVEL SECURITY;
    ALTER TABLE guest_vouchers ENABLE ROW LEVEL SECURITY;
    ALTER TABLE folio_posts ENABLE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS tenant_isolation ON pms_integrations;
    CREATE POLICY tenant_isolation ON pms_integrations
      USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
      WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
    DROP POLICY IF EXISTS tenant_isolation ON pms_events;
    CREATE POLICY tenant_isolation ON pms_events
      USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
      WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
    DROP POLICY IF EXISTS tenant_isolation ON guest_vouchers;
    CREATE POLICY tenant_isolation ON guest_vouchers
      USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
      WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
    DROP POLICY IF EXISTS tenant_isolation ON folio_posts;
    CREATE POLICY tenant_isolation ON folio_posts
      USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
      WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_pms_webhook(uuid); DROP TABLE IF EXISTS folio_posts, guest_vouchers, pms_events, pms_integrations CASCADE")
