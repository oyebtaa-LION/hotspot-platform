"""Initial migration - Hotspot Platform Schema

Revision ID: 001
Revises: 
Create Date: 2026-07-18 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Enable required extensions
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "pg_stat_statements"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "pg_trgm"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "btree_gin"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "btree_gist"')
    
    # =====================================================================
    # TENANTS TABLE
    # =====================================================================
    op.create_table(
        'tenants',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('slug', sa.String(100), nullable=False, unique=True),
        sa.Column('domain', sa.String(255), nullable=True, unique=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('subscription_tier', sa.String(50), nullable=False, server_default=sa.text("'starter'")),
        sa.Column('subscription_status', sa.String(50), nullable=False, server_default=sa.text("'trial'")),
        sa.Column('subscription_id', sa.String(255), nullable=True, unique=True),
        sa.Column('subscription_current_period_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('subscription_cancel_at_period_end', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('trial_ends_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('max_routers', sa.Integer(), nullable=False, server_default=sa.text('5')),
        sa.Column('max_vouchers', sa.Integer(), nullable=False, server_default=sa.text('10000')),
        sa.Column('max_users', sa.Integer(), nullable=False, server_default=sa.text('5000')),
        sa.Column('billing_email', sa.String(255), nullable=True),
        sa.Column('billing_name', sa.String(255), nullable=True),
        sa.Column('billing_address', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('stripe_customer_id', sa.String(255), nullable=True, unique=True),
        sa.Column('paddle_customer_id', sa.String(255), nullable=True, unique=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_tenants_slug', 'tenants', ['slug'], unique=True)
    op.create_index('ix_tenants_domain', 'tenants', ['domain'], unique=True)
    op.create_index('ix_tenants_subscription_status', 'tenants', ['subscription_status'])
    op.create_index('ix_tenants_stripe_customer_id', 'tenants', ['stripe_customer_id'])
    op.create_index('ix_tenants_deleted_at', 'tenants', ['deleted_at'])
    
    # =====================================================================
    # USERS TABLE
    # =====================================================================
    op.create_table(
        'users',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('username', sa.String(100), nullable=False),
        sa.Column('hashed_password', sa.String(255), nullable=False),
        sa.Column('full_name', sa.String(255), nullable=True),
        sa.Column('role', sa.String(50), nullable=False, server_default=sa.text("'tenant_admin'")),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('is_verified', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('is_superadmin', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('last_login', sa.DateTime(timezone=True), nullable=True),
        sa.Column('failed_login_attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('password_changed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('two_factor_enabled', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('two_factor_secret', sa.String(255), nullable=True),
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_users_tenant_id', 'users', ['tenant_id'])
    op.create_index('ix_users_email', 'users', ['email'], unique=True)
    op.create_index('ix_users_username', 'users', ['username'])
    op.create_index('ix_users_tenant_email', 'users', ['tenant_id', 'email'], unique=True)
    op.create_index('ix_users_deleted_at', 'users', ['deleted_at'])
    
    # =====================================================================
    # HOTSPOT PACKAGES TABLE
    # =====================================================================
    op.create_table(
        'hotspot_packages',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('price', sa.Numeric(10, 2), nullable=False, server_default=sa.text('0.00')),
        sa.Column('currency', sa.String(3), nullable=False, server_default=sa.text("'USD'")),
        sa.Column('download_speed', sa.BigInteger(), nullable=True, comment='Speed in bps (bits per second)'),
        sa.Column('upload_speed', sa.BigInteger(), nullable=True, comment='Speed in bps (bits per second)'),
        sa.Column('session_timeout', sa.Integer(), nullable=True, comment='Session timeout in seconds'),
        sa.Column('idle_timeout', sa.Integer(), nullable=True, comment='Idle timeout in seconds'),
        sa.Column('simultaneous_devices', sa.Integer(), nullable=False, server_default=sa.text('1')),
        sa.Column('data_limit', sa.BigInteger(), nullable=True, comment='Data limit in bytes'),
        sa.Column('uptime_limit', sa.Integer(), nullable=True, comment='Uptime limit in seconds'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('is_public', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('mikrotik_rate_limit', sa.String(255), nullable=True, comment='Generated MikroTik-Rate-Limit string'),
        sa.Column('mikrotik_session_timeout', sa.String(50), nullable=True, comment='MikroTik session timeout format'),
        sa.Column('mikrotik_idle_timeout', sa.String(50), nullable=True, comment='MikroTik idle timeout format'),
        sa.Column('radius_attributes', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_hotspot_packages_tenant_id', 'hotspot_packages', ['tenant_id'])
    op.create_index('ix_hotspot_packages_tenant_active', 'hotspot_packages', ['tenant_id', 'is_active'])
    op.create_index('ix_hotspot_packages_deleted_at', 'hotspot_packages', ['deleted_at'])
    
    # =====================================================================
    # VOUCHERS TABLE
    # =====================================================================
    op.create_table(
        'vouchers',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('package_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('hotspot_packages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('code', sa.String(64), nullable=False),
        sa.Column('password', sa.String(64), nullable=True, comment='Optional password for voucher'),
        sa.Column('batch_id', postgresql.UUID(as_uuid=True), nullable=True, comment='Groups vouchers from same batch'),
        sa.Column('status', sa.String(50), nullable=False, server_default=sa.text("'unused'")),
        sa.Column('used_by_mac', sa.String(17), nullable=True, comment='MAC address of device that used voucher'),
        sa.Column('used_by_username', sa.String(100), nullable=True, comment='RADIUS username when used'),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('session_start', sa.DateTime(timezone=True), nullable=True),
        sa.Column('session_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('bytes_used', sa.BigInteger(), nullable=False, server_default=sa.text('0')),
        sa.Column('session_time', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_vouchers_tenant_id', 'vouchers', ['tenant_id'])
    op.create_index('ix_vouchers_tenant_status', 'vouchers', ['tenant_id', 'status'])
    op.create_index('ix_vouchers_code', 'vouchers', ['code'], unique=True)
    op.create_index('ix_vouchers_batch_id', 'vouchers', ['batch_id'])
    op.create_index('ix_vouchers_package_id', 'vouchers', ['package_id'])
    op.create_index('ix_vouchers_expires_at', 'vouchers', ['expires_at'])
    op.create_index('ix_vouchers_deleted_at', 'vouchers', ['deleted_at'])
    
    # =====================================================================
    # NAS (NETWORK ACCESS SERVERS) TABLE
    # =====================================================================
    op.create_table(
        'nas',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('nas_type', sa.String(50), nullable=False, server_default=sa.text("'mikrotik'")),
        sa.Column('ip_address', sa.String(45), nullable=False, comment='IPv4 or IPv6 address'),
        sa.Column('secret', sa.String(255), nullable=False, comment='RADIUS shared secret'),
        sa.Column('coa_port', sa.Integer(), nullable=False, server_default=sa.text('3799')),
        sa.Column('coa_secret', sa.String(255), nullable=True, comment='CoA secret (separate from RADIUS secret)'),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('location', sa.String(255), nullable=True),
        sa.Column('latitude', sa.Numeric(10, 8), nullable=True),
        sa.Column('longitude', sa.Numeric(11, 8), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('api_username', sa.String(100), nullable=True, comment='MikroTik API username'),
        sa.Column('api_password', sa.String(255), nullable=True, comment='MikroTik API password (encrypted)'),
        sa.Column('api_port', sa.Integer(), nullable=True, comment='MikroTik API port (default 8728/8729)'),
        sa.Column('api_use_ssl', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('last_sync', sa.DateTime(timezone=True), nullable=True),
        sa.Column('sync_status', sa.String(50), nullable=True),
        sa.Column('sync_error', sa.Text(), nullable=True),
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_nas_tenant_id', 'nas', ['tenant_id'])
    op.create_index('ix_nas_tenant_active', 'nas', ['tenant_id', 'is_active'])
    op.create_index('ix_nas_ip_address', 'nas', ['ip_address'], unique=True)
    op.create_index('ix_nas_deleted_at', 'nas', ['deleted_at'])
    
    # =====================================================================
    # TENANT SUBSCRIPTIONS TABLE (Billing history)
    # =====================================================================
    op.create_table(
        'tenant_subscriptions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('plan_tier', sa.String(50), nullable=False),
        sa.Column('status', sa.String(50), nullable=False),
        sa.Column('provider', sa.String(50), nullable=False, comment='stripe, paddle, manual'),
        sa.Column('provider_subscription_id', sa.String(255), nullable=True),
        sa.Column('provider_customer_id', sa.String(255), nullable=True),
        sa.Column('price_id', sa.String(255), nullable=True),
        sa.Column('quantity', sa.Integer(), nullable=False, server_default=sa.text('1')),
        sa.Column('currency', sa.String(3), nullable=False, server_default=sa.text("'USD'")),
        sa.Column('amount', sa.Numeric(10, 2), nullable=False),
        sa.Column('interval', sa.String(20), nullable=False, server_default=sa.text("'month'")),
        sa.Column('current_period_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('current_period_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('cancel_at_period_end', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('canceled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('trial_start', sa.DateTime(timezone=True), nullable=True),
        sa.Column('trial_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_tenant_subscriptions_tenant_id', 'tenant_subscriptions', ['tenant_id'])
    op.create_index('ix_tenant_subscriptions_provider_sub_id', 'tenant_subscriptions', ['provider_subscription_id'])
    op.create_index('ix_tenant_subscriptions_status', 'tenant_subscriptions', ['status'])
    
    # =====================================================================
    # INVOICES TABLE
    # =====================================================================
    op.create_table(
        'invoices',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('subscription_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenant_subscriptions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('provider', sa.String(50), nullable=False),
        sa.Column('provider_invoice_id', sa.String(255), nullable=True),
        sa.Column('invoice_number', sa.String(100), nullable=False),
        sa.Column('status', sa.String(50), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False, server_default=sa.text("'USD'")),
        sa.Column('amount_due', sa.Numeric(10, 2), nullable=False),
        sa.Column('amount_paid', sa.Numeric(10, 2), nullable=False, server_default=sa.text('0.00')),
        sa.Column('amount_remaining', sa.Numeric(10, 2), nullable=False),
        sa.Column('period_start', sa.DateTime(timezone=True), nullable=True),
        sa.Column('period_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('due_date', sa.DateTime(timezone=True), nullable=True),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('hosted_invoice_url', sa.String(500), nullable=True),
        sa.Column('invoice_pdf_url', sa.String(500), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_invoices_tenant_id', 'invoices', ['tenant_id'])
    op.create_index('ix_invoices_provider_invoice_id', 'invoices', ['provider_invoice_id'])
    op.create_index('ix_invoices_status', 'invoices', ['status'])
    
    # =====================================================================
    # PAYMENT METHODS TABLE
    # =====================================================================
    op.create_table(
        'payment_methods',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('provider', sa.String(50), nullable=False),
        sa.Column('provider_payment_method_id', sa.String(255), nullable=False),
        sa.Column('type', sa.String(50), nullable=False),
        sa.Column('brand', sa.String(50), nullable=True),
        sa.Column('last4', sa.String(4), nullable=True),
        sa.Column('exp_month', sa.Integer(), nullable=True),
        sa.Column('exp_year', sa.Integer(), nullable=True),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_payment_methods_tenant_id', 'payment_methods', ['tenant_id'])
    op.create_index('ix_payment_methods_provider_pm_id', 'payment_methods', ['provider_payment_method_id'])
    
    # =====================================================================
    # WEBHOOK EVENTS TABLE (Audit log for payment webhooks)
    # =====================================================================
    op.create_table(
        'webhook_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('provider', sa.String(50), nullable=False),
        sa.Column('event_type', sa.String(100), nullable=False),
        sa.Column('event_id', sa.String(255), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('processed', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_webhook_events_provider_event_id', 'webhook_events', ['provider', 'event_id'], unique=True)
    op.create_index('ix_webhook_events_processed', 'webhook_events', ['processed'])
    op.create_index('ix_webhook_events_created_at', 'webhook_events', ['created_at'])
    
    # =====================================================================
    # AUDIT LOGS TABLE
    # =====================================================================
    op.create_table(
        'audit_logs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='SET NULL'), nullable=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('action', sa.String(100), nullable=False),
        sa.Column('resource_type', sa.String(100), nullable=True),
        sa.Column('resource_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('old_values', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('new_values', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('ip_address', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_audit_logs_tenant_id', 'audit_logs', ['tenant_id'])
    op.create_index('ix_audit_logs_user_id', 'audit_logs', ['user_id'])
    op.create_index('ix_audit_logs_action', 'audit_logs', ['action'])
    op.create_index('ix_audit_logs_resource', 'audit_logs', ['resource_type', 'resource_id'])
    op.create_index('ix_audit_logs_created_at', 'audit_logs', ['created_at'])
    
    # =====================================================================
    # NOTIFICATIONS TABLE
    # =====================================================================
    op.create_table(
        'notifications',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('type', sa.String(50), nullable=False),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('is_read', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('channels', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[\"in_app\"]'::jsonb")),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_notifications_tenant_user', 'notifications', ['tenant_id', 'user_id'])
    op.create_index('ix_notifications_unread', 'notifications', ['tenant_id', 'user_id', 'is_read'])
    op.create_index('ix_notifications_created_at', 'notifications', ['created_at'])
    
    # =====================================================================
    # SYSTEM SETTINGS TABLE
    # =====================================================================
    op.create_table(
        'system_settings',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('key', sa.String(100), nullable=False, unique=True),
        sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('is_public', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    
    # =====================================================================
    # API KEYS TABLE (for external integrations)
    # =====================================================================
    op.create_table(
        'api_keys',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('key_hash', sa.String(255), nullable=False, comment='Hashed API key'),
        sa.Column('key_prefix', sa.String(20), nullable=False, comment='First 8 chars for identification'),
        sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_api_keys_tenant_id', 'api_keys', ['tenant_id'])
    op.create_index('ix_api_keys_key_hash', 'api_keys', ['key_hash'], unique=True)
    op.create_index('ix_api_keys_key_prefix', 'api_keys', ['key_prefix'])
    
    # =====================================================================
    # FREERADIUS TABLES (Standard schema with tenant_id additions)
    # =====================================================================
    
    # RADCHECK - User authentication checks
    op.create_table(
        'radcheck',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('attribute', sa.String(64), nullable=False, server_default=sa.text("'Cleartext-Password'")),
        sa.Column('op', sa.String(2), nullable=False, server_default=sa.text("':='")),
        sa.Column('value', sa.String(253), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radcheck_tenant_username', 'radcheck', ['tenant_id', 'username'])
    op.create_index('ix_radcheck_username', 'radcheck', ['username'])
    
    # RADREPLY - User reply attributes
    op.create_table(
        'radreply',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('attribute', sa.String(64), nullable=False),
        sa.Column('op', sa.String(2), nullable=False, server_default=sa.text("':='")),
        sa.Column('value', sa.String(253), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radreply_tenant_username', 'radreply', ['tenant_id', 'username'])
    op.create_index('ix_radreply_username', 'radreply', ['username'])
    
    # RADUSERGROUP - User group membership
    op.create_table(
        'radusergroup',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('groupname', sa.String(64), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False, server_default=sa.text('1')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radusergroup_tenant_username', 'radusergroup', ['tenant_id', 'username'])
    op.create_index('ix_radusergroup_groupname', 'radusergroup', ['groupname'])
    
    # RADGROUPCHECK - Group authentication checks
    op.create_table(
        'radgroupcheck',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('groupname', sa.String(64), nullable=False),
        sa.Column('attribute', sa.String(64), nullable=False),
        sa.Column('op', sa.String(2), nullable=False, server_default=sa.text("':='")),
        sa.Column('value', sa.String(253), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radgroupcheck_tenant_group', 'radgroupcheck', ['tenant_id', 'groupname'])
    
    # RADGROUPREPLY - Group reply attributes
    op.create_table(
        'radgroupreply',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('groupname', sa.String(64), nullable=False),
        sa.Column('attribute', sa.String(64), nullable=False),
        sa.Column('op', sa.String(2), nullable=False, server_default=sa.text("':='")),
        sa.Column('value', sa.String(253), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radgroupreply_tenant_group', 'radgroupreply', ['tenant_id', 'groupname'])
    
    # RADACCT - Accounting (Partitioned by month for performance)
    op.create_table(
        'radacct',
        sa.Column('radacctid', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('acctsessionid', sa.String(64), nullable=False),
        sa.Column('acctuniqueid', sa.String(32), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('groupname', sa.String(64), nullable=True),
        sa.Column('realm', sa.String(64), nullable=True),
        sa.Column('nasipaddress', sa.String(15), nullable=True),
        sa.Column('nasportid', sa.String(64), nullable=True),
        sa.Column('nasporttype', sa.String(32), nullable=True),
        sa.Column('acctstarttime', sa.DateTime(timezone=True), nullable=False),
        sa.Column('acctupdatetime', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acctstoptime', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acctinterval', sa.BigInteger(), nullable=True),
        sa.Column('acctsessiontime', sa.BigInteger(), nullable=True),
        sa.Column('acctauthentic', sa.String(32), nullable=True),
        sa.Column('connectinfo_start', sa.String(50), nullable=True),
        sa.Column('connectinfo_stop', sa.String(50), nullable=True),
        sa.Column('acctinputoctets', sa.BigInteger(), nullable=True),
        sa.Column('acctoutputoctets', sa.BigInteger(), nullable=True),
        sa.Column('acctterminatecause', sa.String(32), nullable=True),
        sa.Column('servicetype', sa.String(32), nullable=True),
        sa.Column('framedprotocol', sa.String(32), nullable=True),
        sa.Column('framedipaddress', sa.String(15), nullable=True),
        sa.Column('framedipv6address', sa.String(45), nullable=True),
        sa.Column('framedipv6prefix', sa.String(45), nullable=True),
        sa.Column('framedinterfaceid', sa.String(16), nullable=True),
        sa.Column('callingstationid', sa.String(50), nullable=True),
        sa.Column('calledstationid', sa.String(50), nullable=True),
        sa.Column('acctdelaytime', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_radacct_tenant_id', 'radacct', ['tenant_id'])
    op.create_index('ix_radacct_tenant_username', 'radacct', ['tenant_id', 'username'])
    op.create_index('ix_radacct_acctuniqueid', 'radacct', ['acctuniqueid'], unique=True)
    op.create_index('ix_radacct_acctsessionid', 'radacct', ['acctsessionid'])
    op.create_index('ix_radacct_acctstarttime', 'radacct', ['acctstarttime'])
    op.create_index('ix_radacct_acctstoptime', 'radacct', ['acctstoptime'])
    op.create_index('ix_radacct_nasipaddress', 'radacct', ['nasipaddress'])
    op.create_index('ix_radacct_callingstationid', 'radacct', ['callingstationid'])
    
    # RADPOSTAUTH - Post-authentication logging
    op.create_table(
        'radpostauth',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('pass', sa.String(253), nullable=True),
        sa.Column('reply', sa.String(32), nullable=True),
        sa.Column('authdate', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('nasipaddress', sa.String(15), nullable=True),
        sa.Column('callingstationid', sa.String(50), nullable=True),
    )
    op.create_index('ix_radpostauth_tenant_username', 'radpostauth', ['tenant_id', 'username'])
    op.create_index('ix_radpostauth_authdate', 'radpostauth', ['authdate'])
    
    # NAS table for FreeRADIUS (separate from our managed NAS table)
    op.create_table(
        'nas_freeradius',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('nasname', sa.String(128), nullable=False),
        sa.Column('shortname', sa.String(32), nullable=True),
        sa.Column('type', sa.String(30), nullable=False, server_default=sa.text("'other'")),
        sa.Column('ports', sa.Integer(), nullable=True),
        sa.Column('secret', sa.String(60), nullable=False),
        sa.Column('server', sa.String(64), nullable=True),
        sa.Column('community', sa.String(50), nullable=True),
        sa.Column('description', sa.String(200), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_nas_freeradius_tenant_nasname', 'nas_freeradius', ['tenant_id', 'nasname'])
    
    # =====================================================================
    # MATERIALIZED VIEW FOR TENANT SUBSCRIPTION STATUS (Fast RADIUS lookup)
    # =====================================================================
    op.execute("""
        CREATE MATERIALIZED VIEW tenant_subscription_mv AS
        SELECT 
            t.id as tenant_id,
            t.slug as tenant_slug,
            t.subscription_status,
            t.subscription_current_period_end,
            t.is_active as tenant_active,
            COALESCE(
                (SELECT 1 FROM nas n WHERE n.tenant_id = t.id AND n.is_active = true LIMIT 1),
                0
            ) as has_active_nas
        FROM tenants t
        WHERE t.deleted_at IS NULL
        WITH NO DATA;
    """)
    
    op.execute("""
        CREATE UNIQUE INDEX idx_tenant_subscription_mv_tenant_id ON tenant_subscription_mv (tenant_id);
    """)
    
    # Function to refresh the materialized view
    op.execute("""
        CREATE OR REPLACE FUNCTION refresh_tenant_subscription_mv()
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            REFRESH MATERIALIZED VIEW CONCURRENTLY tenant_subscription_mv;
        END;
        $$;
    """)
    
    # =====================================================================
    # TRIGGER FUNCTION FOR UPDATED_AT TIMESTAMP
    # =====================================================================
    op.execute("""
        CREATE OR REPLACE FUNCTION update_updated_at_column()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$;
    """)
    
    # Apply updated_at trigger to all tables with updated_at column
    for table in ['tenants', 'users', 'hotspot_packages', 'vouchers', 'nas', 
                  'tenant_subscriptions', 'invoices', 'payment_methods',
                  'audit_logs', 'notifications', 'system_settings', 'api_keys']:
        op.execute(f"""
            CREATE TRIGGER update_{table}_updated_at
            BEFORE UPDATE ON {table}
            FOR EACH ROW
            EXECUTE FUNCTION update_updated_at_column();
        """)
    
    # =====================================================================
    # ROW LEVEL SECURITY POLICIES
    # =====================================================================
    
    # Enable RLS on tenant-scoped tables
    for table in ['users', 'hotspot_packages', 'vouchers', 'nas', 
                  'tenant_subscriptions', 'invoices', 'payment_methods',
                  'audit_logs', 'notifications', 'api_keys',
                  'radcheck', 'radreply', 'radusergroup', 'radgroupcheck', 
                  'radgroupreply', 'radacct', 'radpostauth', 'nas_freeradius']:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
    
    # Policy: Users can only see data from their tenant
    op.execute("""
        CREATE POLICY tenant_isolation ON users
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON hotspot_packages
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON vouchers
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON nas
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON tenant_subscriptions
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON invoices
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON payment_methods
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON audit_logs
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON notifications
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON api_keys
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    # RADIUS tables
    op.execute("""
        CREATE POLICY tenant_isolation ON radcheck
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radreply
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radusergroup
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radgroupcheck
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radgroupreply
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radacct
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON radpostauth
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    op.execute("""
        CREATE POLICY tenant_isolation ON nas_freeradius
        USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
    """)
    
    # Superadmin bypass policy (when app.current_tenant_id is not set or is 'superadmin')
    op.execute("""
        CREATE POLICY superadmin_bypass ON tenants
        USING (current_setting('app.current_tenant_id', true) = 'superadmin' OR current_setting('app.current_tenant_id', true) = '');
    """)


def downgrade() -> None:
    # Drop triggers
    for table in ['tenants', 'users', 'hotspot_packages', 'vouchers', 'nas', 
                  'tenant_subscriptions', 'invoices', 'payment_methods',
                  'audit_logs', 'notifications', 'system_settings', 'api_keys']:
        op.execute(f"DROP TRIGGER IF EXISTS update_{table}_updated_at ON {table};")
    
    # Drop RLS policies
    for table in ['users', 'hotspot_packages', 'vouchers', 'nas', 
                  'tenant_subscriptions', 'invoices', 'payment_methods',
                  'audit_logs', 'notifications', 'api_keys',
                  'radcheck', 'radreply', 'radusergroup', 'radgroupcheck', 
                  'radgroupreply', 'radacct', 'radpostauth', 'nas_freeradius', 'tenants']:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(f"DROP POLICY IF EXISTS superadmin_bypass ON {table};")
    
    # Drop function
    op.execute("DROP FUNCTION IF EXISTS update_updated_at_column();")
    op.execute("DROP FUNCTION IF EXISTS refresh_tenant_subscription_mv();")
    
    # Drop materialized view
    op.execute("DROP MATERIALIZED VIEW IF EXISTS tenant_subscription_mv;")
    
    # Drop tables in reverse order
    op.drop_table('nas_freeradius')
    op.drop_table('radpostauth')
    op.drop_table('radacct')
    op.drop_table('radgroupreply')
    op.drop_table('radgroupcheck')
    op.drop_table('radusergroup')
    op.drop_table('radreply')
    op.drop_table('radcheck')
    op.drop_table('api_keys')
    op.drop_table('system_settings')
    op.drop_table('notifications')
    op.drop_table('audit_logs')
    op.drop_table('webhook_events')
    op.drop_table('payment_methods')
    op.drop_table('invoices')
    op.drop_table('tenant_subscriptions')
    op.drop_table('nas')
    op.drop_table('vouchers')
    op.drop_table('hotspot_packages')
    op.drop_table('users')
    op.drop_table('tenants')