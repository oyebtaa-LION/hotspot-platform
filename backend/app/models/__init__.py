"""
Hotspot Platform - Database Models
SQLAlchemy 2.0+ async models with multi-tenant support
"""
from datetime import datetime, timezone
from typing import Optional, List, TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    String, Text, Integer, BigInteger, Boolean, DateTime, ForeignKey,
    Index, UniqueConstraint, Enum as SQLEnum, JSON, ARRAY, func, text, desc
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID, INET, MACADDR, CITEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship, DeclarativeBase
from sqlalchemy.ext.asyncio import AsyncAttrs

import enum


class Base(AsyncAttrs, DeclarativeBase):
    """Base class for all models"""
    pass


# =============================================================================
# ENUMS
# =============================================================================
class TenantStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"
    TRIAL = "trial"


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    PAST_DUE = "past_due"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"
    TRIALING = "trialing"
    INCOMPLETE = "incomplete"


class BillingInterval(str, enum.Enum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class PlanTier(str, enum.Enum):
    STARTER = "starter"
    PROFESSIONAL = "professional"
    ENTERPRISE = "enterprise"
    CUSTOM = "custom"


class PackageType(str, enum.Enum):
    VOUCHER = "voucher"
    USERNAME_PASSWORD = "username_password"
    SOCIAL_LOGIN = "social_login"
    MAC_AUTH = "mac_auth"


class VoucherStatus(str, enum.Enum):
    UNUSED = "unused"
    USED = "used"
    EXPIRED = "expired"
    REVOKED = "revoked"
    PRINTING = "printing"


class NASType(str, enum.Enum):
    MIKROTIK = "mikrotik"
    UBIQUITI = "ubiquiti"
    CISCO = "cisco"
    ARUBA = "aruba"
    GENERIC = "generic"


class PaymentProvider(str, enum.Enum):
    STRIPE = "stripe"
    PADDLE = "paddle"
    PAYSTACK = "paystack"
    MANUAL = "manual"
    BANK_TRANSFER = "bank_transfer"


class WebhookEventType(str, enum.Enum):
    SUBSCRIPTION_CREATED = "subscription.created"
    SUBSCRIPTION_UPDATED = "subscription.updated"
    SUBSCRIPTION_CANCELLED = "subscription.cancelled"
    SUBSCRIPTION_PAST_DUE = "subscription.past_due"
    SUBSCRIPTION_RECOVERED = "subscription.recovered"
    INVOICE_PAID = "invoice.paid"
    INVOICE_PAYMENT_FAILED = "invoice.payment_failed"
    CUSTOMER_UPDATED = "customer.updated"


class ActorType(str, enum.Enum):
    SUPERADMIN = "superadmin"
    TENANT_ADMIN = "tenant_admin"
    SYSTEM = "system"
    WEBHOOK = "webhook"


class AdminRole(str, enum.Enum):
    SUPERADMIN = "superadmin"
    PLATFORM_ADMIN = "platform_admin"
    TENANT_ADMIN = "tenant_admin"
    TENANT_USER = "tenant_user"


# =============================================================================
# MIXINS
# =============================================================================
class TimestampMixin:
    """Created/updated timestamps"""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class SoftDeleteMixin:
    """Soft delete support"""
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )


class TenantMixin:
    """Tenant scoping"""
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


