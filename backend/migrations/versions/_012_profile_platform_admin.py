"""Platform admin profiles and module permissions. Revision 012."""
from alembic import op
revision="012";down_revision="011";branch_labels=None;depends_on=None
UPGRADE_SQL="""
ALTER TYPE admin_role ADD VALUE IF NOT EXISTS 'PLATFORM_ADMIN';
ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS permissions jsonb NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS ix_admin_users_permissions ON admin_users USING gin(permissions);
"""
def upgrade(): op.execute(UPGRADE_SQL)
def downgrade():
 op.execute("DROP INDEX IF EXISTS ix_admin_users_permissions; ALTER TABLE admin_users DROP COLUMN IF EXISTS permissions")
