"""Relax audit_logs.user_id foreign key.

Revision ID: 005
Revises: 004
Create Date: 2026-07-20

Rationale
---------
`audit_logs.user_id` originally carried a FK to `users(id)`. In the live
deployment, administrative actors are stored in `admin_users` (not `users`),
and audit events can also originate from `system` / `webhook` actors that have
no row in any single actor table. A hard single-table FK therefore rejects
legitimate audit writes (ForeignKeyViolationError) and makes the audit trail
un-writable for the very actions it is meant to record.

Audit logs are append-only, cross-actor records; actor attribution is captured
by `user_id` + `tenant_id` + the action namespace. We drop the rigid FK so the
audit trail can record superadmin, tenant-admin, system and webhook actors
uniformly. Referential correctness for audit actors is enforced at the
application layer instead.
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: only drop if present.
    op.execute(
        "ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_user_id_fkey"
    )


def downgrade() -> None:
    # Recreate the original FK. NOTE: this will fail if audit_logs contains
    # user_id values that do not exist in users(id) — acceptable for a
    # downgrade path that restores the stricter (and incompatible) constraint.
    op.execute(
        """
        ALTER TABLE audit_logs
        ADD CONSTRAINT audit_logs_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
        """
    )