# =============================================================================
# CORE MODELS
# =============================================================================
class Tenant(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "tenants"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    
    # Identity
    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    
    # Address
    address_line1: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    state_province: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    postal_code: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="NG", nullable=False)
    
    # Settings
    timezone: Mapped[str] = mapped_column(String(50), default="Africa/Lagos", nullable=False)
    locale: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    status: Mapped[TenantStatus] = mapped_column(
        SQLEnum(TenantStatus, name="tenant_status"),
        default=TenantStatus.TRIAL,
        nullable=False,
        index=True,
    )
    trial_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    
    # JSON settings
    settings: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "branding": {"logo_url": None, "primary_color": "#2563eb"},
            "notifications": {"email_on_voucher_low": True, "email_on_expiry": True},
            "radius": {"default_session_timeout": 3600, "default_idle_timeout": 600},
        },
        nullable=False,
    )
    
    # Relationships
    subscriptions: Mapped[List["TenantSubscription"]] = relationship(
        "TenantSubscription", back_populates="tenant", cascade="all, delete-orphan"
    )
    locations: Mapped[List["Location"]] = relationship(
        "Location", back_populates="tenant", cascade="all, delete-orphan"
    )
    nas_devices: Mapped[List["NASDevice"]] = relationship(
        "NASDevice", back_populates="tenant", cascade="all, delete-orphan"
    )
    packages: Mapped[List["HotspotPackage"]] = relationship(
        "HotspotPackage", back_populates="tenant", cascade="all, delete-orphan"
    )
    vouchers: Mapped[List["Voucher"]] = relationship(
        "Voucher", back_populates="tenant", cascade="all, delete-orphan"
    )
    voucher_batches: Mapped[list["VoucherBatch"]] = relationship(
        "VoucherBatch", back_populates="tenant", cascade="all, delete-orphan"
    )
    user_accounts: Mapped[List["UserAccount"]] = relationship(
        "UserAccount", back_populates="tenant", cascade="all, delete-orphan"
    )
    admin_users: Mapped[list["AdminUser"]] = relationship(
        "AdminUser", back_populates="tenant", cascade="all, delete-orphan"
    )
    
    __table_args__ = (
        Index("idx_tenants_status_active", "status", postgresql_where=text("deleted_at IS NULL")),
    )


class SaasPlan(Base, TimestampMixin):
    __tablename__ = "saas_plans"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    tier: Mapped[PlanTier] = mapped_column(
        SQLEnum(PlanTier, name="plan_tier"),
        default=PlanTier.STARTER,
        nullable=False,
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    # Pricing (in cents/kobo)
    price_monthly_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    price_yearly_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    
    # Quotas
    max_routers: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    max_locations: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    max_packages: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    max_vouchers_per_month: Mapped[int] = mapped_column(Integer, default=10000, nullable=False)
    max_concurrent_users: Mapped[int] = mapped_column(Integer, default=500, nullable=False)
    
    # Features
    features: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "api_access": False,
            "custom_branding": False,
            "advanced_analytics": False,
            "webhook_notifications": False,
            "white_label_portal": False,
            "multi_admin": False,
        },
        nullable=False,
    )
    
    # Payment provider IDs
    stripe_price_id_monthly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    stripe_price_id_yearly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    paddle_price_id_monthly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    paddle_price_id_yearly: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    # Relationships
    subscriptions: Mapped[List["TenantSubscription"]] = relationship(
        "TenantSubscription", back_populates="plan"
    )
    
    __table_args__ = (
        Index("idx_saas_plans_tier_active", "tier", "is_active"),
    )


class TenantSubscription(Base, TimestampMixin):
    __tablename__ = "tenant_subscriptions"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    plan_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("saas_plans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    
    # Billing cycle
    status: Mapped[SubscriptionStatus] = mapped_column(
        SQLEnum(SubscriptionStatus, name="subscription_status"),
        default=SubscriptionStatus.INCOMPLETE,
        nullable=False,
        index=True,
    )
    billing_interval: Mapped[BillingInterval] = mapped_column(
        SQLEnum(BillingInterval, name="billing_interval"),
        default=BillingInterval.MONTHLY,
        nullable=False,
    )
    current_period_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    current_period_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    trial_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    
    # Payment provider linkage
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        SQLEnum(PaymentProvider, name="payment_provider"),
        default=PaymentProvider.STRIPE,
        nullable=False,
    )
    provider_customer_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    provider_subscription_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    provider_price_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    # Usage tracking
    usage_routers: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    usage_locations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    usage_vouchers_this_period: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    usage_reset_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="subscriptions")
    plan: Mapped["SaasPlan"] = relationship("SaasPlan", back_populates="subscriptions")
    
    __table_args__ = (
        # Critical partial index for RADIUS authorization hot path
        Index(
            "idx_tenant_subscriptions_tenant_active",
            "tenant_id",
            postgresql_where=text(
                "status IN ('active', 'trialing') AND current_period_end > NOW()"
            ),
        ),
        Index(
            "idx_tenant_subscriptions_expiry_check",
            "tenant_id", "current_period_end",
            postgresql_where=text("status IN ('active', 'trialing', 'past_due')"),
        ),
        Index(
            "idx_tenant_subscriptions_provider_sub",
            "provider_subscription_id",
            postgresql_where=text("provider_subscription_id IS NOT NULL"),
        ),
    )


