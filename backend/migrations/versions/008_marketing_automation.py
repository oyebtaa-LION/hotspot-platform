"""Marketing consent, campaigns, recipients and delivery events.
Revision ID: 008; Revises: 007
"""
from alembic import op
revision='008'; down_revision='007'; branch_labels=None; depends_on=None

def upgrade():
 op.execute("""
 CREATE TABLE IF NOT EXISTS marketing_contacts(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  location_id uuid REFERENCES locations(id) ON DELETE SET NULL, email varchar(320), phone varchar(50), first_name varchar(120), last_name varchar(120), locale varchar(10) NOT NULL DEFAULT 'en', timezone varchar(50) NOT NULL DEFAULT 'UTC',
  email_consent boolean NOT NULL DEFAULT false, sms_consent boolean NOT NULL DEFAULT false, consent_source varchar(80) NOT NULL, consent_at timestamptz, consent_ip inet, consent_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
  unsubscribed_at timestamptz, unsubscribe_token_hash varchar(64) NOT NULL, tags jsonb NOT NULL DEFAULT '[]'::jsonb, metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK(email IS NOT NULL OR phone IS NOT NULL), UNIQUE(tenant_id,email), UNIQUE(tenant_id,phone));
 CREATE INDEX IF NOT EXISTS ix_marketing_contacts_consent ON marketing_contacts(tenant_id,email_consent,sms_consent) WHERE unsubscribed_at IS NULL;
 CREATE TABLE IF NOT EXISTS campaigns(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE, location_id uuid REFERENCES locations(id) ON DELETE SET NULL,
  name varchar(180) NOT NULL, channel varchar(20) NOT NULL CHECK(channel IN('email','sms')), status varchar(30) NOT NULL DEFAULT 'draft' CHECK(status IN('draft','scheduled','running','completed','cancelled')),
  subject varchar(255), content text NOT NULL, audience jsonb NOT NULL DEFAULT '{}'::jsonb, scheduled_at timestamptz, started_at timestamptz, completed_at timestamptz,
  created_by uuid, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
 CREATE INDEX IF NOT EXISTS ix_campaigns_due ON campaigns(status,scheduled_at) WHERE status='scheduled';
 CREATE TABLE IF NOT EXISTS campaign_recipients(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE, campaign_id uuid NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE, contact_id uuid NOT NULL REFERENCES marketing_contacts(id) ON DELETE CASCADE,
  destination varchar(320) NOT NULL, status varchar(30) NOT NULL DEFAULT 'queued' CHECK(status IN('queued','sent','delivered','failed','blocked','unsubscribed')),
  provider varchar(50), provider_message_id varchar(255), error_code varchar(80), error_message text, queued_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, delivered_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE(campaign_id,contact_id));
 CREATE INDEX IF NOT EXISTS ix_campaign_recipients_status ON campaign_recipients(campaign_id,status);
 CREATE TABLE IF NOT EXISTS campaign_events(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE, campaign_id uuid NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE, recipient_id uuid REFERENCES campaign_recipients(id) ON DELETE CASCADE,
  event_type varchar(40) NOT NULL CHECK(event_type IN('queued','sent','delivered','failed','blocked','unsubscribed','opened','clicked')), provider_event_id varchar(255), metadata jsonb NOT NULL DEFAULT '{}'::jsonb, occurred_at timestamptz NOT NULL DEFAULT now(), UNIQUE(provider_event_id));
 CREATE INDEX IF NOT EXISTS ix_campaign_events_campaign ON campaign_events(campaign_id,event_type,occurred_at DESC);
 ALTER TABLE marketing_contacts ENABLE ROW LEVEL SECURITY; ALTER TABLE campaigns ENABLE ROW LEVEL SECURITY; ALTER TABLE campaign_recipients ENABLE ROW LEVEL SECURITY; ALTER TABLE campaign_events ENABLE ROW LEVEL SECURITY;
 DROP POLICY IF EXISTS tenant_isolation ON marketing_contacts; CREATE POLICY tenant_isolation ON marketing_contacts USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 DROP POLICY IF EXISTS tenant_isolation ON campaigns; CREATE POLICY tenant_isolation ON campaigns USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 DROP POLICY IF EXISTS tenant_isolation ON campaign_recipients; CREATE POLICY tenant_isolation ON campaign_recipients USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 DROP POLICY IF EXISTS tenant_isolation ON campaign_events; CREATE POLICY tenant_isolation ON campaign_events USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 """)
def downgrade(): op.execute("DROP TABLE IF EXISTS campaign_events,campaign_recipients,campaigns,marketing_contacts CASCADE")
