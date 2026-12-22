"""Stripe/PayPal checkout and webhook ledger. Revision 010."""
from alembic import op
revision='010';down_revision='009';branch_labels=None;depends_on=None
def upgrade():
 op.execute("""
 CREATE TABLE IF NOT EXISTS provider_checkouts(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  provider varchar(20) NOT NULL CHECK(provider IN('stripe','paypal')), reference varchar(255) NOT NULL,
  idempotency_key varchar(120) NOT NULL, amount numeric(12,2) NOT NULL CHECK(amount>0), currency varchar(3) NOT NULL,
  plan_interval varchar(20) NOT NULL CHECK(plan_interval IN('month','year')), status varchar(30) NOT NULL DEFAULT 'pending' CHECK(status IN('pending','submitted','approved','successful','failed','cancelled','expired')),
  provider_customer_id varchar(255), checkout_url varchar(1000), invoice_id uuid REFERENCES invoices(id) ON DELETE SET NULL,
  request_payload jsonb NOT NULL DEFAULT '{}'::jsonb,response_payload jsonb NOT NULL DEFAULT '{}'::jsonb,failure_reason text,
  submitted_at timestamptz,completed_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,idempotency_key),UNIQUE(provider,reference));
 CREATE INDEX IF NOT EXISTS ix_provider_checkouts_tenant ON provider_checkouts(tenant_id,status,created_at DESC);
 CREATE UNIQUE INDEX IF NOT EXISTS ux_invoices_provider_reference ON invoices(provider,provider_invoice_id) WHERE provider_invoice_id IS NOT NULL;
 CREATE TABLE IF NOT EXISTS provider_checkout_events(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  checkout_id uuid NOT NULL REFERENCES provider_checkouts(id) ON DELETE CASCADE,provider varchar(20) NOT NULL,event_id varchar(255) NOT NULL,event_type varchar(100) NOT NULL,
  payload jsonb NOT NULL,verified boolean NOT NULL DEFAULT false,processed boolean NOT NULL DEFAULT false,result jsonb NOT NULL DEFAULT '{}'::jsonb,error text,received_at timestamptz NOT NULL DEFAULT now(),processed_at timestamptz,
  UNIQUE(provider,event_id));
 CREATE INDEX IF NOT EXISTS ix_provider_checkout_events_checkout ON provider_checkout_events(checkout_id,received_at DESC);
 CREATE OR REPLACE FUNCTION resolve_provider_checkout(p_provider varchar,p_reference varchar)
 RETURNS TABLE(id uuid,tenant_id uuid,status varchar,amount numeric,currency varchar,plan_interval varchar,invoice_id uuid)
 LANGUAGE sql SECURITY DEFINER STABLE SET search_path=public AS $$ SELECT c.id,c.tenant_id,c.status,c.amount,c.currency,c.plan_interval,c.invoice_id FROM provider_checkouts c WHERE c.provider=p_provider AND c.reference=p_reference LIMIT 1 $$;
 REVOKE ALL ON FUNCTION resolve_provider_checkout(varchar,varchar) FROM PUBLIC;GRANT EXECUTE ON FUNCTION resolve_provider_checkout(varchar,varchar) TO hotspot;
 ALTER TABLE provider_checkouts ENABLE ROW LEVEL SECURITY;ALTER TABLE provider_checkout_events ENABLE ROW LEVEL SECURITY;
 DROP POLICY IF EXISTS tenant_isolation ON provider_checkouts;CREATE POLICY tenant_isolation ON provider_checkouts USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 DROP POLICY IF EXISTS tenant_isolation ON provider_checkout_events;CREATE POLICY tenant_isolation ON provider_checkout_events USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 """)
def downgrade():op.execute("DROP FUNCTION IF EXISTS resolve_provider_checkout(varchar,varchar);DROP TABLE IF EXISTS provider_checkout_events,provider_checkouts CASCADE")