class Location(Base, TimestampMixin, SoftDeleteMixin, TenantMixin):
    __tablename__ = "locations"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    address_line1: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    state_province: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="NG", nullable=False)
    latitude: Mapped[Optional[float]] = mapped_column(nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(nullable=True)
    timezone: Mapped[str] = mapped_column(String(50), default="Africa/Lagos", nullable=False)
    
    portal_settings: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "theme": "default",
            "logo_url": None,
            "background_url": None,
            "terms_url": None,
            "privacy_url": None,
            "custom_css": "",
            "supported_languages": ["en"],
            "default_language": "en",
            "show_social_login": False,
            "social_providers": [],
        },
        nullable=False,
    )
    
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="locations")
    nas_devices: Mapped[List["NASDevice"]] = relationship(
        "NASDevice", back_populates="location", cascade="all, delete-orphan"
    )
    packages: Mapped[List["HotspotPackage"]] = relationship(
        "HotspotPackage", back_populates="location"
    )
    
    __table_args__ = (
        Index("idx_locations_tenant_active", "tenant_id", "is_active", postgresql_where=text("deleted_at IS NULL")),
    )


class NASDevice(Base, TimestampMixin, SoftDeleteMixin, TenantMixin):
    __tablename__ = "nas_devices"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    location_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("locations.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    nas_type: Mapped[NASType] = mapped_column(
        SQLEnum(NASType, name="nas_type"),
        default=NASType.MIKROTIK,
        nullable=False,
    )
    ip_address: Mapped[str] = mapped_column(INET, nullable=False)
    secret: Mapped[str] = mapped_column(String(255), nullable=False)  # Encrypted at rest
    coa_port: Mapped[int] = mapped_column(Integer, default=3799, nullable=False)
    coa_secret: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    # MikroTik API
    mikrotik_api_host: Mapped[Optional[str]] = mapped_column(INET, nullable=True)
    mikrotik_api_port: Mapped[int] = mapped_column(Integer, default=8728, nullable=False)
    mikrotik_api_user: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    mikrotik_api_pass: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)  # Encrypted
    mikrotik_use_ssl: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tags: Mapped[List[str]] = mapped_column(ARRAY(String), default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="nas_devices")
    location: Mapped[Optional["Location"]] = relationship("Location", back_populates="nas_devices")
    
    __table_args__ = (
        UniqueConstraint("tenant_id", "ip_address", name="uq_nas_tenant_ip"),
        Index("idx_nas_devices_tenant_active", "tenant_id", "is_active", postgresql_where=text("deleted_at IS NULL")),
        Index("idx_nas_devices_ip", "ip_address", postgresql_where=text("deleted_at IS NULL")),
    )


