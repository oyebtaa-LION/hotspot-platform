"""African mobile money transaction and callback ledger. Revision 009."""
from alembic import op
revision='009';down_revision='008';branch_labels=None;depends_on=None
def upgrade():
 op.execute("""
 CREATE TABLE IF NOT EXISTS mobile_money_transactions(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  provider varchar(30) NOT NULL CHECK(provider IN('mpesa','mtn_momo','airtel_money')), reference varchar(120) NOT NULL,
  idempotency_key varchar(120) NOT NULL, phone varchar(32) NOT NULL, amount numeric(12,2) NOT NULL CHECK(amount>0), currency varchar(3) NOT NULL,
  purpose varchar(40) NOT NULL DEFAULT 'subscription' CHECK(purpose IN('subscription','portal_package','invoice')),
  plan_interval varchar(20) CHECK(plan_interval IN('month','year')), invoice_id uuid REFERENCES invoices(id) ON DELETE SET NULL,
  status varchar(30) NOT NULL DEFAULT 'pending' CHECK(status IN('pending','submitted','successful','failed','cancelled','expired')),
  provider_reference varchar(255), provider_status varchar(100), callback_token_hash varchar(64) NOT NULL,
  request_payload jsonb NOT NULL DEFAULT '{}'::jsonb, response_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  failure_reason text, submitted_at timestamptz, completed_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,idempotency_key), UNIQUE(provider,reference));
 CREATE INDEX IF NOT EXISTS ix_mobile_money_tenant_status ON mobile_money_transactions(tenant_id,status,created_at DESC);
 CREATE TABLE IF NOT EXISTS mobile_money_events(
  id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  transaction_id uuid NOT NULL REFERENCES mobile_money_transactions(id) ON DELETE CASCADE, provider varchar(30) NOT NULL,
  event_id varchar(255) NOT NULL, event_type varchar(80) NOT NULL, payload jsonb NOT NULL, processed boolean NOT NULL DEFAULT false,
  result jsonb NOT NULL DEFAULT '{}'::jsonb, error text, received_at timestamptz NOT NULL DEFAULT now(), processed_at timestamptz,
  UNIQUE(provider,event_id));
 CREATE INDEX IF NOT EXISTS ix_mobile_money_events_transaction ON mobile_money_events(transaction_id,received_at DESC);
 CREATE OR REPLACE FUNCTION resolve_mobile_money_callback(p_provider varchar,p_reference varchar)
 RETURNS TABLE(id uuid,tenant_id uuid,status varchar,callback_token_hash varchar,amount numeric,currency varchar,purpose varchar,plan_interval varchar,invoice_id uuid)
 LANGUAGE sql SECURITY DEFINER STABLE SET search_path=public AS $$ SELECT t.id,t.tenant_id,t.status,t.callback_token_hash,t.amount,t.currency,t.purpose,t.plan_interval,t.invoice_id FROM mobile_money_transactions t WHERE t.provider=p_provider AND t.reference=p_reference LIMIT 1 $$;
 REVOKE ALL ON FUNCTION resolve_mobile_money_callback(varchar,varchar) FROM PUBLIC; GRANT EXECUTE ON FUNCTION resolve_mobile_money_callback(varchar,varchar) TO hotspot;
 ALTER TABLE mobile_money_transactions ENABLE ROW LEVEL SECURITY;ALTER TABLE mobile_money_events ENABLE ROW LEVEL SECURITY;
 DROP POLICY IF EXISTS tenant_isolation ON mobile_money_transactions;CREATE POLICY tenant_isolation ON mobile_money_transactions USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 DROP POLICY IF EXISTS tenant_isolation ON mobile_money_events;CREATE POLICY tenant_isolation ON mobile_money_events USING(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid) WITH CHECK(tenant_id=NULLIF(current_setting('app.current_tenant_id',true),'')::uuid);
 """)
def downgrade():op.execute("DROP FUNCTION IF EXISTS resolve_mobile_money_callback(varchar,varchar);DROP TABLE IF EXISTS mobile_money_events,mobile_money_transactions CASCADE")
