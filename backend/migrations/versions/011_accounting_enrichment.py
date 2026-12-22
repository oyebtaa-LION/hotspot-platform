"""RADIUS accounting device profiles. Revision 011."""
from alembic import op
revision='011';down_revision='010';branch_labels=None;depends_on=None
def upgrade():
 op.execute("""
 CREATE TABLE IF NOT EXISTS device_profiles(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  device_mac varchar(50) NOT NULL,first_seen_at timestamptz NOT NULL,last_seen_at timestamptz NOT NULL,last_username varchar(64),last_nas_ip varchar(15),last_location_id uuid REFERENCES locations(id) ON DELETE SET NULL,
  usernames jsonb NOT NULL DEFAULT '[]'::jsonb,location_ids jsonb NOT NULL DEFAULT '[]'::jsonb,total_sessions bigint NOT NULL DEFAULT 0,total_seconds bigint NOT NULL DEFAULT 0,total_upload_bytes bigint NOT NULL DEFAULT 0,total_download_bytes bigint NOT NULL DEFAULT 0,is_currently_active boolean NOT NULL DEFAULT false,
  enriched_at timestamptz NOT NULL DEFAULT now(),created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),UNIQUE(tenant_id,device_mac));
 CREATE INDEX IF NOT EXISTS ix_device_profiles_tenant_seen ON device_profiles(tenant_id,last_seen_at DESC);
 ALTER TABLE device_profiles ENABLE ROW LEVEL SECURITY;
 DROP POLICY IF EXISTS tenant_isolation ON device_profiles;CREATE POLICY tenant_isolation ON device_profiles USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 """)
def downgrade():op.execute("DROP TABLE IF EXISTS device_profiles CASCADE")