class HotspotPackage(Base, TimestampMixin, SoftDeleteMixin, TenantMixin):
    __tablename__ = "hotspot_packages"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    location_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("locations.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    package_type: Mapped[PackageType] = mapped_column(
        SQLEnum(PackageType, name="package_type"),
        default=PackageType.VOUCHER,
        nullable=False,
    )
    
    # Pricing
    price_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    
    # RADIUS Attributes
    rate_limit_download: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # e.g., "5M"
    rate_limit_upload: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    session_timeout: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # seconds
    idle_timeout: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # seconds
    simultaneous_use: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    
    # Volume caps
    volume_limit_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    volume_limit_daily_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    
    # Validity
    validity_days: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    validity_hours: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    # RADIUS Reply Attributes (JSON for flexibility)
    radius_reply: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    
    # Computed MikroTik-Rate-Limit
    mikrotik_rate_limit: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    
    # Access control
    allowed_nas_ids: Mapped[List[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list, nullable=False)
    blocked_nas_ids: Mapped[List[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list, nullable=False)
    
    # Scheduling
    time_restrictions: Mapped[List[dict]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )  # [{"days": [1,2,3], "start": "08:00", "end": "22:00"}]
    
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="packages")
    location: Mapped[Optional["Location"]] = relationship("Location", back_populates="packages")
    vouchers: Mapped[List["Voucher"]] = relationship("Voucher", back_populates="package")
    user_accounts: Mapped[List["UserAccount"]] = relationship("UserAccount", back_populates="package")
    
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_package_tenant_name"),
        Index("idx_hotspot_packages_tenant_active", "tenant_id", "is_active", postgresql_where=text("deleted_at IS NULL")),
        Index("idx_hotspot_packages_location", "location_id", postgresql_where=text("location_id IS NOT NULL")),
    )


class Voucher(Base, TimestampMixin, TenantMixin):
    __tablename__ = "vouchers"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    package_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("hotspot_packages.id", ondelete="RESTRICT"),
        nullable=False,
    )
    batch_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("voucher_batches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    
    # The actual code (hashed for security)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    
    status: Mapped[VoucherStatus] = mapped_column(
        SQLEnum(VoucherStatus, name="voucher_status"),
        default=VoucherStatus.UNUSED,
        nullable=False,
    )
    used_by_mac: Mapped[Optional[str]] = mapped_column(MACADDR, nullable=True)
    used_by_nas_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("nas_devices.id", ondelete="SET NULL"),
        nullable=True,
    )
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    
    # Session tracking (populated by RADIUS accounting)
    session_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    session_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    total_bytes_up: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_bytes_down: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_session_time: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # seconds
    
    # Printing
    printed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    printed_by: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="vouchers")
    package: Mapped["HotspotPackage"] = relationship("HotspotPackage", back_populates="vouchers")
    batch: Mapped[Optional["VoucherBatch"]] = relationship("VoucherBatch", back_populates="vouchers")
    
    __table_args__ = (
        # Critical partial index for voucher validation hot path
        Index("idx_vouchers_tenant_code_hash", "tenant_id", "code_hash", postgresql_where=text("status = 'unused'")),
        Index("idx_vouchers_package_status", "package_id", "status"),
        Index("idx_vouchers_expires", "expires_at", postgresql_where=text("status IN ('unused', 'used') AND expires_at IS NOT NULL")),
    )


class VoucherBatch(Base, TimestampMixin, TenantMixin):
    __tablename__ = "voucher_batches"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    package_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("hotspot_packages.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    code_length: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    code_charset: Mapped[str] = mapped_column(
        String(64),
        default="ABCDEFGHJKLMNPQRSTUVWXYZ23456789",
        nullable=False,
    )
    prefix: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    suffix: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    
    status: Mapped[str] = mapped_column(String(50), default="pending", nullable=False)
    generated_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    exported_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    exported_by: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    export_format: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="voucher_batches")
    package: Mapped["HotspotPackage"] = relationship("HotspotPackage")
    vouchers: Mapped[List["Voucher"]] = relationship("Voucher", back_populates="batch")
    
    __table_args__ = (
        Index("idx_voucher_batches_tenant", "tenant_id", desc("created_at")),
    )


