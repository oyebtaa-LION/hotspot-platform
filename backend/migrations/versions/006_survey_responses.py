"""Add survey_responses table for portal survey / NPS capture.

Revision ID: 006
Revises: 005
Create Date: 2026-07-20

Captures guest satisfaction survey + NPS submissions from the captive portal.
Tenant-scoped with the same RLS `tenant_isolation` pattern used across the
platform so tenant analytics queries are naturally isolated.
"""
from alembic import op

revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


DDL = """
CREATE TABLE IF NOT EXISTS survey_responses (
    id            uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    location_id   uuid REFERENCES locations(id) ON DELETE SET NULL,
    nas_id        uuid,
    session_ref   varchar(128),
    rating        integer,          -- 1..5 satisfaction
    nps_score     integer,          -- 0..10 net promoter
    answers       jsonb NOT NULL DEFAULT '{}'::jsonb,
    guest_email   varchar(255),
    guest_mac     varchar(17),
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_survey_responses_tenant_id ON survey_responses (tenant_id);
CREATE INDEX IF NOT EXISTS ix_survey_responses_location ON survey_responses (location_id);
CREATE INDEX IF NOT EXISTS ix_survey_responses_created_at ON survey_responses (created_at);

ALTER TABLE survey_responses ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE tablename = 'survey_responses' AND policyname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON survey_responses
            USING (tenant_id = (current_setting('app.current_tenant_id', true))::uuid);
    END IF;
END $$;
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS survey_responses")
