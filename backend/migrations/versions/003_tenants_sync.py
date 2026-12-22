"""Sync tenants table with ORM model columns.

Revision ID: 003
Revises: 002
Create Date: 2026-07-18 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '003'
down_revision = '002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add columns that the ORM model expects but don't exist in the DB yet
    op.add_column('tenants', sa.Column('email', postgresql.CITEXT(), nullable=True, server_default=sa.text("'unknown@example.com'")))
    op.add_column('tenants', sa.Column('company_name', sa.String(255), nullable=True))
    op.add_column('tenants', sa.Column('contact_name', sa.String(255), nullable=True))
    op.add_column('tenants', sa.Column('phone', sa.String(50), nullable=True))
    op.add_column('tenants', sa.Column('address_line1', sa.String(255), nullable=True))
    op.add_column('tenants', sa.Column('address_line2', sa.String(255), nullable=True))
    op.add_column('tenants', sa.Column('city', sa.String(100), nullable=True))
    op.add_column('tenants', sa.Column('state_province', sa.String(100), nullable=True))
    op.add_column('tenants', sa.Column('postal_code', sa.String(20), nullable=True))
    op.add_column('tenants', sa.Column('country', sa.String(2), server_default=sa.text("'NG'"), nullable=False))
    op.add_column('tenants', sa.Column('timezone', sa.String(50), server_default=sa.text("'Africa/Lagos'"), nullable=False))
    op.add_column('tenants', sa.Column('locale', sa.String(10), server_default=sa.text("'en'"), nullable=False))
    op.add_column('tenants', sa.Column('status', sa.String(20), server_default=sa.text("'trial'"), nullable=False))
    # Populate company_name from existing name column
    op.execute("UPDATE tenants SET company_name = COALESCE(company_name, name)")


def downgrade() -> None:
    op.drop_column('tenants', 'status')
    op.drop_column('tenants', 'locale')
    op.drop_column('tenants', 'timezone')
    op.drop_column('tenants', 'country')
    op.drop_column('tenants', 'postal_code')
    op.drop_column('tenants', 'state_province')
    op.drop_column('tenants', 'city')
    op.drop_column('tenants', 'address_line2')
    op.drop_column('tenants', 'address_line1')
    op.drop_column('tenants', 'phone')
    op.drop_column('tenants', 'contact_name')
    op.drop_column('tenants', 'company_name')
    op.drop_column('tenants', 'email')