class UserAccount(Base, TimestampMixin, SoftDeleteMixin, TenantMixin):
    __tablename__ = "user_accounts"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    package_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("hotspot_packages.id", ondelete="RESTRICT"),
        nullable=False,
    )
    username: Mapped[str] = mapped_column(CITEXT, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(CITEXT, nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_nas_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("nas_devices.id", ondelete="SET NULL"),
        nullable=True,
    )
    
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    
    radius_reply_override: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)
    
    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="user_accounts")
    package: Mapped["HotspotPackage"] = relationship("HotspotPackage", back_populates="user_accounts")
    
    __table_args__ = (
        UniqueConstraint("tenant_id", "username", name="uq_user_account_tenant_username"),
        Index("idx_user_accounts_tenant_active", "tenant_id", "is_active", postgresql_where=text("deleted_at IS NULL")),
        Index("idx_user_accounts_package", "package_id"),
    )


# =============================================================================
# RADIUS TABLES (FreeRADIUS Compatibility)
# =============================================================================
class RadCheck(Base, TenantMixin):
    __tablename__ = "radcheck"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(253), nullable=False)
    attribute: Mapped[str] = mapped_column(String(64), default="Cleartext-Password", nullable=False)
    op: Mapped[str] = mapped_column(String(2), default=":=", nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)  # voucher, user_account, mac_auth
    entity_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    
    __table_args__ = (
        Index("idx_radcheck_tenant_username", "tenant_id", "username"),
        Index("idx_radcheck_entity", "entity_type", "entity_id"),
    )


class RadReply(Base, TenantMixin):
    __tablename__ = "radreply"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(253), nullable=False)
    attribute: Mapped[str] = mapped_column(String(64), nullable=False)
    op: Mapped[str] = mapped_column(String(2), default=":=", nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    
    __table_args__ = (
        Index("idx_radreply_tenant_username", "tenant_id", "username"),
        Index("idx_radreply_entity", "entity_type", "entity_id"),
    )


class RadGroupCheck(Base, TenantMixin):
    __tablename__ = "radgroupcheck"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    groupname: Mapped[str] = mapped_column(String(64), nullable=False)
    attribute: Mapped[str] = mapped_column(String(64), nullable=False)
    op: Mapped[str] = mapped_column(String(2), default=":=", nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    __table_args__ = (
        Index("idx_radgroupcheck_tenant_group", "tenant_id", "groupname"),
    )


class RadGroupReply(Base, TenantMixin):
    __tablename__ = "radgroupreply"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    groupname: Mapped[str] = mapped_column(String(64), nullable=False)
    attribute: Mapped[str] = mapped_column(String(64), nullable=False)
    op: Mapped[str] = mapped_column(String(2), default=":=", nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    __table_args__ = (
        Index("idx_radgroupreply_tenant_group", "tenant_id", "groupname"),
    )


class RadUserGroup(Base, TenantMixin):
    __tablename__ = "radusergroup"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(253), nullable=False)
    groupname: Mapped[str] = mapped_column(String(64), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    __table_args__ = (
        Index("idx_radusergroup_tenant_user", "tenant_id", "username"),
        UniqueConstraint("tenant_id", "username", "groupname", name="uq_radusergroup_tenant_user_group"),
    )


class NAS(Base, TenantMixin):
    __tablename__ = "nas"
    
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nasname: Mapped[str] = mapped_column(String(255), nullable=False)
    shortname: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    type: Mapped[str] = mapped_column(String(30), default="other", nullable=False)
    ports: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    secret: Mapped[str] = mapped_column(String(60), nullable=False)
    server: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    community: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    
    __table_args__ = (
        UniqueConstraint("tenant_id", "nasname", name="uq_nas_tenant_nasname"),
    )


# Accounting table is partitioned - base model for reference
class RadAcct(Base):
    __tablename__ = "radacct"
    __table_args__ = {"postgresql_partition_by": "RANGE (acctstarttime)"}
    
    radacctid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    acctsessionid: Mapped[str] = mapped_column(String(64), nullable=False)
    acctuniqueid: Mapped[str] = mapped_column(String(64), nullable=False)
    username: Mapped[str] = mapped_column(String(253), nullable=False)
    realm: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    nasipaddress: Mapped[str] = mapped_column(INET, nullable=False)
    nasportid: Mapped[Optional[str]] = mapped_column(String(253), nullable=True)
    nasporttype: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    acctstarttime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acctupdatetime: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acctstoptime: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acctinterval: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    acctsessiontime: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    acctauthentic: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    connectinfo_start: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    connectinfo_stop: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    acctinputoctets: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    acctoutputoctets: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    calledstationid: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    callingstationid: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    acctterminatecause: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    servicetype: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    framedprotocol: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    framedipaddress: Mapped[Optional[str]] = mapped_column(INET, nullable=True)
    framedipv6address: Mapped[Optional[str]] = mapped_column(INET, nullable=True)
    framedipv6prefix: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    delegatedipv6prefix: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    # Multi-tenant
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    package_id: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("hotspot_packages.id", ondelete="SET NULL"), nullable=True)
    location_id: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)


class RadPostAuth(Base, TenantMixin):
    __tablename__ = "radpostauth"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(253), nullable=False)
    pass_: Mapped[Optional[str]] = mapped_column("pass", String(255), nullable=True)
    reply: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    authdate: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    nasipaddress: Mapped[Optional[str]] = mapped_column(INET, nullable=True)
    callingstationid: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    
    __table_args__ = (
        Index("idx_radpostauth_tenant_time", "tenant_id", desc("authdate")),
        Index("idx_radpostauth_username", "username", desc("authdate")),
    )


# =============================================================================
# WEBHOOK & AUDIT
# =============================================================================
class WebhookEvent(Base, TimestampMixin):
    __tablename__ = "webhook_events"
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    payment_provider: Mapped[PaymentProvider] = mapped_column(
        SQLEnum(PaymentProvider, name="webhook_payment_provider"),
        nullable=False,
    )
    event_type: Mapped[WebhookEventType] = mapped_column(
        SQLEnum(WebhookEventType, name="webhook_event_type"),
        nullable=False,
    )
    provider_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    tenant_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
    )
    subscription_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenant_subscriptions.id", ondelete="SET NULL"),
        nullable=True,
    )
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    
    __table_args__ = (
        UniqueConstraint("payment_provider", "provider_event_id", name="uq_webhook_provider_event"),
        Index("idx_webhook_events_tenant", "tenant_id", desc("created_at")),
        Index("idx_webhook_events_unprocessed", "processed", "retry_count", postgresql_where=text("NOT processed AND retry_count < 5")),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = {"postgresql_partition_by": "RANGE (created_at)"}
    
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_type: Mapped[ActorType] = mapped_column(
        SQLEnum(ActorType, name="audit_actor_type"),
        nullable=False,
    )
    actor_id: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    old_values: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    new_values: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(INET, nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    request_id: Mapped[Optional[UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    
    __table_args__ = (
        Index("idx_audit_logs_tenant", "tenant_id", desc("created_at")),
        Index("idx_audit_logs_resource", "resource_type", "resource_id"),
    )


class AdminUser(Base, TimestampMixin):
    """Platform admin users for dashboard access (not captive-portal users)."""
    __tablename__ = "admin_users"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)

    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[AdminRole] = mapped_column(
        SQLEnum(AdminRole, name="admin_role"), default=AdminRole.TENANT_USER, nullable=False, index=True
    )
    tenant_id: Mapped[Optional[UUID]] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_ip: Mapped[Optional[str]] = mapped_column(INET, nullable=True)

    tenant: Mapped[Optional["Tenant"]] = relationship("Tenant", back_populates="admin_users")

    __table_args__ = (
        Index("idx_admin_users_active_role", "is_active", "role"),
    )