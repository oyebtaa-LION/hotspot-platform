"""
Hotspot Platform - API Routes
Superadmin, Tenant, and Webhook endpoints
"""
import logging
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import List, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status, Query, BackgroundTasks, Form
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, EmailStr
from sqlalchemy import select, func, and_, or_, text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("api.routes")
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.auth import (
    get_current_user, get_current_superadmin, get_current_tenant_admin,
    get_tenant_context, verify_webhook_signature, verify_api_key,
    TokenData, TenantContext, require_permission, check_quota,
    create_access_token, create_refresh_token, decode_token,
)
from app.models import (
    Tenant, SaasPlan, TenantSubscription, SubscriptionStatus, BillingInterval, PaymentProvider,
    Location, NASDevice, HotspotPackage, PackageType, Voucher, VoucherStatus,
    UserAccount, VoucherBatch, WebhookEvent, WebhookEventType, ActorType,
    AdminUser, AdminRole, AuditLog, RadAcct, NAS,
)
from app.db.session import get_db
from app.core.security import hash_voucher, verify_password, get_password_hash
from app.api.superadmin_accounts import require_module_permission
from app.services.voucher_service import VoucherService
from app.services.mikrotik_service import MikroTikService
from app.services.billing_service import BillingService
from app.services.paystack_service import PaystackService, PaystackError


# --- Router API password encryption at rest (Fernet; key derived from SECRET_KEY) ---
# Stored values are prefixed "enc:v1:" so old plaintext values can be told apart from encrypted ones.
_NAS_ENC_PREFIX = "enc:v1:"

def _nas_fernet():
    import base64, hashlib
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(
        hashlib.sha256((settings.SECRET_KEY + "|hotspot-nas-api-password|v1").encode()).digest()
    )
    return Fernet(key)

def _nas_encrypt_password(value):
    """Encrypt a router API password for storage. Returns None when nothing is given."""
    if not value:
        return None
    if value.startswith(_NAS_ENC_PREFIX):
        return value
    return _NAS_ENC_PREFIX + _nas_fernet().encrypt(value.encode()).decode()

def _nas_decrypt_password(value):
    """Return the plaintext of a stored router API password (legacy plaintext passes through)."""
    if not value:
        return None
    if value.startswith(_NAS_ENC_PREFIX):
        return _nas_fernet().decrypt(value[len(_NAS_ENC_PREFIX):].encode()).decode()
    return value
from app.services.radius_provisioning import (
    provision_radius_user, deprovision_radius_user, build_reply_attributes,
)
from app.services.audit_service import (
    write_audit_log,
    audit_tenant_created,
    audit_tenant_updated,
    audit_tenant_deleted,
    audit_location_created,
    audit_location_updated,
    audit_location_deleted,
    audit_router_created,
    audit_router_updated,
    audit_router_deleted,
    audit_voucher_batch_created,
    audit_user_login,
    audit_plan_changed,
)


# =============================================================================
# ROUTERS
# =============================================================================
superadmin_router = APIRouter(prefix="/superadmin", tags=["Superadmin"])
tenant_router = APIRouter(prefix="/tenant", tags=["Tenant"])
webhook_router = APIRouter(prefix="/webhooks", tags=["Webhooks"])
portal_router = APIRouter(prefix="/portal", tags=["Captive Portal"])
public_router = APIRouter(prefix="/public", tags=["Public"])


# =============================================================================
# PYDANTIC SCHEMAS
# =============================================================================
# --- Tenant Schemas ---
class TenantCreate(BaseModel):
    email: EmailStr
    company_name: str = Field(..., min_length=1, max_length=255)
    contact_name: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    address_line1: Optional[str] = Field(None, max_length=255)
    address_line2: Optional[str] = Field(None, max_length=255)
    city: Optional[str] = Field(None, max_length=100)
    state_province: Optional[str] = Field(None, max_length=100)
    postal_code: Optional[str] = Field(None, max_length=20)
    country: str = Field(default="NG", min_length=2, max_length=2)
    timezone: str = Field(default="Africa/Lagos")
    locale: str = Field(default="en", min_length=2, max_length=10)
    admin_email: Optional[EmailStr] = None
    admin_password: Optional[str] = Field(None, min_length=8, max_length=255)
    admin_full_name: Optional[str] = Field(None, max_length=255)
    plan_id: Optional[UUID] = None
    trial_days: int = 14
    payment_provider: PaymentProvider = PaymentProvider.MANUAL


class TenantUpdate(BaseModel):
    company_name: Optional[str] = Field(None, min_length=1, max_length=255)
    contact_name: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    address_line1: Optional[str] = Field(None, max_length=255)
    address_line2: Optional[str] = Field(None, max_length=255)
    city: Optional[str] = Field(None, max_length=100)
    state_province: Optional[str] = Field(None, max_length=100)
    postal_code: Optional[str] = Field(None, max_length=20)
    country: Optional[str] = Field(None, min_length=2, max_length=2)
    timezone: Optional[str] = None
    locale: Optional[str] = Field(None, min_length=2, max_length=10)
    settings: Optional[dict] = None


class TenantResponse(BaseModel):
    id: UUID
    email: str
    company_name: str
    contact_name: Optional[str]
    phone: Optional[str]
    address_line1: Optional[str]
    address_line2: Optional[str]
    city: Optional[str]
    state_province: Optional[str]
    postal_code: Optional[str]
    country: str
    timezone: str
    locale: str
    status: str
    trial_ends_at: Optional[datetime]
    settings: dict
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


# --- Subscription Schemas ---
class SubscriptionCreate(BaseModel):
    tenant_id: UUID
    plan_id: UUID
    billing_interval: BillingInterval = BillingInterval.MONTHLY
    payment_provider: PaymentProvider = PaymentProvider.STRIPE
    trial_days: int = 0


class SubscriptionResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    plan_id: UUID
    status: str
    billing_interval: str
    current_period_start: datetime
    current_period_end: datetime
    trial_ends_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    cancel_at_period_end: bool
    payment_provider: str
    provider_customer_id: Optional[str]
    provider_subscription_id: Optional[str]
    usage_routers: int
    usage_locations: int
    usage_vouchers_this_period: int
    plan: Optional[dict] = None
    
    class Config:
        from_attributes = True


# --- Plan Schemas ---
class PlanCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    tier: str = "starter"
    description: Optional[str] = None
    price_monthly_cents: int = Field(default=0, ge=0)
    price_yearly_cents: int = Field(default=0, ge=0)
    currency: str = Field(default="NGN", min_length=3, max_length=3)
    max_routers: int = Field(default=5, ge=0)
    max_locations: int = Field(default=3, ge=0)
    max_packages: int = Field(default=10, ge=0)
    max_vouchers_per_month: int = Field(default=10000, ge=0)
    max_concurrent_users: int = Field(default=500, ge=0)
    features: dict = {}
    stripe_price_id_monthly: Optional[str] = None
    stripe_price_id_yearly: Optional[str] = None
    paddle_price_id_monthly: Optional[str] = None
    paddle_price_id_yearly: Optional[str] = None
    is_active: bool = True
    sort_order: int = 0


class PlanResponse(BaseModel):
    id: UUID
    name: str
    tier: str
    description: Optional[str]
    price_monthly_cents: int
    price_yearly_cents: int
    currency: str
    max_routers: int
    max_locations: int
    max_packages: int
    max_vouchers_per_month: int
    max_concurrent_users: int
    features: dict
    is_active: bool
    sort_order: int
    
    class Config:
        from_attributes = True


# --- Location Schemas ---
class LocationCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    address_line1: Optional[str] = Field(None, max_length=255)
    address_line2: Optional[str] = Field(None, max_length=255)
    city: Optional[str] = Field(None, max_length=100)
    state_province: Optional[str] = Field(None, max_length=100)
    country: str = Field(default="NG", min_length=2, max_length=2)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    timezone: str = Field(default="Africa/Lagos")
    portal_settings: Optional[dict] = None


class LocationUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    address_line1: Optional[str] = Field(None, max_length=255)
    address_line2: Optional[str] = Field(None, max_length=255)
    city: Optional[str] = Field(None, max_length=100)
    state_province: Optional[str] = Field(None, max_length=100)
    country: Optional[str] = Field(None, min_length=2, max_length=2)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    timezone: Optional[str] = None
    portal_settings: Optional[dict] = None
    is_active: Optional[bool] = None


class LocationResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    description: Optional[str]
    address_line1: Optional[str]
    address_line2: Optional[str]
    city: Optional[str]
    state_province: Optional[str]
    country: str
    latitude: Optional[float]
    longitude: Optional[float]
    timezone: str
    portal_settings: dict
    is_active: bool
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


# --- NAS Device Schemas ---
class NASDeviceCreate(BaseModel):
    location_id: Optional[UUID] = None
    name: str = Field(..., min_length=1, max_length=255)
    nas_type: str = Field(default="mikrotik")
    ip_address: str  # Will validate as IP
    secret: str = Field(..., min_length=8, max_length=255)
    coa_port: int = Field(default=3799, ge=1, le=65535)
    coa_secret: Optional[str] = None
    mikrotik_api_host: Optional[str] = None
    mikrotik_api_port: int = Field(default=8728, ge=1, le=65535)
    mikrotik_api_user: Optional[str] = None
    mikrotik_api_pass: Optional[str] = None
    mikrotik_use_ssl: bool = False
    description: Optional[str] = None
    tags: List[str] = []


class NASDeviceUpdate(BaseModel):
    location_id: Optional[UUID] = None
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    nas_type: Optional[str] = None
    ip_address: Optional[str] = None
    secret: Optional[str] = Field(None, min_length=8, max_length=255)
    coa_port: Optional[int] = Field(None, ge=1, le=65535)
    coa_secret: Optional[str] = None
    mikrotik_api_host: Optional[str] = None
    mikrotik_api_port: Optional[int] = Field(None, ge=1, le=65535)
    mikrotik_api_user: Optional[str] = None
    mikrotik_api_pass: Optional[str] = None
    mikrotik_use_ssl: Optional[bool] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    is_active: Optional[bool] = None


class NASDeviceResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    location_id: Optional[UUID]
    name: str
    nas_type: str
    ip_address: str
    secret: str  # Masked in response
    coa_port: int
    coa_secret: Optional[str]
    mikrotik_api_host: Optional[str]
    mikrotik_api_port: int
    mikrotik_api_user: Optional[str]
    mikrotik_use_ssl: bool
    description: Optional[str]
    tags: List[str]
    is_active: bool
    last_seen_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


# --- Hotspot Package Schemas ---
class HotspotPackageCreate(BaseModel):
    location_id: Optional[UUID] = None
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    package_type: str = Field(default="voucher")
    price_cents: int = Field(default=0, ge=0)
    currency: str = Field(default="NGN", min_length=3, max_length=3)
    rate_limit_download: Optional[str] = Field(None, pattern=r"^\d+[KMGT]?$")  # e.g., "5M", "1G"
    rate_limit_upload: Optional[str] = Field(None, pattern=r"^\d+[KMGT]?$")
    session_timeout: Optional[int] = Field(None, ge=0)
    idle_timeout: Optional[int] = Field(None, ge=0)
    simultaneous_use: int = Field(default=1, ge=1)
    volume_limit_bytes: Optional[int] = Field(None, ge=0)
    volume_limit_daily_bytes: Optional[int] = Field(None, ge=0)
    validity_days: int = Field(default=1, ge=1)
    validity_hours: int = Field(default=0, ge=0)
    radius_reply: dict = {}
    allowed_nas_ids: List[UUID] = []
    blocked_nas_ids: List[UUID] = []
    time_restrictions: List[dict] = []


class HotspotPackageUpdate(BaseModel):
    location_id: Optional[UUID] = None
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    package_type: Optional[str] = None
    price_cents: Optional[int] = Field(None, ge=0)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    rate_limit_download: Optional[str] = Field(None, pattern=r"^\d+[KMGT]?$")
    rate_limit_upload: Optional[str] = Field(None, pattern=r"^\d+[KMGT]?$")
    session_timeout: Optional[int] = Field(None, ge=0)
    idle_timeout: Optional[int] = Field(None, ge=0)
    simultaneous_use: Optional[int] = Field(None, ge=1)
    volume_limit_bytes: Optional[int] = Field(None, ge=0)
    volume_limit_daily_bytes: Optional[int] = Field(None, ge=0)
    validity_days: Optional[int] = Field(None, ge=1)
    validity_hours: Optional[int] = Field(None, ge=0)
    radius_reply: Optional[dict] = None
    allowed_nas_ids: Optional[List[UUID]] = None
    blocked_nas_ids: Optional[List[UUID]] = None
    time_restrictions: Optional[List[dict]] = None
    is_active: Optional[bool] = None


class HotspotPackageResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    location_id: Optional[UUID]
    name: str
    description: Optional[str]
    package_type: str
    price_cents: int
    currency: str
    rate_limit_download: Optional[str]
    rate_limit_upload: Optional[str]
    session_timeout: Optional[int]
    idle_timeout: Optional[int]
    simultaneous_use: int
    volume_limit_bytes: Optional[int]
    volume_limit_daily_bytes: Optional[int]
    validity_days: int
    validity_hours: int
    mikrotik_rate_limit: Optional[str]
    radius_reply: dict
    allowed_nas_ids: List[UUID]
    blocked_nas_ids: List[UUID]
    time_restrictions: List[dict]
    is_active: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


# --- Voucher Schemas ---
class VoucherBatchCreate(BaseModel):
    package_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    quantity: int = Field(..., ge=1, le=50000)
    code_length: int = Field(default=10, ge=6, le=20)
    code_charset: str = Field(default="ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    prefix: str = Field(default="", max_length=20)
    suffix: str = Field(default="", max_length=20)


class VoucherBatchResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    package_id: UUID
    name: str
    quantity: int
    code_length: int
    code_charset: str
    prefix: str
    suffix: str
    status: str
    generated_count: int
    exported_at: Optional[datetime]
    export_format: Optional[str]
    error_message: Optional[str]
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    
    class Config:
        from_attributes = True


class VoucherResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    package_id: UUID
    batch_id: Optional[UUID]
    status: str
    used_by_mac: Optional[str]
    used_by_nas_id: Optional[UUID]
    used_at: Optional[datetime]
    expires_at: Optional[datetime]
    session_started_at: Optional[datetime]
    session_ends_at: Optional[datetime]
    total_bytes_up: int
    total_bytes_down: int
    total_session_time: int
    printed_at: Optional[datetime]
    created_at: datetime
    
    class Config:
        from_attributes = True


# --- Webhook Schemas ---
class WebhookEventResponse(BaseModel):
    id: UUID
    payment_provider: str
    event_type: str
    provider_event_id: str
    tenant_id: Optional[UUID]
    subscription_id: Optional[UUID]
    processed: bool
    processed_at: Optional[datetime]
    processing_error: Optional[str]
    retry_count: int
    created_at: datetime
    
    class Config:
        from_attributes = True


# --- Dashboard/Analytics Schemas ---
class TenantDashboardStats(BaseModel):
    total_routers: int
    total_locations: int
    total_packages: int
    active_vouchers: int
    used_vouchers: int
    expired_vouchers: int
    vouchers_this_month: int
    concurrent_users: int
    subscription_status: str
    subscription_ends_at: Optional[datetime]
    plan_tier: Optional[str]
    quotas: dict
    usage: dict


# --- Auth Schemas ---
class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict


class AuditLogResponse(BaseModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    action: str
    resource_type: Optional[str] = None
    resource_id: Optional[UUID] = None
    old_values: Optional[dict] = None
    new_values: Optional[dict] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class SessionResponse(BaseModel):
    id: str
    tenant_id: UUID
    router_id: Optional[str]
    username: str
    calling_station_id: Optional[str]
    called_station_id: Optional[str]
    framed_ip_address: Optional[str]
    session_start: datetime
    session_end: Optional[datetime]
    session_time: int
    input_octets: int
    output_octets: int
    terminate_cause: Optional[str]
    package_id: Optional[UUID]
    status: str


class SessionStatsResponse(BaseModel):
    active_sessions: int
    sessions_today: int
    bandwidth_today_mb: int


# =============================================================================
# SUPERADMIN ROUTES
# =============================================================================
@superadmin_router.get("/tenants", response_model=List[TenantResponse], dependencies=[Depends(require_module_permission("tenants"))])
async def list_tenants(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = None,
    search: Optional[str] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List all tenants using the live schema without ORM enum conversion."""
    clauses = ["deleted_at IS NULL"]
    params: dict[str, object] = {"skip": skip, "limit": limit}

    if status:
        clauses.append("LOWER(status) = LOWER(:status)")
        params["status"] = status

    if search:
        clauses.append("(company_name ILIKE :search OR email::text ILIKE :search)")
        params["search"] = f"%{search}%"

    query = sql_text(f"""
        SELECT id, email::text AS email, company_name, contact_name, phone,
               address_line1, address_line2, city, state_province, postal_code,
               country, timezone, locale, status, trial_ends_at, settings,
               created_at, updated_at
        FROM tenants
        WHERE {' AND '.join(clauses)}
        ORDER BY created_at DESC
        OFFSET :skip LIMIT :limit
    """)
    result = await db.execute(query, params)
    return [dict(row) for row in result.mappings().all()]


@superadmin_router.get("/audit-logs", response_model=List[AuditLogResponse], dependencies=[Depends(require_module_permission("audit_logs"))])
async def list_audit_logs(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    tenant_id: Optional[UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List audit log events for superadmin review using the live production schema."""
    base_sql = """
        SELECT id, tenant_id, user_id, action, resource_type, resource_id,
               old_values, new_values, ip_address, user_agent, created_at
        FROM audit_logs
    """
    clauses = []
    params: dict[str, object] = {"limit": limit, "skip": skip}

    if action is not None:
        clauses.append("action = :action")
        params["action"] = action
    if resource_type is not None:
        clauses.append("resource_type = :resource_type")
        params["resource_type"] = resource_type
    if tenant_id is not None:
        clauses.append("tenant_id = CAST(:tenant_id AS uuid)")
        params["tenant_id"] = str(tenant_id)
    if date_from is not None:
        clauses.append("created_at >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        clauses.append("created_at <= :date_to")
        params["date_to"] = date_to

    if clauses:
        base_sql += " WHERE " + " AND ".join(clauses)

    base_sql += " ORDER BY created_at DESC LIMIT :limit OFFSET :skip"
    result = await db.execute(sql_text(base_sql), params)
    return [dict(row) for row in result.mappings().all()]


@superadmin_router.post("/tenants", response_model=TenantResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_module_permission("tenants"))])
async def create_tenant(
    tenant_data: TenantCreate,
    request: Request,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Create new tenant using the live production schema, with optional tenant-admin and starter subscription."""
    existing = await db.execute(sql_text("SELECT id FROM tenants WHERE email = :email"), {"email": tenant_data.email})
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    admin_email = tenant_data.admin_email
    admin_password = tenant_data.admin_password
    admin_full_name = tenant_data.admin_full_name
    trial_days = tenant_data.trial_days or 14
    now = datetime.now(timezone.utc)
    trial_end = now + timedelta(days=trial_days) if trial_days > 0 else None

    chosen_plan = None
    if tenant_data.plan_id:
        plan_result = await db.execute(select(SaasPlan).where(SaasPlan.id == tenant_data.plan_id))
        chosen_plan = plan_result.scalar_one_or_none()
        if not chosen_plan:
            raise HTTPException(status_code=404, detail="Plan not found")
    else:
        plan_result = await db.execute(select(SaasPlan).where(SaasPlan.is_active == True).order_by(SaasPlan.sort_order.asc()))
        chosen_plan = plan_result.scalars().first()

    tenant_id = uuid4()
    slug = (tenant_data.company_name or "tenant").lower().strip()
    slug = "-".join("".join(ch if ch.isalnum() else " " for ch in slug).split())[:100] or f"tenant-{str(tenant_id)[:8]}"

    tenant_insert = sql_text(
        """
        INSERT INTO tenants (
            id, name, slug, is_active, settings, subscription_tier, subscription_status,
            subscription_current_period_end, trial_ends_at, max_routers, max_vouchers, max_users,
            billing_email, created_at, updated_at, email, company_name, contact_name, phone,
            city, state_province, country, timezone, locale, status
        ) VALUES (
            :id, :name, :slug, :is_active, CAST(:settings AS jsonb), :subscription_tier, :subscription_status,
            :subscription_current_period_end, :trial_ends_at, :max_routers, :max_vouchers, :max_users,
            :billing_email, :created_at, :updated_at, :email, :company_name, :contact_name, :phone,
            :city, :state_province, :country, :timezone, :locale, :status
        )
        """
    )

    tier = (chosen_plan.tier.value if chosen_plan and hasattr(chosen_plan.tier, 'value') else str(getattr(chosen_plan, 'tier', 'starter'))).lower() if chosen_plan else 'starter'
    await db.execute(
        tenant_insert,
        {
            "id": tenant_id,
            "name": tenant_data.company_name,
            "slug": slug,
            "is_active": True,
            "settings": '{}',
            "subscription_tier": tier,
            "subscription_status": 'trial' if trial_end else 'active',
            "subscription_current_period_end": trial_end,
            "trial_ends_at": trial_end,
            "max_routers": chosen_plan.max_routers if chosen_plan else 5,
            "max_vouchers": getattr(chosen_plan, 'max_vouchers_per_month', 10000) if chosen_plan else 10000,
            "max_users": getattr(chosen_plan, 'max_concurrent_users', 500) if chosen_plan else 500,
            "billing_email": tenant_data.email,
            "created_at": now,
            "updated_at": now,
            "email": tenant_data.email,
            "company_name": tenant_data.company_name,
            "contact_name": tenant_data.contact_name,
            "phone": tenant_data.phone,
            "city": tenant_data.city,
            "state_province": tenant_data.state_province,
            "country": tenant_data.country,
            "timezone": tenant_data.timezone,
            "locale": tenant_data.locale,
            "status": 'trial' if trial_end else 'active',
        },
    )

    if chosen_plan:
        sub_insert = sql_text(
            """
            INSERT INTO tenant_subscriptions (
                id, tenant_id, plan_tier, status, provider, quantity, currency, amount,
                interval, current_period_start, current_period_end, trial_end, created_at, updated_at,
                plan_id, billing_interval, payment_provider, trial_ends_at,
                usage_routers, usage_locations, usage_vouchers_this_period
            ) VALUES (
                :id, :tenant_id, :plan_tier, :status, :provider, :quantity, :currency, :amount,
                :interval, :current_period_start, :current_period_end, :trial_end, :created_at, :updated_at,
                :plan_id, :billing_interval, :payment_provider, :trial_ends_at,
                0, 0, 0
            )
            """
        )
        await db.execute(
            sub_insert,
            {
                "id": uuid4(),
                "tenant_id": tenant_id,
                "plan_tier": tier,
                "status": 'trialing' if trial_end else 'active',
                "provider": 'manual',
                "quantity": 1,
                "currency": chosen_plan.currency,
                "amount": (chosen_plan.price_monthly_cents or 0) / 100,
                "interval": 'month',
                "current_period_start": now,
                "current_period_end": trial_end or (now + timedelta(days=30)),
                "trial_end": trial_end,
                "created_at": now,
                "updated_at": now,
                "plan_id": chosen_plan.id,
                "billing_interval": 'monthly',
                "payment_provider": 'manual',
                "trial_ends_at": trial_end,
            },
        )

    if admin_email and admin_password:
        existing_admin = await db.execute(select(AdminUser).where(AdminUser.email == admin_email))
        if existing_admin.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Tenant admin email already exists")
        tenant_admin = AdminUser(
            email=admin_email,
            password_hash=get_password_hash(admin_password),
            full_name=admin_full_name or tenant_data.contact_name or tenant_data.company_name,
            role=AdminRole.TENANT_ADMIN,
            tenant_id=tenant_id,
            is_active=True,
            is_verified=True,
        )
        db.add(tenant_admin)

    await db.commit()
    
    # Audit log: tenant created
    await audit_tenant_created(
        db,
        tenant_id=tenant_id,
        actor_id=token_data.sub,
        actor_type=ActorType.SUPERADMIN,
        tenant_data={
            "email": tenant_data.email,
            "company_name": tenant_data.company_name,
            "contact_name": tenant_data.contact_name,
            "phone": tenant_data.phone,
            "city": tenant_data.city,
            "state_province": tenant_data.state_province,
            "country": tenant_data.country,
            "timezone": tenant_data.timezone,
            "locale": tenant_data.locale,
        },
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )

    return {
        "id": tenant_id,
        "email": tenant_data.email,
        "company_name": tenant_data.company_name,
        "contact_name": tenant_data.contact_name,
        "phone": tenant_data.phone,
        "address_line1": tenant_data.address_line1,
        "address_line2": tenant_data.address_line2,
        "city": tenant_data.city,
        "state_province": tenant_data.state_province,
        "postal_code": tenant_data.postal_code,
        "country": tenant_data.country,
        "timezone": tenant_data.timezone,
        "locale": tenant_data.locale,
        "status": 'trial' if trial_end else 'active',
        "trial_ends_at": trial_end,
        "settings": {},
        "created_at": now,
        "updated_at": now,
    }


@superadmin_router.get("/tenants/{tenant_id}", response_model=TenantResponse, dependencies=[Depends(require_module_permission("tenants"))])
async def get_tenant(
    tenant_id: UUID,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Get tenant details"""
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@superadmin_router.patch("/tenants/{tenant_id}", response_model=TenantResponse, dependencies=[Depends(require_module_permission("tenants"))])
async def update_tenant(
    tenant_id: UUID,
    tenant_data: TenantUpdate,
    request: Request,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Update tenant"""
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    
    old_data = {c.name: getattr(tenant, c.name) for c in tenant.__table__.columns}
    
    for field, value in tenant_data.model_dump(exclude_unset=True).items():
        setattr(tenant, field, value)
    
    tenant.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(tenant)
    
    # Audit log: tenant updated
    await audit_tenant_updated(
        db,
        tenant_id=tenant_id,
        actor_id=token_data.sub,
        actor_type=ActorType.SUPERADMIN,
        old_data=old_data,
        new_data={c.name: getattr(tenant, c.name) for c in tenant.__table__.columns},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return tenant


@superadmin_router.post("/tenants/{tenant_id}/suspend", dependencies=[Depends(require_module_permission("tenants"))])
async def suspend_tenant(
    tenant_id: UUID,
    request: Request,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Suspend tenant - immediately blocks RADIUS access (raw SQL; status column is varchar w/ ORM enum drift)"""
    old_status = (await db.execute(sql_text(
        "SELECT status::text FROM tenants WHERE id = CAST(:i AS uuid) AND deleted_at IS NULL"
    ), {"i": str(tenant_id)})).scalar()
    if old_status is None:
        raise HTTPException(status_code=404, detail="Tenant not found")

    await db.execute(sql_text(
        "UPDATE tenants SET status = :s, updated_at = now() WHERE id = CAST(:i AS uuid)"
    ), {"s": "suspended", "i": str(tenant_id)})
    await db.commit()
    
    # Audit log: tenant suspended
    await audit_tenant_updated(
        db,
        tenant_id=tenant_id,
        actor_id=token_data.sub,
        actor_type=ActorType.SUPERADMIN,
        old_data={"status": old_status},
        new_data={"status": "suspended"},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    
    # Trigger RADIUS CoA to disconnect active sessions
    # await MikroTikService.disconnect_all_sessions(tenant_id)
    
    return {"message": "Tenant suspended", "tenant_id": str(tenant_id)}


@superadmin_router.post("/tenants/{tenant_id}/activate", dependencies=[Depends(require_module_permission("tenants"))])
async def activate_tenant(
    tenant_id: UUID,
    request: Request,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Activate suspended tenant (raw SQL; status column is varchar w/ ORM enum drift)"""
    old_status = (await db.execute(sql_text(
        "SELECT status::text FROM tenants WHERE id = CAST(:i AS uuid) AND deleted_at IS NULL"
    ), {"i": str(tenant_id)})).scalar()
    if old_status is None:
        raise HTTPException(status_code=404, detail="Tenant not found")

    await db.execute(sql_text(
        "UPDATE tenants SET status = :s, updated_at = now() WHERE id = CAST(:i AS uuid)"
    ), {"s": "active", "i": str(tenant_id)})
    await db.commit()
    
    # Audit log: tenant activated
    await audit_tenant_updated(
        db,
        tenant_id=tenant_id,
        actor_id=token_data.sub,
        actor_type=ActorType.SUPERADMIN,
        old_data={"status": old_status},
        new_data={"status": "active"},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    
    return {"message": "Tenant activated", "tenant_id": str(tenant_id)}


# --- Plan Management ---
@superadmin_router.get("/plans", response_model=List[PlanResponse], dependencies=[Depends(require_module_permission("plans"))])
async def list_plans(
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List all SaaS plans"""
    result = await db.execute(select(SaasPlan).order_by(SaasPlan.sort_order))
    return result.scalars().all()


@superadmin_router.post("/plans", response_model=PlanResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_module_permission("plans"))])
async def create_plan(
    plan_data: PlanCreate,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Create new SaaS plan"""
    plan = SaasPlan(**plan_data.model_dump())
    db.add(plan)
    await db.commit()
    await db.refresh(plan)
    return plan


@superadmin_router.patch("/plans/{plan_id}", response_model=PlanResponse, dependencies=[Depends(require_module_permission("plans"))])
async def update_plan(
    plan_id: UUID,
    plan_data: PlanCreate,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Update SaaS plan"""
    result = await db.execute(select(SaasPlan).where(SaasPlan.id == plan_id))
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    
    for field, value in plan_data.model_dump(exclude_unset=True).items():
        setattr(plan, field, value)
    
    plan.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(plan)
    return plan


# --- Subscription Management ---
@superadmin_router.get("/subscriptions", response_model=List[SubscriptionResponse], dependencies=[Depends(require_module_permission("subscriptions"))])
async def list_subscriptions(
    tenant_id: Optional[UUID] = None,
    status: Optional[str] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List subscriptions using the live schema without ORM enum conversion."""
    clauses = ["1=1"]
    params: dict[str, object] = {}
    if tenant_id:
        clauses.append("s.tenant_id = CAST(:tenant_id AS uuid)")
        params["tenant_id"] = str(tenant_id)
    if status:
        clauses.append("LOWER(s.status) = LOWER(:status)")
        params["status"] = status

    query = sql_text(f"""
        SELECT s.id, s.tenant_id, s.plan_id, s.status,
               COALESCE(s.billing_interval, s.interval) AS billing_interval,
               s.current_period_start, s.current_period_end,
               COALESCE(s.trial_ends_at, s.trial_end) AS trial_ends_at,
               COALESCE(s.cancelled_at, s.canceled_at) AS cancelled_at,
               s.cancel_at_period_end,
               COALESCE(s.payment_provider, s.provider) AS payment_provider,
               s.provider_customer_id, s.provider_subscription_id,
               COALESCE(s.usage_routers, 0) AS usage_routers,
               COALESCE(s.usage_locations, 0) AS usage_locations,
               COALESCE(s.usage_vouchers_this_period, 0) AS usage_vouchers_this_period,
               CASE WHEN p.id IS NULL THEN NULL ELSE jsonb_build_object(
                   'id', p.id, 'name', p.name, 'tier', p.tier,
                   'description', p.description,
                   'price_monthly_cents', p.price_monthly_cents,
                   'price_yearly_cents', p.price_yearly_cents,
                   'currency', p.currency, 'is_active', p.is_active
               ) END AS plan
        FROM tenant_subscriptions s
        LEFT JOIN saas_plans p ON p.id = s.plan_id
        WHERE {' AND '.join(clauses)}
        ORDER BY s.created_at DESC
    """)
    result = await db.execute(query, params)
    return [dict(row) for row in result.mappings().all()]


@superadmin_router.post("/subscriptions", response_model=SubscriptionResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_module_permission("subscriptions"))])
async def create_subscription(
    sub_data: SubscriptionCreate,
    background_tasks: BackgroundTasks,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Create subscription for tenant"""
    # Verify tenant exists
    tenant_result = await db.execute(select(Tenant).where(Tenant.id == sub_data.tenant_id))
    tenant = tenant_result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    
    # Verify plan exists
    plan_result = await db.execute(select(SaasPlan).where(SaasPlan.id == sub_data.plan_id))
    plan = plan_result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    
    # Check for existing active subscription
    existing = await db.execute(
        select(TenantSubscription).where(
            TenantSubscription.tenant_id == sub_data.tenant_id,
            TenantSubscription.status.in_(["active", "trialing", "past_due"]),
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Tenant already has active subscription")
    
    # Calculate period dates
    now = datetime.now(timezone.utc)
    if sub_data.billing_interval == BillingInterval.MONTHLY:
        period_end = now.replace(day=1) + timedelta(days=32)
        period_end = period_end.replace(day=1) - timedelta(seconds=1)
    else:
        period_end = now + timedelta(days=365)
    
    trial_ends = now + timedelta(days=sub_data.trial_days) if sub_data.trial_days > 0 else None
    
    subscription = TenantSubscription(
        tenant_id=sub_data.tenant_id,
        plan_id=sub_data.plan_id,
        billing_interval=sub_data.billing_interval,
        payment_provider=sub_data.payment_provider,
        current_period_start=now,
        current_period_end=period_end,
        trial_ends_at=trial_ends,
        status=SubscriptionStatus.TRIALING if trial_ends else SubscriptionStatus.INCOMPLETE,
    )
    
    db.add(subscription)
    await db.commit()
    await db.refresh(subscription)
    
    # Trigger payment provider subscription creation in background
    background_tasks.add_task(
        BillingService.create_provider_subscription,
        subscription.id,
    )
    
    return subscription


# =============================================================================
# TENANT ROUTES (Tenant-scoped)
# =============================================================================
@tenant_router.get("/dashboard", response_model=TenantDashboardStats)
async def get_dashboard(
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get tenant dashboard statistics using the live production schema."""
    tenant = tenant_context.tenant
    tenant_id = str(tenant.id)
    month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    routers_count = await db.execute(sql_text("SELECT count(*) FROM nas WHERE tenant_id = CAST(:tenant_id AS uuid)"), {"tenant_id": tenant_id})
    locations_count = 0
    packages_count = await db.execute(sql_text("SELECT count(*) FROM hotspot_packages WHERE tenant_id = CAST(:tenant_id AS uuid) AND deleted_at IS NULL AND is_active = true"), {"tenant_id": tenant_id})
    voucher_stats = await db.execute(sql_text("""
        SELECT
          count(*) as total,
          count(*) FILTER (WHERE status = 'UNUSED') as unused,
          count(*) FILTER (WHERE status = 'USED') as used,
          count(*) FILTER (WHERE status = 'EXPIRED') as expired
        FROM vouchers
        WHERE tenant_id = CAST(:tenant_id AS uuid)
    """), {"tenant_id": tenant_id})
    v_stats = voucher_stats.mappings().first() or {"total": 0, "unused": 0, "used": 0, "expired": 0}
    vouchers_month = await db.execute(sql_text("SELECT count(*) FROM vouchers WHERE tenant_id = CAST(:tenant_id AS uuid) AND created_at >= :month_start"), {"tenant_id": tenant_id, "month_start": month_start})
    active_sessions_result = await db.execute(sql_text("SELECT count(*) FROM radacct WHERE tenant_id = CAST(:tenant_id AS uuid) AND acctstoptime IS NULL"), {"tenant_id": tenant_id})

    return TenantDashboardStats(
        total_routers=routers_count.scalar() or 0,
        total_locations=locations_count or 0,
        total_packages=packages_count.scalar() or 0,
        active_vouchers=v_stats.get("unused", 0) or 0,
        used_vouchers=v_stats.get("used", 0) or 0,
        expired_vouchers=v_stats.get("expired", 0) or 0,
        vouchers_this_month=vouchers_month.scalar() or 0,
        concurrent_users=active_sessions_result.scalar() or 0,
        subscription_status=tenant_context.subscription.status.value if tenant_context.subscription else "none",
        subscription_ends_at=tenant_context.subscription.current_period_end if tenant_context.subscription else None,
        plan_tier=tenant_context.plan_tier,
        quotas=tenant_context.quotas,
        usage={
            "routers": tenant_context.subscription.usage_routers if tenant_context.subscription else 0,
            "locations": tenant_context.subscription.usage_locations if tenant_context.subscription else 0,
            "vouchers_this_period": tenant_context.subscription.usage_vouchers_this_period if tenant_context.subscription else 0,
        },
    )


# =============================================================================
# TENANT ANALYTICS (B5) + SURVEY / NPS REPORTING (B4)
# =============================================================================
@tenant_router.get("/analytics/overview")
async def analytics_overview(
    days: int = Query(7, ge=1, le=90),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Real-time tenant analytics summary over the trailing `days` window."""
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped analytics require a tenant admin account.")
    tenant_id = str(tenant_context.tenant.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)

    row = (await db.execute(
        sql_text(
            """
            SELECT
              count(*)                                         AS total_sessions,
              count(*) FILTER (WHERE acctstoptime IS NULL)     AS active_sessions,
              count(DISTINCT username)                         AS unique_users,
              COALESCE(sum(acctinputoctets), 0)                AS bytes_in,
              COALESCE(sum(acctoutputoctets), 0)               AS bytes_out,
              COALESCE(sum(acctsessiontime), 0)                AS total_session_seconds
            FROM radacct
            WHERE tenant_id = CAST(:tid AS uuid) AND acctstarttime >= :since
            """
        ),
        {"tid": tenant_id, "since": since},
    )).mappings().first() or {}

    vouchers = (await db.execute(
        sql_text(
            """
            SELECT
              count(*) FILTER (WHERE used_at >= :since)              AS redeemed_in_window,
              count(*) FILTER (WHERE status = 'unused' AND deleted_at IS NULL) AS available
            FROM vouchers
            WHERE tenant_id = CAST(:tid AS uuid)
            """
        ),
        {"tid": tenant_id, "since": since},
    )).mappings().first() or {}

    total_bytes = int(row.get("bytes_in", 0) or 0) + int(row.get("bytes_out", 0) or 0)
    return {
        "window_days": days,
        "total_sessions": int(row.get("total_sessions", 0) or 0),
        "active_sessions": int(row.get("active_sessions", 0) or 0),
        "unique_users": int(row.get("unique_users", 0) or 0),
        "data_gb": round(total_bytes / (1024 ** 3), 3),
        "bytes_in": int(row.get("bytes_in", 0) or 0),
        "bytes_out": int(row.get("bytes_out", 0) or 0),
        "total_session_hours": round(int(row.get("total_session_seconds", 0) or 0) / 3600, 2),
        "vouchers_redeemed": int(vouchers.get("redeemed_in_window", 0) or 0),
        "vouchers_available": int(vouchers.get("available", 0) or 0),
    }


@tenant_router.get("/analytics/timeseries")
async def analytics_timeseries(
    days: int = Query(14, ge=1, le=90),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Daily session + data-usage time series for charting."""
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped analytics require a tenant admin account.")
    tenant_id = str(tenant_context.tenant.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await db.execute(
        sql_text(
            """
            SELECT date_trunc('day', acctstarttime) AS day,
                   count(*) AS sessions,
                   count(DISTINCT username) AS unique_users,
                   COALESCE(sum(acctinputoctets + acctoutputoctets), 0) AS bytes_total
            FROM radacct
            WHERE tenant_id = CAST(:tid AS uuid) AND acctstarttime >= :since
            GROUP BY 1 ORDER BY 1
            """
        ),
        {"tid": tenant_id, "since": since},
    )).mappings().all()
    return {
        "window_days": days,
        "series": [
            {
                "date": r["day"].date().isoformat() if r["day"] else None,
                "sessions": int(r["sessions"] or 0),
                "unique_users": int(r["unique_users"] or 0),
                "data_gb": round(int(r["bytes_total"] or 0) / (1024 ** 3), 3),
            }
            for r in rows
        ],
    }


@tenant_router.get("/analytics/top-locations")
async def analytics_top_locations(
    days: int = Query(30, ge=1, le=180),
    limit: int = Query(10, ge=1, le=50),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Top locations by session volume (joins radacct→nas→locations)."""
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped analytics require a tenant admin account.")
    tenant_id = str(tenant_context.tenant.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (await db.execute(
        sql_text(
            """
            SELECT COALESCE(l.name, 'Unassigned') AS location_name,
                   count(ra.*) AS sessions,
                   COALESCE(sum(ra.acctinputoctets + ra.acctoutputoctets), 0) AS bytes_total
            FROM radacct ra
            LEFT JOIN nas n ON CAST(n.ip_address AS text) = CAST(ra.nasipaddress AS text)
                           AND n.tenant_id = ra.tenant_id
            LEFT JOIN locations l ON CAST(l.id AS text) = n.location
            WHERE ra.tenant_id = CAST(:tid AS uuid) AND ra.acctstarttime >= :since
            GROUP BY 1 ORDER BY sessions DESC LIMIT :limit
            """
        ),
        {"tid": tenant_id, "since": since, "limit": limit},
    )).mappings().all()
    return {
        "window_days": days,
        "locations": [
            {
                "location": r["location_name"],
                "sessions": int(r["sessions"] or 0),
                "data_gb": round(int(r["bytes_total"] or 0) / (1024 ** 3), 3),
            }
            for r in rows
        ],
    }


@tenant_router.get("/analytics/survey")
async def analytics_survey(
    days: int = Query(90, ge=1, le=365),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Survey + NPS analytics (B4 reporting).

    NPS = %promoters (9-10) - %detractors (0-6), computed over responses that
    carry an nps_score in the window.
    """
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped analytics require a tenant admin account.")
    tenant_id = str(tenant_context.tenant.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)

    agg = (await db.execute(
        sql_text(
            """
            SELECT
              count(*)                                                    AS total_responses,
              count(rating)                                               AS rating_count,
              AVG(rating)::float                                          AS avg_rating,
              count(nps_score)                                            AS nps_count,
              count(*) FILTER (WHERE nps_score >= 9)                      AS promoters,
              count(*) FILTER (WHERE nps_score BETWEEN 7 AND 8)           AS passives,
              count(*) FILTER (WHERE nps_score <= 6 AND nps_score IS NOT NULL) AS detractors
            FROM survey_responses
            WHERE tenant_id = CAST(:tid AS uuid) AND created_at >= :since
            """
        ),
        {"tid": tenant_id, "since": since},
    )).mappings().first() or {}

    nps_count = int(agg.get("nps_count", 0) or 0)
    promoters = int(agg.get("promoters", 0) or 0)
    detractors = int(agg.get("detractors", 0) or 0)
    nps = round((promoters - detractors) / nps_count * 100, 1) if nps_count else None

    return {
        "window_days": days,
        "total_responses": int(agg.get("total_responses", 0) or 0),
        "rating_count": int(agg.get("rating_count", 0) or 0),
        "avg_rating": round(agg["avg_rating"], 2) if agg.get("avg_rating") is not None else None,
        "nps": {
            "score": nps,
            "responses": nps_count,
            "promoters": promoters,
            "passives": int(agg.get("passives", 0) or 0),
            "detractors": detractors,
        },
    }


@tenant_router.get("/sessions", response_model=List[SessionResponse])
async def list_sessions(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    router_id: Optional[str] = None,
    username: Optional[str] = None,
    status: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant RADIUS accounting sessions using the live production schema."""
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped session analytics require a tenant admin account.")
    tenant_id = str(tenant_context.tenant.id)
    base_sql = """
        SELECT acctsessionid, tenant_id, nasipaddress, username, callingstationid, calledstationid,
               framedipaddress, acctstarttime, acctstoptime, acctsessiontime,
               acctinputoctets, acctoutputoctets, acctterminatecause
        FROM radacct
    """
    clauses = ["tenant_id = CAST(:tenant_id AS uuid)"]
    params: dict[str, object] = {"tenant_id": tenant_id, "limit": limit, "skip": skip}
    if username:
        clauses.append("username ILIKE :username")
        params["username"] = f"%{username}%"
    if status == 'active':
        clauses.append("acctstoptime IS NULL")
    elif status == 'terminated':
        clauses.append("acctstoptime IS NOT NULL")
    if start_date:
        clauses.append("acctstarttime >= :start_date")
        params["start_date"] = start_date
    if end_date:
        clauses.append("acctstarttime <= :end_date")
        params["end_date"] = end_date
    if router_id:
        clauses.append("CAST(nasipaddress AS text) = :router_id")
        params["router_id"] = router_id
    sql = base_sql + " WHERE " + " AND ".join(clauses) + " ORDER BY acctstarttime DESC LIMIT :limit OFFSET :skip"
    result = await db.execute(sql_text(sql), params)
    rows = result.mappings().all()
    return [
        {
            "id": r["acctsessionid"],
            "tenant_id": r["tenant_id"],
            "router_id": str(r["nasipaddress"]) if r["nasipaddress"] else None,
            "username": r["username"],
            "calling_station_id": r["callingstationid"],
            "called_station_id": r["calledstationid"],
            "framed_ip_address": str(r["framedipaddress"]) if r["framedipaddress"] else None,
            "session_start": r["acctstarttime"],
            "session_end": r["acctstoptime"],
            "session_time": r["acctsessiontime"] or 0,
            "input_octets": r["acctinputoctets"] or 0,
            "output_octets": r["acctoutputoctets"] or 0,
            "terminate_cause": r["acctterminatecause"],
            "package_id": None,
            "status": "active" if r["acctstoptime"] is None else "terminated",
        }
        for r in rows
    ]


@tenant_router.get("/sessions/stats", response_model=SessionStatsResponse)
async def get_session_stats(
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get tenant session summary statistics."""
    if tenant_context.tenant is None:
        raise HTTPException(status_code=403, detail="Tenant-scoped session analytics require a tenant admin account.")
    day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    active = await db.execute(
        select(func.count(RadAcct.radacctid)).where(
            RadAcct.tenant_id == tenant_context.tenant.id,
            RadAcct.acctstoptime.is_(None),
        )
    )
    today = await db.execute(
        select(func.count(RadAcct.radacctid)).where(
            RadAcct.tenant_id == tenant_context.tenant.id,
            RadAcct.acctstarttime >= day_start,
        )
    )
    bandwidth = await db.execute(
        select(func.coalesce(func.sum(RadAcct.acctinputoctets + RadAcct.acctoutputoctets), 0)).where(
            RadAcct.tenant_id == tenant_context.tenant.id,
            RadAcct.acctstarttime >= day_start,
        )
    )
    return {
        "active_sessions": active.scalar() or 0,
        "sessions_today": today.scalar() or 0,
        "bandwidth_today_mb": int((bandwidth.scalar() or 0) / 1024 / 1024),
    }


# --- Locations ---
@tenant_router.get("/locations", response_model=List[LocationResponse])
async def list_locations(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant locations using the live production schema."""
    tenant_id = str(tenant_context.tenant.id)
    sql = sql_text(
        """
        SELECT id, tenant_id, name, description, address_line1, address_line2, city,
               state_province, country, latitude, longitude, timezone,
               portal_settings, is_active, created_at, updated_at
        FROM locations
        WHERE tenant_id = CAST(:tenant_id AS uuid)
          AND deleted_at IS NULL
        ORDER BY created_at DESC
        LIMIT :limit OFFSET :skip
        """
    )
    result = await db.execute(sql, {"tenant_id": tenant_id, "limit": limit, "skip": skip})
    return [dict(row) for row in result.mappings().all()]


@tenant_router.post("/locations", response_model=LocationResponse, status_code=status.HTTP_201_CREATED)
async def create_location(
    location_data: LocationCreate,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Create new location using the live production schema."""
    tenant_id = str(tenant_context.tenant.id)
    now = datetime.now(timezone.utc)
    location_id = uuid4()
    portal_settings = location_data.portal_settings or {
        "theme": "default",
        "brand_name": tenant_context.tenant.company_name,
        "headline": "Connect to WiFi",
        "subheadline": "Enter your voucher or account credentials to continue",
        "logo_url": None,
        "background_url": None,
        "primary_color": "#2563eb",
        "accent_color": "#0f172a",
        "button_text": "Connect",
        "terms_url": None,
        "privacy_url": None,
        "custom_css": "",
        "supported_languages": ["en"],
        "default_language": "en",
        "show_social_login": False,
        "social_providers": [],
        "show_signup_form": False,
        "show_survey": False,
        "survey_title": "How was your visit?",
        "survey_enabled": False,
        "footer_text": "Powered by Hotspot Platform",
    }
    sql = sql_text(
        """
        INSERT INTO locations (
            id, tenant_id, name, description, address_line1, address_line2, city,
            state_province, country, latitude, longitude, timezone,
            portal_settings, is_active, created_at, updated_at
        ) VALUES (
            :id, CAST(:tenant_id AS uuid), :name, :description, :address_line1, :address_line2, :city,
            :state_province, :country, :latitude, :longitude, :timezone,
            CAST(:portal_settings AS jsonb), :is_active, :created_at, :updated_at
        )
        """
    )
    await db.execute(sql, {
        "id": location_id,
        "tenant_id": tenant_id,
        "name": location_data.name,
        "description": location_data.description,
        "address_line1": location_data.address_line1,
        "address_line2": location_data.address_line2,
        "city": location_data.city,
        "state_province": location_data.state_province,
        "country": location_data.country,
        "latitude": location_data.latitude,
        "longitude": location_data.longitude,
        "timezone": location_data.timezone,
        "portal_settings": __import__('json').dumps(portal_settings),
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    })
    await db.commit()
    
    # Audit log: location created
    await audit_location_created(
        db,
        tenant_id=tenant_context.tenant.id,
        location_id=location_id,
        actor_id=tenant_context.tenant.id,
        actor_type=ActorType.TENANT_ADMIN,
        location_data={
            "name": location_data.name,
            "description": location_data.description,
            "city": location_data.city,
            "country": location_data.country,
            "theme": portal_settings.get("theme", "default"),
        },
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    
    return {
        "id": location_id,
        "tenant_id": tenant_context.tenant.id,
        "name": location_data.name,
        "description": location_data.description,
        "address_line1": location_data.address_line1,
        "address_line2": location_data.address_line2,
        "city": location_data.city,
        "state_province": location_data.state_province,
        "country": location_data.country,
        "latitude": location_data.latitude,
        "longitude": location_data.longitude,
        "timezone": location_data.timezone,
        "portal_settings": portal_settings,
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }


@tenant_router.get("/locations/{location_id}", response_model=LocationResponse)
async def get_location(
    location_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get location details using the live production schema."""
    sql = sql_text(
        """
        SELECT id, tenant_id, name, description, address_line1, address_line2, city,
               state_province, country, latitude, longitude, timezone,
               portal_settings, is_active, created_at, updated_at
        FROM locations
        WHERE id = CAST(:location_id AS uuid)
          AND tenant_id = CAST(:tenant_id AS uuid)
          AND deleted_at IS NULL
        LIMIT 1
        """
    )
    result = await db.execute(sql, {"location_id": str(location_id), "tenant_id": str(tenant_context.tenant.id)})
    row = result.mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Location not found")
    return dict(row)


@tenant_router.patch("/locations/{location_id}", response_model=LocationResponse)
async def update_location(
    location_id: UUID,
    location_data: LocationUpdate,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Update location using the live production schema."""
    current = await get_location(location_id, tenant_context, db)
    payload = location_data.model_dump(exclude_unset=True)
    merged = {**current, **payload}
    portal_settings = payload.get("portal_settings", current.get("portal_settings") or {})
    sql = sql_text(
        """
        UPDATE locations
        SET name = :name,
            description = :description,
            address_line1 = :address_line1,
            address_line2 = :address_line2,
            city = :city,
            state_province = :state_province,
            country = :country,
            latitude = :latitude,
            longitude = :longitude,
            timezone = :timezone,
            portal_settings = CAST(:portal_settings AS jsonb),
            is_active = :is_active,
            updated_at = :updated_at
        WHERE id = CAST(:location_id AS uuid)
          AND tenant_id = CAST(:tenant_id AS uuid)
          AND deleted_at IS NULL
        """
    )
    now = datetime.now(timezone.utc)
    await db.execute(sql, {
        "location_id": str(location_id),
        "tenant_id": str(tenant_context.tenant.id),
        "name": merged.get("name"),
        "description": merged.get("description"),
        "address_line1": merged.get("address_line1"),
        "address_line2": merged.get("address_line2"),
        "city": merged.get("city"),
        "state_province": merged.get("state_province"),
        "country": merged.get("country"),
        "latitude": merged.get("latitude"),
        "longitude": merged.get("longitude"),
        "timezone": merged.get("timezone"),
        "portal_settings": __import__('json').dumps(portal_settings),
        "is_active": merged.get("is_active", True),
        "updated_at": now,
    })
    await db.commit()
    merged["portal_settings"] = portal_settings
    merged["updated_at"] = now
    
    # Audit log: location updated
    old_portal_settings = current.get("portal_settings") or {}
    new_portal_settings = portal_settings
    
    await audit_location_updated(
        db,
        tenant_id=tenant_context.tenant.id,
        location_id=location_id,
        actor_id=tenant_context.tenant.id,
        actor_type=ActorType.TENANT_ADMIN,
        old_data={
            "name": current.get("name"),
            "description": current.get("description"),
            "city": current.get("city"),
            "country": current.get("country"),
            "theme": old_portal_settings.get("theme", "default"),
        },
        new_data={
            "name": merged.get("name"),
            "description": merged.get("description"),
            "city": merged.get("city"),
            "country": merged.get("country"),
            "theme": new_portal_settings.get("theme", "default"),
        },
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    
    return merged


@tenant_router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_location(
    location_id: UUID,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Soft delete location using the live production schema."""
    sql = sql_text(
        """
        UPDATE locations
        SET deleted_at = :deleted_at
        WHERE id = CAST(:location_id AS uuid)
          AND tenant_id = CAST(:tenant_id AS uuid)
          AND deleted_at IS NULL
        """
    )
    await db.execute(sql, {
        "location_id": str(location_id),
        "tenant_id": str(tenant_context.tenant.id),
        "deleted_at": datetime.now(timezone.utc),
    })
    await db.commit()
    
    # Audit log: location deleted
    await audit_location_deleted(
        db,
        tenant_id=tenant_context.tenant.id,
        location_id=location_id,
        actor_id=tenant_context.tenant.id,
        actor_type=ActorType.TENANT_ADMIN,
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )


# --- NAS Devices ---
@tenant_router.get("/routers", response_model=List[NASDeviceResponse])
async def list_routers(
    location_id: Optional[UUID] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant routers using the live production `nas` schema."""
    clauses = ["tenant_id = CAST(:tenant_id AS uuid)", "deleted_at IS NULL"]
    params: dict[str, object] = {"tenant_id": str(tenant_context.tenant.id), "limit": limit, "skip": skip}
    if location_id:
        clauses.append("location = :location_id")
        params["location_id"] = str(location_id)
    sql = sql_text(
        """
        SELECT id, tenant_id, location, name, nas_type, ip_address, secret,
               coa_port, coa_secret, api_username, api_password, api_port, api_use_ssl,
               description, sync_status, is_active, created_at, updated_at
        FROM nas
        WHERE """ + " AND ".join(clauses) + " ORDER BY created_at DESC LIMIT :limit OFFSET :skip"
    )
    result = await db.execute(sql, params)
    rows = result.mappings().all()
    return [
        {
            "id": r["id"],
            "tenant_id": r["tenant_id"],
            "location_id": r["location"],
            "name": r["name"],
            "nas_type": r["nas_type"],
            "ip_address": r["ip_address"],
            "secret": "********",
            "coa_port": r["coa_port"],
            "coa_secret": r["coa_secret"],
            "mikrotik_api_host": r["ip_address"],
            "mikrotik_api_port": r["api_port"] or 8728,
            "mikrotik_api_user": r["api_username"],
            "mikrotik_use_ssl": bool(r["api_use_ssl"]),
            "description": r["description"],
            "tags": [],
            "is_active": bool(r["is_active"]),
            "last_seen_at": None,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


@tenant_router.post("/routers", response_model=NASDeviceResponse, status_code=status.HTTP_201_CREATED)
async def create_router(
    router_data: NASDeviceCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Create router using the live production `nas` schema."""
    tenant_id = str(tenant_context.tenant.id)
    existing = await db.execute(
        sql_text("SELECT id FROM nas WHERE tenant_id = CAST(:tenant_id AS uuid) AND ip_address = :ip_address AND deleted_at IS NULL"),
        {"tenant_id": tenant_id, "ip_address": router_data.ip_address},
    )
    if existing.first():
        raise HTTPException(status_code=400, detail="Router with this IP already exists")

    if router_data.location_id:
        loc = await get_location(router_data.location_id, tenant_context, db)
        if not loc:
            raise HTTPException(status_code=404, detail="Location not found")

    router_id = uuid4()
    now = datetime.now(timezone.utc)
    sql = sql_text(
        """
        INSERT INTO nas (
            id, tenant_id, name, nas_type, ip_address, secret, coa_port, coa_secret,
            description, location, is_active, api_username, api_password, api_port,
            api_use_ssl, created_at, updated_at
        ) VALUES (
            :id, CAST(:tenant_id AS uuid), :name, :nas_type, :ip_address, :secret, :coa_port, :coa_secret,
            :description, :location, :is_active, :api_username, :api_password, :api_port,
            :api_use_ssl, :created_at, :updated_at
        )
        """
    )
    await db.execute(sql, {
        "id": router_id,
        "tenant_id": tenant_id,
        "name": router_data.name,
        "nas_type": router_data.nas_type,
        "ip_address": router_data.ip_address,
        "secret": router_data.secret,
        "coa_port": router_data.coa_port,
        "coa_secret": router_data.coa_secret,
        "description": router_data.description,
        "location": str(router_data.location_id) if router_data.location_id else None,
        "is_active": True,
        "api_username": router_data.mikrotik_api_user,
        "api_password": _nas_encrypt_password(router_data.mikrotik_api_pass),
        "api_port": router_data.mikrotik_api_port,
        "api_use_ssl": router_data.mikrotik_use_ssl,
        "created_at": now,
        "updated_at": now,
    })
    await db.commit()
    
    # Audit log: router created
    await audit_router_created(
        db,
        tenant_id=tenant_context.tenant.id,
        router_id=router_id,
        actor_id=tenant_context.tenant.id,
        actor_type=ActorType.TENANT_ADMIN,
        new_data={
            "name": router_data.name,
            "nas_type": router_data.nas_type,
            "ip_address": router_data.ip_address,
            "location_id": str(router_data.location_id) if router_data.location_id else None,
        },
    )
    
    return {
        "id": router_id,
        "tenant_id": tenant_context.tenant.id,
        "location_id": router_data.location_id,
        "name": router_data.name,
        "nas_type": router_data.nas_type,
        "ip_address": router_data.ip_address,
        "secret": "********",
        "coa_port": router_data.coa_port,
        "coa_secret": router_data.coa_secret,
        "mikrotik_api_host": router_data.ip_address,
        "mikrotik_api_port": router_data.mikrotik_api_port,
        "mikrotik_api_user": router_data.mikrotik_api_user,
        "mikrotik_use_ssl": router_data.mikrotik_use_ssl,
        "description": router_data.description,
        "tags": [],
        "is_active": True,
        "last_seen_at": None,
        "created_at": now,
        "updated_at": now,
    }


@tenant_router.get("/routers/{router_id}", response_model=NASDeviceResponse)
async def get_router(
    router_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get router details using the live production `nas` schema."""
    result = await db.execute(
        sql_text(
            """
            SELECT id, tenant_id, name, nas_type, ip_address, secret, coa_port, coa_secret,
                   description, location, is_active, api_username, api_password, api_port,
                   api_use_ssl, created_at, updated_at
            FROM nas
            WHERE id = CAST(:router_id AS uuid)
              AND tenant_id = CAST(:tenant_id AS uuid)
              AND deleted_at IS NULL
            LIMIT 1
            """
        ),
        {"router_id": str(router_id), "tenant_id": str(tenant_context.tenant.id)},
    )
    row = result.mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Router not found")
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "location_id": row["location"],
        "name": row["name"],
        "nas_type": row["nas_type"],
        "ip_address": row["ip_address"],
        "secret": "********",
        "coa_port": row["coa_port"],
        "coa_secret": row["coa_secret"],
        "mikrotik_api_host": row["ip_address"],
        "mikrotik_api_port": row["api_port"] or 8728,
        "mikrotik_api_user": row["api_username"],
        "mikrotik_use_ssl": bool(row["api_use_ssl"]),
        "description": row["description"],
        "tags": [],
        "is_active": bool(row["is_active"]),
        "last_seen_at": None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@tenant_router.patch("/routers/{router_id}", response_model=NASDeviceResponse)
async def update_router(
    router_id: UUID,
    router_data: NASDeviceUpdate,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Update router using the live production `nas` schema."""
    current = await get_router(router_id, tenant_context, db)
    payload = router_data.model_dump(exclude_unset=True)
    merged = {**current, **payload}
    sql = sql_text(
        """
        UPDATE nas
        SET name = :name,
            nas_type = :nas_type,
            ip_address = :ip_address,
            secret = COALESCE(:secret, secret),
            coa_port = :coa_port,
            coa_secret = :coa_secret,
            description = :description,
            location = :location,
            is_active = :is_active,
            api_username = :api_username,
            api_password = COALESCE(:api_password, api_password),
            api_port = :api_port,
            api_use_ssl = :api_use_ssl,
            updated_at = :updated_at
        WHERE id = CAST(:router_id AS uuid)
          AND tenant_id = CAST(:tenant_id AS uuid)
          AND deleted_at IS NULL
        """
    )
    now = datetime.now(timezone.utc)
    await db.execute(sql, {
        "router_id": str(router_id),
        "tenant_id": str(tenant_context.tenant.id),
        "name": merged.get("name"),
        "nas_type": merged.get("nas_type", "mikrotik"),
        "ip_address": merged.get("ip_address"),
        "secret": payload.get("secret"),
        "coa_port": merged.get("coa_port"),
        "coa_secret": merged.get("coa_secret"),
        "description": merged.get("description"),
        "location": str(merged.get("location_id")) if merged.get("location_id") else None,
        "is_active": merged.get("is_active", True),
        "api_username": merged.get("mikrotik_api_user"),
        "api_password": _nas_encrypt_password(payload.get("mikrotik_api_pass")),
        "api_port": merged.get("mikrotik_api_port"),
        "api_use_ssl": merged.get("mikrotik_use_ssl", False),
        "updated_at": now,
    })
    await db.commit()
    merged["updated_at"] = now
    return merged


@tenant_router.post("/routers/{router_id}/sync")
async def sync_router(
    router_id: UUID,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Trigger router sync using the live production `nas` schema."""
    router = await get_router(router_id, tenant_context, db)
    if router["nas_type"] != "mikrotik":
        raise HTTPException(status_code=400, detail="Sync only supported for MikroTik routers")
    background_tasks.add_task(MikroTikService.full_sync, router_id)
    return {"message": "Sync started", "router_id": str(router_id)}


@tenant_router.post("/routers/{router_id}/coa/disconnect")
async def coa_disconnect(
    router_id: UUID,
    session_id: str = Query(...),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Send CoA Disconnect using the live production `nas` schema."""
    router = await get_router(router_id, tenant_context, db)
    success = await MikroTikService.send_coa_disconnect(router, session_id)
    return {"success": success, "session_id": session_id}


# --- Hotspot Packages ---
@tenant_router.get("/packages", response_model=List[HotspotPackageResponse])
async def list_packages(
    location_id: Optional[UUID] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant packages using the live production schema.

    Packages are tenant-wide in production (there is no location_id column), so
    location_id is retained only for API compatibility and does not narrow the
    result. Values are mapped into the legacy response contract explicitly.
    """
    def _speed(value):
        if not value:
            return None
        value = int(value)
        if value % 1_000_000 == 0:
            return f"{value // 1_000_000}M"
        if value % 1_000 == 0:
            return f"{value // 1_000}K"
        return str(value)

    rows = (await db.execute(
        sql_text(
            """
            SELECT id, tenant_id, name, description, price, currency,
                   download_speed, upload_speed, session_timeout, idle_timeout,
                   simultaneous_devices, data_limit, uptime_limit, is_active,
                   sort_order, mikrotik_rate_limit, radius_attributes,
                   created_at, updated_at
            FROM hotspot_packages
            WHERE tenant_id = CAST(:tid AS uuid) AND deleted_at IS NULL
            ORDER BY sort_order, created_at DESC
            LIMIT :limit OFFSET :skip
            """
        ),
        {"tid": str(tenant_context.tenant.id), "limit": limit, "skip": skip},
    )).mappings().all()
    return [{
        "id": r["id"], "tenant_id": r["tenant_id"], "location_id": None,
        "name": r["name"], "description": r["description"], "package_type": "voucher",
        "price_cents": int(Decimal(r["price"] or 0) * 100), "currency": r["currency"],
        "rate_limit_download": _speed(r["download_speed"]),
        "rate_limit_upload": _speed(r["upload_speed"]),
        "session_timeout": r["session_timeout"], "idle_timeout": r["idle_timeout"],
        "simultaneous_use": r["simultaneous_devices"] or 1,
        "volume_limit_bytes": r["data_limit"], "volume_limit_daily_bytes": None,
        "validity_days": max(1, int((r["uptime_limit"] or 86400) / 86400)),
        "validity_hours": int(((r["uptime_limit"] or 0) % 86400) / 3600),
        "mikrotik_rate_limit": r["mikrotik_rate_limit"],
        "radius_reply": r["radius_attributes"] or {}, "allowed_nas_ids": [],
        "blocked_nas_ids": [], "time_restrictions": [], "is_active": r["is_active"],
        "sort_order": r["sort_order"], "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    } for r in rows]


@tenant_router.post("/packages", response_model=HotspotPackageResponse, status_code=status.HTTP_201_CREATED)
async def create_package(
    package_data: HotspotPackageCreate,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    _quota: None = Depends(check_quota("packages")),
):
    """Create new hotspot package"""
    # Verify location if provided
    if package_data.location_id:
        loc_result = await db.execute(
            select(Location).where(
                Location.id == package_data.location_id,
                Location.tenant_id == tenant_context.tenant.id,
                Location.deleted_at.is_(None),
            )
        )
        if not loc_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Location not found")
    
    package = HotspotPackage(
        tenant_id=tenant_context.tenant.id,
        **package_data.model_dump(),
    )
    db.add(package)
    await db.commit()
    await db.refresh(package)
    
    # Update subscription usage
    if tenant_context.subscription:
        tenant_context.subscription.usage_packages = (tenant_context.subscription.usage_packages or 0) + 1
        await db.commit()
    
    # Push to all tenant routers
    background_tasks.add_task(MikroTikService.push_package_to_routers, package.id)
    
    return package


@tenant_router.get("/packages/{package_id}", response_model=HotspotPackageResponse)
async def get_package(
    package_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get package details"""
    result = await db.execute(
        select(HotspotPackage).where(
            HotspotPackage.id == package_id,
            HotspotPackage.tenant_id == tenant_context.tenant.id,
            HotspotPackage.deleted_at.is_(None),
        )
    )
    package = result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    return package


@tenant_router.patch("/packages/{package_id}", response_model=HotspotPackageResponse)
async def update_package(
    package_id: UUID,
    package_data: HotspotPackageUpdate,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Update hotspot package"""
    result = await db.execute(
        select(HotspotPackage).where(
            HotspotPackage.id == package_id,
            HotspotPackage.tenant_id == tenant_context.tenant.id,
            HotspotPackage.deleted_at.is_(None),
        )
    )
    package = result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    
    for field, value in package_data.model_dump(exclude_unset=True).items():
        setattr(package, field, value)
    
    package.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(package)
    
    # Push updates to routers
    background_tasks.add_task(MikroTikService.push_package_to_routers, package.id)
    
    return package


@tenant_router.delete("/packages/{package_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_package(
    package_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Soft delete package"""
    result = await db.execute(
        select(HotspotPackage).where(
            HotspotPackage.id == package_id,
            HotspotPackage.tenant_id == tenant_context.tenant.id,
            HotspotPackage.deleted_at.is_(None),
        )
    )
    package = result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    
    package.deleted_at = datetime.now(timezone.utc)
    await db.commit()


# --- Voucher Management ---
@tenant_router.post("/vouchers/batches", response_model=VoucherBatchResponse, status_code=status.HTTP_201_CREATED)
async def create_voucher_batch(
    batch_data: VoucherBatchCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    _quota: None = Depends(check_quota("vouchers", 1)),  # Check batch creation quota
):
    """Create voucher batch for bulk generation"""
    # Verify package belongs to tenant
    pkg_result = await db.execute(
        select(HotspotPackage).where(
            HotspotPackage.id == batch_data.package_id,
            HotspotPackage.tenant_id == tenant_context.tenant.id,
            HotspotPackage.deleted_at.is_(None),
        )
    )
    package = pkg_result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    
    batch = VoucherBatch(
        tenant_id=tenant_context.tenant.id,
        **batch_data.model_dump(),
        status="pending",
    )
    db.add(batch)
    await db.commit()
    await db.refresh(batch)
    
    # Generate vouchers in background
    background_tasks.add_task(VoucherService.generate_batch, batch.id)
    
    # Update subscription usage
    if tenant_context.subscription:
        tenant_context.subscription.usage_vouchers_this_period += batch_data.quantity
        await db.commit()
    
    # Audit log: voucher batch created
    await audit_voucher_batch_created(
        db,
        tenant_id=tenant_context.tenant.id,
        batch_id=batch.id,
        actor_id=tenant_context.tenant.id,
        actor_type=ActorType.TENANT_ADMIN,
        batch_data={
            "package_id": str(batch_data.package_id),
            "quantity": batch_data.quantity,
        },
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    
    return batch


@tenant_router.get("/vouchers/batches", response_model=List[VoucherBatchResponse])
async def list_voucher_batches(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List voucher batches.

    Production-compatible: the ``voucher_batches`` table does not exist in the
    live schema yet. Rather than 500, degrade to an empty list so the UI shows
    an honest empty state until batch persistence is provisioned.
    """
    exists = (await db.execute(sql_text(
        "SELECT to_regclass('public.voucher_batches') IS NOT NULL"
    ))).scalar()
    if not exists:
        return []

    query = select(VoucherBatch).where(
        VoucherBatch.tenant_id == tenant_context.tenant.id,
    ).order_by(VoucherBatch.created_at.desc()).offset(skip).limit(limit)

    result = await db.execute(query)
    return result.scalars().all()


@tenant_router.get("/vouchers/batches/{batch_id}/export")
async def export_voucher_batch(
    batch_id: UUID,
    format: str = Query("csv", pattern="^(csv|pdf|qr_pdf)$"),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Export vouchers as CSV, PDF, or QR code PDF"""
    result = await db.execute(
        select(VoucherBatch).where(
            VoucherBatch.id == batch_id,
            VoucherBatch.tenant_id == tenant_context.tenant.id,
        )
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    
    if batch.status != "completed":
        raise HTTPException(status_code=400, detail="Batch not ready for export")
    
    # Generate export file
    file_path = await VoucherService.export_batch(batch_id, format)
    
    return FileResponse(
        file_path,
        media_type="application/octet-stream",
        filename=f"vouchers_{batch.name}.{format}",
    )


@tenant_router.get("/vouchers", response_model=List[VoucherResponse])
async def list_vouchers(
    package_id: Optional[UUID] = None,
    batch_id: Optional[UUID] = None,
    status: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List vouchers with filters.

    Production-compatible: the live ``vouchers`` table predates the ORM model
    (no ``code_hash``/``used_by_nas_id``/``printed_at`` columns, single
    ``bytes_used`` instead of split up/down counters). Query only real columns
    and map them onto the response contract.
    """
    conditions = ["tenant_id = :tenant_id", "deleted_at IS NULL"]
    params = {
        "tenant_id": str(tenant_context.tenant.id),
        "skip": skip,
        "limit": limit,
    }
    if package_id:
        conditions.append("package_id = :package_id")
        params["package_id"] = str(package_id)
    if batch_id:
        conditions.append("batch_id = :batch_id")
        params["batch_id"] = str(batch_id)
    if status:
        conditions.append("status = :status")
        params["status"] = status

    where_clause = " AND ".join(conditions)
    rows = (await db.execute(sql_text(
        f"""
        SELECT id, tenant_id, package_id, batch_id, status,
               used_by_mac, used_at, expires_at,
               session_start, session_end, bytes_used, session_time, created_at
        FROM vouchers
        WHERE {where_clause}
        ORDER BY created_at DESC
        OFFSET :skip LIMIT :limit
        """
    ), params)).mappings().all()

    return [
        {
            "id": r["id"],
            "tenant_id": r["tenant_id"],
            "package_id": r["package_id"],
            "batch_id": r["batch_id"],
            "status": r["status"],
            "used_by_mac": r["used_by_mac"],
            "used_by_nas_id": None,
            "used_at": r["used_at"],
            "expires_at": r["expires_at"],
            "session_started_at": r["session_start"],
            "session_ends_at": r["session_end"],
            "total_bytes_up": 0,
            "total_bytes_down": r["bytes_used"] or 0,
            "total_session_time": r["session_time"] or 0,
            "printed_at": None,
            "created_at": r["created_at"],
        }
        for r in rows
    ]


# =============================================================================
# TENANT BILLING — PAYSTACK
# =============================================================================
class PaystackInitRequest(BaseModel):
    amount: Decimal  # major units (e.g. 25000.00 NGN)
    email: Optional[str] = None  # defaults to tenant billing email
    currency: Optional[str] = None
    interval: str = "month"  # month | year
    callback_url: Optional[str] = None


@tenant_router.post("/billing/paystack/initialize")
async def paystack_initialize(
    body: PaystackInitRequest,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Initialize a Paystack transaction for the current tenant and return the
    hosted authorization_url to redirect the tenant admin to."""
    if not PaystackService.is_configured():
        raise HTTPException(status_code=503, detail="Paystack is not configured on this server.")

    tenant = tenant_context.tenant
    email = body.email or getattr(tenant, "email", None)
    if not email:
        raise HTTPException(status_code=400, detail="No billing email available for this tenant.")

    metadata = {
        "tenant_id": str(tenant.id),
        "interval": body.interval,
        "company_name": getattr(tenant, "company_name", None),
    }
    try:
        result = await PaystackService.initialize_transaction(
            email=email,
            amount_major=body.amount,
            currency=body.currency,
            metadata=metadata,
            callback_url=body.callback_url,
        )
    except PaystackError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    # Audit: payment initiated
    await write_audit_log(
        db,
        action="billing.paystack.initialized",
        resource_type="payment",
        tenant_id=tenant.id,
        actor_id=tenant.id,
        new_values={"reference": result.get("reference"), "amount": str(body.amount), "interval": body.interval},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return result


@tenant_router.get("/billing/paystack/verify/{reference}")
async def paystack_verify(
    reference: str,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Verify a Paystack transaction server-side and, on success, activate the
    tenant subscription. Call this from your post-payment callback page."""
    if not PaystackService.is_configured():
        raise HTTPException(status_code=503, detail="Paystack is not configured on this server.")

    try:
        verified = await PaystackService.verify_transaction(reference)
    except PaystackError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    if verified.get("status") != "success":
        return {"status": verified.get("status", "unknown"), "reference": reference, "activated": False}

    # Guard: the verified transaction must belong to this tenant.
    meta_tenant = (verified.get("metadata") or {}).get("tenant_id")
    if meta_tenant and str(meta_tenant) != str(tenant_context.tenant.id):
        raise HTTPException(status_code=403, detail="Transaction does not belong to this tenant.")

    result = await PaystackService.activate_subscription_from_payment(
        db,
        tenant_id=tenant_context.tenant.id,
        reference=reference,
        verified=verified,
        interval=(verified.get("metadata") or {}).get("interval", "month"),
    )

    await write_audit_log(
        db,
        action="billing.paystack.verified",
        resource_type="payment",
        tenant_id=tenant_context.tenant.id,
        actor_id=tenant_context.tenant.id,
        new_values={"reference": reference, "result": result.get("status"), "amount": result.get("amount")},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "success", "reference": reference, "activated": result.get("status") == "activated", **result}


# =============================================================================
# MANUAL / BANK-TRANSFER BILLING WITH ADMIN APPROVAL (B1)
# =============================================================================
class ManualPaymentRequest(BaseModel):
    amount: Decimal
    currency: Optional[str] = None
    tenant_id: Optional[UUID] = None  # superadmin: act on behalf of tenant
    interval: str = "month"           # month | year
    reference_note: Optional[str] = None   # payer's bank ref / narration
    method: str = "bank_transfer"     # bank_transfer | cash | pos | other


def _gen_invoice_number() -> str:
    return "INV-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + uuid4().hex[:8].upper()


@tenant_router.post("/billing/manual/request")
async def manual_payment_request(
    body: ManualPaymentRequest,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    token_data: TokenData = Depends(get_current_user),
):
    # Superadmin can act on behalf of a tenant via body.tenant_id; tenant admins use own context.
    target_tenant_id = None
    if tenant_context.tenant is not None:
        target_tenant_id = tenant_context.tenant.id
    elif getattr(token_data, "role", None) == "superadmin" and body.tenant_id is not None:
        from sqlalchemy import text as _t
        row = (await db.execute(
            _t("SELECT id FROM tenants WHERE id = CAST(:tid AS uuid) AND deleted_at IS NULL"),
            {"tid": str(body.tenant_id)},
        )).first()
        if not row:
            raise HTTPException(status_code=404, detail="Tenant not found")
        target_tenant_id = row[0]
    else:
        raise HTTPException(status_code=403, detail="Tenant context required for manual payment request")

    _orig_tenant = tenant_context.tenant
    class _Ctx:
        id = target_tenant_id
    tenant = _Ctx()
    """Tenant submits an offline (bank transfer / cash / POS) payment for review.

    Creates a `pending_review` invoice. A superadmin later approves it, which
    marks the invoice paid and activates/extends the subscription."""
    currency = (body.currency or "NGN").upper()
    invoice_id = uuid4()
    invoice_number = _gen_invoice_number()
    now = datetime.now(timezone.utc)

    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant.id)},
    )
    await db.execute(
        sql_text(
            """
            INSERT INTO invoices (
                id, tenant_id, provider, invoice_number, status, currency,
                amount_due, amount_paid, amount_remaining, metadata, created_at, updated_at
            ) VALUES (
                :id, CAST(:tid AS uuid), 'bank_transfer', :num, 'pending_review', :cur,
                :amt, 0, :amt, CAST(:meta AS jsonb), :now, :now
            )
            """
        ),
        {
            "id": invoice_id,
            "tid": str(tenant.id),
            "num": invoice_number,
            "cur": currency,
            "amt": body.amount,
            "meta": __import__("json").dumps({
                "method": body.method,
                "interval": body.interval,
                "reference_note": body.reference_note,
                "source": "manual_request",
            }),
            "now": now,
        },
    )
    await db.commit()

    await write_audit_log(
        db,
        action="billing.manual.requested",
        resource_type="invoice",
        tenant_id=tenant.id,
        actor_id=tenant.id,
        resource_id=invoice_id,
        new_values={"invoice_number": invoice_number, "amount": str(body.amount),
                    "currency": currency, "method": body.method},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "pending_review", "invoice_id": str(invoice_id),
            "invoice_number": invoice_number, "amount": str(body.amount), "currency": currency}


@tenant_router.get("/billing/invoices")
async def list_tenant_invoices(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_id_filter: "str | None" = Query(None, alias="tenant_id"),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    token_data: TokenData = Depends(get_current_user),
):
    """List the tenant's own invoices (manual + provider). Superadmins see all (optional ?tenant_id=...)."""
    if tenant_context.tenant is not None:
        tenant_id = str(tenant_context.tenant.id)
    elif getattr(token_data, "role", None) == "superadmin":
        tenant_id = tenant_id_filter
    else:
        raise HTTPException(status_code=403, detail="Tenant context required")
    rows = (await db.execute(
        sql_text(
            """
            SELECT id, invoice_number, provider, status, currency, amount_due,
                   amount_paid, amount_remaining, paid_at, metadata, created_at
            FROM invoices
            WHERE (CAST(:tid AS text) IS NULL OR tenant_id = CAST(:tid AS uuid))
            ORDER BY created_at DESC LIMIT :limit OFFSET :skip
            """
        ),
        {"tid": tenant_id, "limit": limit, "skip": skip},
    )).mappings().all()
    return [dict(r) for r in rows]


@superadmin_router.get("/billing/manual/pending", dependencies=[Depends(require_module_permission("subscriptions"))])
async def list_pending_manual_payments(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Superadmin: list all invoices awaiting manual-payment approval."""
    rows = (await db.execute(
        sql_text(
            """
            SELECT i.id, i.tenant_id, t.company_name, i.invoice_number, i.status,
                   i.currency, i.amount_due, i.metadata, i.created_at
            FROM invoices i
            LEFT JOIN tenants t ON t.id = i.tenant_id
            WHERE i.status = 'pending_review' AND i.provider = 'bank_transfer'
            ORDER BY i.created_at ASC LIMIT :limit OFFSET :skip
            """
        ),
        {"limit": limit, "skip": skip},
    )).mappings().all()
    return [dict(r) for r in rows]


@superadmin_router.post("/billing/manual/{invoice_id}/approve", dependencies=[Depends(require_module_permission("subscriptions"))])
async def approve_manual_payment(
    invoice_id: UUID,
    request: Request,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Superadmin approves a manual payment: mark invoice paid + activate/extend
    the tenant subscription for the requested interval."""
    inv = (await db.execute(
        sql_text(
            "SELECT id, tenant_id, status, currency, amount_due, metadata "
            "FROM invoices WHERE id = :iid AND provider = 'bank_transfer' LIMIT 1"
        ),
        {"iid": str(invoice_id)},
    )).mappings().first()
    if not inv:
        raise HTTPException(status_code=404, detail="Manual invoice not found")
    if inv["status"] == "paid":
        return {"status": "already_paid", "invoice_id": str(invoice_id)}
    if inv["status"] != "pending_review":
        raise HTTPException(status_code=409, detail=f"Invoice is '{inv['status']}', cannot approve")

    tenant_id = str(inv["tenant_id"])
    meta = inv["metadata"] or {}
    interval = meta.get("interval", "month")
    now = datetime.now(timezone.utc)
    period_days = 365 if interval == "year" else 30
    period_end = now + timedelta(days=period_days)

    # Mark invoice paid.
    await db.execute(
        sql_text(
            "UPDATE invoices SET status = 'paid', amount_paid = amount_due, "
            "amount_remaining = 0, paid_at = :now, updated_at = :now WHERE id = :iid"
        ),
        {"now": now, "iid": str(invoice_id)},
    )

    # Activate / extend subscription (extend from existing end if still active).
    existing = (await db.execute(
        sql_text(
            "SELECT id, current_period_end FROM tenant_subscriptions "
            "WHERE tenant_id = CAST(:tid AS uuid) ORDER BY created_at DESC LIMIT 1"
        ),
        {"tid": tenant_id},
    )).mappings().first()

    if existing:
        base = existing["current_period_end"] if existing["current_period_end"] and existing["current_period_end"] > now else now
        new_end = base + timedelta(days=period_days)
        await db.execute(
            sql_text(
                "UPDATE tenant_subscriptions SET status = 'active', "
                "payment_provider = 'bank_transfer', provider = 'bank_transfer', "
                "current_period_start = :now, current_period_end = :end, updated_at = :now "
                "WHERE id = :sid"
            ),
            {"now": now, "end": new_end, "sid": existing["id"]},
        )
    else:
        await db.execute(
            sql_text(
                """
                INSERT INTO tenant_subscriptions (
                    id, tenant_id, plan_tier, status, provider, payment_provider,
                    quantity, currency, amount, interval, billing_interval,
                    current_period_start, current_period_end, metadata, created_at, updated_at
                ) VALUES (
                    :id, CAST(:tid AS uuid), 'starter', 'active', 'bank_transfer', 'bank_transfer',
                    1, :cur, :amt, :interval, :interval, :now, :end,
                    CAST(:meta AS jsonb), :now, :now
                )
                """
            ),
            {"id": uuid4(), "tid": tenant_id, "cur": inv["currency"], "amt": inv["amount_due"],
             "interval": interval, "now": now, "end": period_end,
             "meta": __import__("json").dumps({"source": "manual_approval", "invoice_id": str(invoice_id)})},
        )
    await db.commit()

    await write_audit_log(
        db,
        action="billing.manual.approved",
        resource_type="invoice",
        tenant_id=inv["tenant_id"],
        actor_id=token_data.sub,
        resource_id=invoice_id,
        new_values={"status": "paid", "interval": interval, "period_end": period_end.isoformat()},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "approved", "invoice_id": str(invoice_id), "subscription": "active",
            "period_end": period_end.isoformat()}


@superadmin_router.post("/billing/manual/{invoice_id}/reject", dependencies=[Depends(require_module_permission("subscriptions"))])
async def reject_manual_payment(
    invoice_id: UUID,
    request: Request,
    reason: Optional[str] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Superadmin rejects a manual payment request (marks invoice void)."""
    inv = (await db.execute(
        sql_text("SELECT id, tenant_id, status FROM invoices WHERE id = :iid AND provider = 'bank_transfer' LIMIT 1"),
        {"iid": str(invoice_id)},
    )).mappings().first()
    if not inv:
        raise HTTPException(status_code=404, detail="Manual invoice not found")
    if inv["status"] not in ("pending_review",):
        raise HTTPException(status_code=409, detail=f"Invoice is '{inv['status']}', cannot reject")

    now = datetime.now(timezone.utc)
    await db.execute(
        sql_text("UPDATE invoices SET status = 'void', updated_at = :now WHERE id = :iid"),
        {"now": now, "iid": str(invoice_id)},
    )
    await db.commit()
    await write_audit_log(
        db,
        action="billing.manual.rejected",
        resource_type="invoice",
        tenant_id=inv["tenant_id"],
        actor_id=token_data.sub,
        resource_id=invoice_id,
        new_values={"status": "void", "reason": reason},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "rejected", "invoice_id": str(invoice_id)}


# =============================================================================
# WEBHOOK ROUTES
# =============================================================================
@webhook_router.post("/paystack")
async def paystack_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Handle Paystack webhook events (charge.success etc.).

    Verifies the X-Paystack-Signature HMAC-SHA512 header against the raw body,
    stores the event idempotently, then reconciles the payment server-side."""
    raw_body = await request.body()
    signature = request.headers.get("x-paystack-signature")
    if not PaystackService.verify_webhook_signature(raw_body, signature):
        raise HTTPException(status_code=401, detail="Invalid Paystack signature")

    import json as _json
    try:
        event = _json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    event_type = event.get("event", "unknown")
    data = event.get("data") or {}
    # Paystack has no top-level event id; use the transaction id/reference.
    event_id = str(data.get("id") or data.get("reference") or uuid4())

    # Idempotent store (unique index on provider+event_id). If already stored,
    # acknowledge without reprocessing.
    exists = await db.execute(
        sql_text("SELECT processed FROM webhook_events WHERE provider = 'paystack' AND event_id = :eid"),
        {"eid": event_id},
    )
    row = exists.first()
    if row is not None:
        return {"received": True, "duplicate": True}

    await db.execute(
        sql_text(
            """
            INSERT INTO webhook_events (id, provider, event_type, event_id, payload, processed, created_at)
            VALUES (:id, 'paystack', :etype, :eid, CAST(:payload AS jsonb), false, :now)
            """
        ),
        {
            "id": uuid4(),
            "etype": event_type,
            "eid": event_id,
            "payload": _json.dumps(event),
            "now": datetime.now(timezone.utc),
        },
    )
    await db.commit()

    # Reconcile in the request (kept simple + verifiable); mark processed.
    try:
        result = await PaystackService.handle_webhook_event(db, event=event)
        await db.execute(
            sql_text(
                "UPDATE webhook_events SET processed = true, processed_at = :now, error = NULL "
                "WHERE provider = 'paystack' AND event_id = :eid"
            ),
            {"now": datetime.now(timezone.utc), "eid": event_id},
        )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - never fail the webhook ack
        logger.warning("paystack webhook processing failed for %s: %s", event_id, exc)
        try:
            await db.execute(
                sql_text(
                    "UPDATE webhook_events SET error = :err WHERE provider = 'paystack' AND event_id = :eid"
                ),
                {"err": str(exc)[:1000], "eid": event_id},
            )
            await db.commit()
        except Exception:  # noqa: BLE001
            await db.rollback()
        result = {"status": "error"}

    return {"received": True, "result": result}


@webhook_router.post("/stripe")
async def stripe_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Handle Stripe webhook events"""
    event = await verify_webhook_signature(request, "stripe")
    
    # Store webhook event for audit
    webhook_event = WebhookEvent(
        payment_provider=PaymentProvider.STRIPE,
        event_type=WebhookEventType(event["type"]),
        provider_event_id=event["id"],
        payload=event,
    )
    db.add(webhook_event)
    await db.commit()
    
    # Process in background
    background_tasks.add_task(BillingService.process_stripe_event, event["id"])
    
    return {"received": True}


@webhook_router.post("/paddle")
async def paddle_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Handle Paddle webhook events"""
    event = await verify_webhook_signature(request, "paddle")
    
    webhook_event = WebhookEvent(
        payment_provider=PaymentProvider.PADDLE,
        event_type=WebhookEventType(event["event_type"]),
        provider_event_id=event["event_id"],
        payload=event,
    )
    db.add(webhook_event)
    await db.commit()
    
    background_tasks.add_task(BillingService.process_paddle_event, event["event_id"])
    
    return {"received": True}


@webhook_router.post("/generic")
async def generic_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    api_key: str = Depends(verify_api_key),
    db: AsyncSession = Depends(get_db),
):
    """Generic webhook for custom payment providers"""
    body = await request.json()
    
    webhook_event = WebhookEvent(
        payment_provider=PaymentProvider.MANUAL,
        event_type=WebhookEventType(body.get("event_type", "custom")),
        provider_event_id=body.get("event_id", str(uuid4())),
        payload=body,
    )
    db.add(webhook_event)
    await db.commit()
    
    background_tasks.add_task(BillingService.process_generic_event, webhook_event.id)
    
    return {"received": True}


# =============================================================================
# CAPTIVE PORTAL ROUTES (Public - no auth required)
# =============================================================================
@portal_router.get("/login")
async def portal_login_page(
    request: Request,
    nasid: Optional[str] = None,
    mac: Optional[str] = None,
    ssid: Optional[str] = None,
    redirect: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Serve captive portal login page using the live production NAS/location schema."""
    portal_settings = {
        "theme": "default",
        "brand_name": "Hotspot WiFi",
        "headline": "Connect to WiFi",
        "subheadline": "Enter your voucher or account credentials to continue",
        "logo_url": None,
        "background_url": None,
        "primary_color": "#2563eb",
        "accent_color": "#0f172a",
        "button_text": "Connect",
        "terms_url": None,
        "privacy_url": None,
        "custom_css": "",
        "supported_languages": ["en"],
        "default_language": "en",
        "show_social_login": False,
        "social_providers": [],
        "show_signup_form": False,
        "show_survey": False,
        "survey_title": "How was your visit?",
        "survey_enabled": False,
        "footer_text": "Powered by Hotspot Platform",
    }
    location_name = None
    tenant_name = None

    if nasid:
        sql = sql_text(
            """
            SELECT n.id AS nas_id, n.name AS nas_name, n.location AS location_id,
                   t.company_name AS tenant_company_name,
                   l.name AS location_name,
                   l.portal_settings AS portal_settings
            FROM nas n
            LEFT JOIN tenants t ON t.id = n.tenant_id
            LEFT JOIN locations l ON CAST(l.id AS text) = n.location
            WHERE CAST(n.id AS text) = :nasid
            LIMIT 1
            """
        )
        result = await db.execute(sql, {"nasid": nasid})
        row = result.mappings().first()
        if row:
            if row.get("portal_settings"):
                portal_settings.update(row["portal_settings"])
            location_name = row.get("location_name")
            tenant_name = row.get("tenant_company_name")
            if tenant_name and not portal_settings.get("brand_name"):
                portal_settings["brand_name"] = tenant_name

    return templates.TemplateResponse("portal/login.html", {
        "request": request,
        "nasid": nasid,
        "mac": mac,
        "ssid": ssid,
        "redirect": redirect,
        "portal": portal_settings,
        "theme": portal_settings.get("theme", "default"),
        "location_name": location_name,
        "tenant_name": tenant_name,
    })


async def _resolve_portal_nas(db: AsyncSession, request: Request, nasid: Optional[str]):
    """Resolve the NAS row (live `nas` schema) by explicit nasid, then by the
    caller IP. Returns a mapping row or None."""
    # 1) explicit nasid (UUID id or name)
    if nasid:
        row = (await db.execute(
            sql_text(
                "SELECT id, tenant_id, name FROM nas "
                "WHERE (CAST(id AS text) = :nid OR name = :nid) AND deleted_at IS NULL LIMIT 1"
            ),
            {"nid": str(nasid)},
        )).mappings().first()
        if row:
            return row
    # 2) by client IP
    client_ip = request.client.host if request and request.client else None
    if client_ip:
        row = (await db.execute(
            sql_text(
                "SELECT id, tenant_id, name FROM nas "
                "WHERE ip_address = :ip AND deleted_at IS NULL LIMIT 1"
            ),
            {"ip": client_ip},
        )).mappings().first()
        if row:
            return row
    return None


@portal_router.post("/login")
async def portal_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(""),
    nasid: Optional[str] = Form(None),
    mac: Optional[str] = Form(None),
    redirect: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """Process captive portal login (voucher or username/password).

    Uses raw SQL against the live production schema and provisions RADIUS
    authorization rows (radcheck + radreply) from the voucher's package so the
    NAS enforces bandwidth / session / quota limits natively. A best-effort
    MikroTik CoA is also attempted for immediate authorization."""
    nas = await _resolve_portal_nas(db, request, nasid)
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")

    tenant_id = str(nas["tenant_id"])
    now = datetime.now(timezone.utc)

    # --- Voucher path (username field carries the voucher code) ---
    voucher = (await db.execute(
        sql_text(
            """
            SELECT v.id, v.package_id, v.code, v.status, v.expires_at
            FROM vouchers v
            WHERE v.tenant_id = CAST(:tid AS uuid)
              AND v.code = :code
              AND v.status = 'unused'
              AND v.deleted_at IS NULL
              AND (v.expires_at IS NULL OR v.expires_at > :now)
            LIMIT 1
            """
        ),
        {"tid": tenant_id, "code": username, "now": now},
    )).mappings().first()

    if voucher:
        # Load the package for RADIUS attributes.
        package = None
        if voucher["package_id"]:
            package = (await db.execute(
                sql_text(
                    """
                    SELECT id, name, download_speed, upload_speed, session_timeout,
                           idle_timeout, simultaneous_devices, data_limit, uptime_limit,
                           mikrotik_rate_limit, radius_attributes
                    FROM hotspot_packages
                    WHERE id = :pid AND deleted_at IS NULL LIMIT 1
                    """
                ),
                {"pid": voucher["package_id"]},
            )).mappings().first()

        # Compute expiry from package uptime_limit (seconds) if present.
        expires_at = None
        if package and package.get("uptime_limit"):
            expires_at = now + timedelta(seconds=int(package["uptime_limit"]))

        # Mark voucher used.
        await db.execute(
            sql_text(
                """
                UPDATE vouchers
                SET status = 'used', used_by_mac = :mac, used_by_username = :code,
                    used_at = :now, session_start = :now,
                    expires_at = COALESCE(:expires, expires_at), updated_at = :now
                WHERE id = :vid
                """
            ),
            {"mac": mac, "code": voucher["code"], "now": now,
             "expires": expires_at, "vid": voucher["id"]},
        )
        await db.commit()

        # Provision RADIUS credentials (voucher code = username, password = code).
        prov = await provision_radius_user(
            db,
            tenant_id=tenant_id,
            username=voucher["code"],
            password=voucher["code"],
            package=dict(package) if package else {},
        )

        # Best-effort immediate authorization via MikroTik CoA (non-fatal).
        try:
            await MikroTikService.send_coa_authorize(dict(nas), {"username": voucher["code"]})
        except Exception as exc:  # noqa: BLE001
            logger.info("portal voucher CoA skipped/failed (non-fatal): %s", exc)

        # Audit.
        await write_audit_log(
            db,
            action="portal.voucher.redeemed",
            resource_type="voucher",
            tenant_id=tenant_id,
            resource_id=voucher["id"],
            new_values={"code": voucher["code"], "mac": mac,
                        "radius_attributes": prov["attribute_count"]},
            ip_address=request.client.host if request else None,
            user_agent=request.headers.get("user-agent") if request else None,
        )

        if redirect:
            return RedirectResponse(url=redirect, status_code=302)
        return {"status": "authorized", "method": "voucher",
                "username": voucher["code"], "radius": prov}

    # --- Username / password path (radcheck-backed accounts) ---
    rc = (await db.execute(
        sql_text(
            """
            SELECT value FROM radcheck
            WHERE tenant_id = CAST(:tid AS uuid) AND username = :u
              AND attribute = 'Cleartext-Password'
            LIMIT 1
            """
        ),
        {"tid": tenant_id, "u": username},
    )).mappings().first()

    if rc and password and rc["value"] == password:
        await write_audit_log(
            db,
            action="portal.user.login",
            resource_type="radius_user",
            tenant_id=tenant_id,
            new_values={"username": username, "mac": mac},
            ip_address=request.client.host if request else None,
            user_agent=request.headers.get("user-agent") if request else None,
        )
        try:
            await MikroTikService.send_coa_authorize(dict(nas), {"username": username})
        except Exception as exc:  # noqa: BLE001
            logger.info("portal user CoA skipped/failed (non-fatal): %s", exc)
        if redirect:
            return RedirectResponse(url=redirect, status_code=302)
        return {"status": "authorized", "method": "account", "username": username}

    raise HTTPException(status_code=401, detail="Invalid credentials")


@portal_router.get("/logout")
async def portal_logout(
    request: Request,
    nasid: Optional[str] = None,
    session_id: Optional[str] = None,
):
    """Captive portal logout page"""
    # Send CoA disconnect
    return templates.TemplateResponse("portal/logout.html", {"request": request})


@portal_router.get("/status")
async def portal_status(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Check session status (for keep-alive)"""
    # Validate session token
    return {"status": "active", "time_remaining": 3600}


class PortalSurveyRequest(BaseModel):
    nasid: Optional[str] = None
    rating: Optional[int] = None       # 1..5
    nps_score: Optional[int] = None    # 0..10
    answers: Optional[dict] = None
    guest_email: Optional[EmailStr] = None
    guest_mac: Optional[str] = None
    session_ref: Optional[str] = None


@portal_router.post("/survey")
async def portal_survey_submit(
    body: PortalSurveyRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Persist a captive-portal guest survey / NPS submission (B4).

    Public endpoint. Resolves the tenant + location from the NAS so the row is
    correctly tenant-scoped, then writes under the RLS policy."""
    nas = await _resolve_portal_nas(db, request, body.nasid)
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")
    tenant_id = str(nas["tenant_id"])

    # Basic range validation (defensive; keep guests from poisoning aggregates).
    rating = body.rating if (body.rating is None or 1 <= body.rating <= 5) else None
    nps = body.nps_score if (body.nps_score is None or 0 <= body.nps_score <= 10) else None
    if rating is None and nps is None and not body.answers:
        raise HTTPException(status_code=422, detail="Provide at least a rating, nps_score, or answers.")

    # Resolve the location bound to this NAS (if any).
    loc = (await db.execute(
        sql_text("SELECT location FROM nas WHERE id = :nid"),
        {"nid": nas["id"]},
    )).mappings().first()
    location_id = loc["location"] if loc and loc.get("location") else None

    # RLS + insert.
    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    survey_id = uuid4()
    await db.execute(
        sql_text(
            """
            INSERT INTO survey_responses (
                id, tenant_id, location_id, nas_id, session_ref, rating, nps_score,
                answers, guest_email, guest_mac, created_at
            ) VALUES (
                :id, CAST(:tid AS uuid), CAST(:loc AS uuid), CAST(:nas AS uuid), :sref,
                :rating, :nps, CAST(:answers AS jsonb), :email, :mac, now()
            )
            """
        ),
        {
            "id": survey_id,
            "tid": tenant_id,
            "loc": str(location_id) if location_id else None,
            "nas": str(nas["id"]),
            "sref": body.session_ref,
            "rating": rating,
            "nps": nps,
            "answers": __import__("json").dumps(body.answers or {}),
            "email": str(body.guest_email) if body.guest_email else None,
            "mac": body.guest_mac,
        },
    )
    await db.commit()
    return {"status": "recorded", "id": str(survey_id)}


# =============================================================================
# PORTAL SELF-SERVICE PURCHASE (B2) — guest buys a package, pays via Paystack,
# a voucher is auto-issued + RADIUS-provisioned on verification.
# =============================================================================
@portal_router.get("/packages")
async def portal_list_packages(
    nasid: Optional[str] = None,
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Public: list purchasable packages for the tenant behind this NAS."""
    nas = await _resolve_portal_nas(db, request, nasid)
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")
    rows = (await db.execute(
        sql_text(
            """
            SELECT id, name, description, price, currency, download_speed, upload_speed,
                   session_timeout, data_limit, uptime_limit, simultaneous_devices
            FROM hotspot_packages
            WHERE tenant_id = CAST(:tid AS uuid) AND is_active = true
              AND is_public = true AND deleted_at IS NULL
            ORDER BY sort_order ASC, price ASC
            """
        ),
        {"tid": str(nas["tenant_id"])},
    )).mappings().all()
    return {"packages": [dict(r) for r in rows]}


class PortalPurchaseRequest(BaseModel):
    package_id: UUID
    email: EmailStr
    nasid: Optional[str] = None
    callback_url: Optional[str] = None


@portal_router.post("/purchase/initialize")
async def portal_purchase_initialize(
    body: PortalPurchaseRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Public: initialize a Paystack payment for a package. Returns the hosted
    authorization_url. The package + tenant + nas are embedded in metadata so
    verification can auto-issue the voucher."""
    if not PaystackService.is_configured():
        raise HTTPException(status_code=503, detail="Online purchase is not available (payment provider not configured).")
    nas = await _resolve_portal_nas(db, request, body.nasid)
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")

    pkg = (await db.execute(
        sql_text(
            """
            SELECT id, name, price, currency FROM hotspot_packages
            WHERE id = :pid AND tenant_id = CAST(:tid AS uuid)
              AND is_active = true AND is_public = true AND deleted_at IS NULL LIMIT 1
            """
        ),
        {"pid": str(body.package_id), "tid": str(nas["tenant_id"])},
    )).mappings().first()
    if not pkg:
        raise HTTPException(status_code=404, detail="Package not available for purchase")
    if not pkg["price"] or Decimal(pkg["price"]) <= 0:
        raise HTTPException(status_code=400, detail="This package is free / not purchasable online")

    metadata = {
        "purpose": "portal_package_purchase",
        "tenant_id": str(nas["tenant_id"]),
        "nas_id": str(nas["id"]),
        "package_id": str(pkg["id"]),
        "package_name": pkg["name"],
    }
    try:
        result = await PaystackService.initialize_transaction(
            email=str(body.email),
            amount_major=Decimal(pkg["price"]),
            currency=pkg["currency"],
            metadata=metadata,
            callback_url=body.callback_url,
        )
    except PaystackError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {**result, "package": {"id": str(pkg["id"]), "name": pkg["name"],
                                  "price": str(pkg["price"]), "currency": pkg["currency"]}}


@portal_router.get("/purchase/verify/{reference}")
async def portal_purchase_verify(
    reference: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Public: verify a portal package purchase. On success, auto-issue a
    voucher for the purchased package and provision RADIUS credentials so the
    guest can log in immediately. Idempotent on the payment reference."""
    if not PaystackService.is_configured():
        raise HTTPException(status_code=503, detail="Payment provider not configured.")
    try:
        verified = await PaystackService.verify_transaction(reference)
    except PaystackError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if verified.get("status") != "success":
        return {"status": verified.get("status", "unknown"), "reference": reference, "issued": False}

    meta = verified.get("metadata") or {}
    if meta.get("purpose") != "portal_package_purchase":
        raise HTTPException(status_code=400, detail="Reference is not a portal package purchase")

    tenant_id = str(meta["tenant_id"])
    package_id = meta["package_id"]

    # Idempotency: if a voucher already carries this reference, return it.
    existing = (await db.execute(
        sql_text(
            "SELECT code FROM vouchers WHERE tenant_id = CAST(:tid AS uuid) "
            "AND notes = :ref AND deleted_at IS NULL LIMIT 1"
        ),
        {"tid": tenant_id, "ref": f"paystack:{reference}"},
    )).mappings().first()
    if existing:
        return {"status": "success", "reference": reference, "issued": True,
                "voucher_code": existing["code"], "duplicate": True}

    package = (await db.execute(
        sql_text(
            """
            SELECT id, name, download_speed, upload_speed, session_timeout, idle_timeout,
                   simultaneous_devices, data_limit, uptime_limit, mikrotik_rate_limit, radius_attributes
            FROM hotspot_packages WHERE id = :pid AND deleted_at IS NULL LIMIT 1
            """
        ),
        {"pid": package_id},
    )).mappings().first()
    if not package:
        raise HTTPException(status_code=404, detail="Purchased package no longer exists")

    # Issue a fresh voucher code.
    import secrets as _secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = "".join(_secrets.choice(alphabet) for _ in range(10))
    voucher_id = uuid4()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=int(package["uptime_limit"])) if package.get("uptime_limit") else None

    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await db.execute(
        sql_text(
            """
            INSERT INTO vouchers (
                id, tenant_id, package_id, code, status, expires_at, notes, created_at, updated_at
            ) VALUES (
                :id, CAST(:tid AS uuid), :pid, :code, 'unused', :expires, :notes, :now, :now
            )
            """
        ),
        {"id": voucher_id, "tid": tenant_id, "pid": package_id, "code": code,
         "expires": expires_at, "notes": f"paystack:{reference}", "now": now},
    )
    await db.commit()

    # Pre-provision RADIUS so the code works instantly.
    prov = await provision_radius_user(
        db, tenant_id=tenant_id, username=code, password=code, package=dict(package),
    )

    await write_audit_log(
        db,
        action="portal.purchase.completed",
        resource_type="voucher",
        tenant_id=tenant_id,
        resource_id=voucher_id,
        new_values={"reference": reference, "package": package["name"],
                    "voucher_code": code, "radius_attributes": prov["attribute_count"]},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "success", "reference": reference, "issued": True,
            "voucher_code": code, "package": package["name"],
            "expires_at": expires_at.isoformat() if expires_at else None}


# =============================================================================
# GUEST OFFLINE PAYMENTS WITH TENANT-ADMIN APPROVAL (portal -> hotspot owner)
# =============================================================================
class PortalOfflineRequest(BaseModel):
    package_id: UUID
    nasid: Optional[str] = None
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    method: str = "bank_transfer"        # bank_transfer | cash | pos | other
    reference_note: Optional[str] = None  # payer narration / bank ref


@portal_router.post("/purchase/offline-request")
async def portal_offline_request(
    body: PortalOfflineRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Guest submits an offline (bank transfer / cash / POS) purchase intent for a
    WiFi package. Creates a `pending_review` invoice owned by the hotspot's
    tenant. The HOTSPOT OWNER (tenant admin) reviews & approves: approval issues
    the voucher + RADIUS credentials, same fulfillment path as online purchase."""
    if body.method not in ("bank_transfer", "cash", "pos", "other"):
        raise HTTPException(status_code=422, detail="Invalid payment method")
    nas = await _resolve_portal_nas(db, request, body.nasid)
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")
    tenant_id = str(nas["tenant_id"])

    pkg = (await db.execute(
        sql_text(
            "SELECT id, name, price, currency FROM hotspot_packages "
            "WHERE id = CAST(:pid AS uuid) AND tenant_id = CAST(:tid AS uuid) "
            "AND is_active = true AND is_public = true AND deleted_at IS NULL LIMIT 1"
        ),
        {"pid": str(body.package_id), "tid": tenant_id},
    )).mappings().first()
    if not pkg:
        raise HTTPException(status_code=404, detail="Package not available for purchase")
    if not pkg["price"] or Decimal(pkg["price"]) <= 0:
        raise HTTPException(status_code=400, detail="This package is free / not purchasable online")

    invoice_id = uuid4()
    invoice_number = _gen_invoice_number()
    now = datetime.now(timezone.utc)
    metadata = {
        "purpose": "portal_offline_purchase",
        "method": body.method,
        "reference_note": body.reference_note,
        "package_id": str(pkg["id"]),
        "package_name": pkg["name"],
        "nas_id": str(nas["id"]),
        "guest": {"email": str(body.email) if body.email else None,
                   "full_name": body.full_name, "phone": body.phone},
        "source": "portal_offline_request",
    }
    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await db.execute(
        sql_text(
            """
            INSERT INTO invoices (
                id, tenant_id, provider, invoice_number, status, currency,
                amount_due, amount_paid, amount_remaining, metadata, created_at, updated_at
            ) VALUES (
                :id, CAST(:tid AS uuid), 'bank_transfer', :num, 'pending_review', :cur,
                :amt, 0, :amt, CAST(:meta AS jsonb), :now, :now
            )
            """
        ),
        {"id": invoice_id, "tid": tenant_id, "num": invoice_number,
         "cur": pkg["currency"], "amt": Decimal(pkg["price"]),
         "meta": __import__("json").dumps(metadata), "now": now},
    )
    await db.commit()
    await write_audit_log(
        db,
        action="portal.offline.requested",
        resource_type="invoice",
        tenant_id=tenant_id,
        actor_id=tenant_id,
        resource_id=invoice_id,
        new_values={"invoice_number": invoice_number, "package": pkg["name"],
                    "amount": str(pkg["price"]), "method": body.method},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "pending_review", "invoice_id": str(invoice_id),
            "invoice_number": invoice_number, "package": pkg["name"],
            "amount": str(pkg["price"]), "currency": pkg["currency"],
            "method": body.method,
            "message": "Complete the payment, then show this reference to the hotspot operator for activation."}


def _portal_price_label(price, currency):
    """Short, readable price for the guest page, e.g. "NGN 1,250.50" or "NGN 500"."""
    from decimal import Decimal
    try:
        value = Decimal(str(price))
    except Exception:
        return "%s %s" % (currency, price)
    whole = value == value.to_integral_value()
    shown = "{:,.0f}".format(value) if whole else "{:,.2f}".format(value)
    return ("%s %s" % (currency, shown)).strip()


def _portal_package_meta(row):
    """Human description of a package's limits: time and/or data, e.g. "1 hour - 500 MB"."""
    parts = []
    try:
        seconds = int(row.get("session_timeout") or 0)
    except Exception:
        seconds = 0
    if seconds >= 86400 and seconds % 86400 == 0:
        parts.append("%d day%s" % (seconds // 86400, "" if seconds // 86400 == 1 else "s"))
    elif seconds >= 3600 and seconds % 3600 == 0:
        parts.append("%d hour%s" % (seconds // 3600, "" if seconds // 3600 == 1 else "s"))
    elif seconds:
        parts.append("%d minute%s" % (max(1, seconds // 60), ""))
    try:
        limit = int(row.get("data_limit") or 0)
    except Exception:
        limit = 0
    if limit:
        gb = limit / float(1024 ** 3)
        if gb >= 1:
            parts.append("%s GB" % ("%g" % gb))
        else:
            parts.append("%d MB" % (limit // (1024 ** 2)))
    return " \u00b7 ".join(parts)


@portal_router.get("/buy")
async def portal_buy_page(
    request: Request,
    nasid: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Public guest purchase page: choose a plan, pay online or request an offline payment."""
    portal_settings = {
        "brand_name": "WiFi",
        "logo_url": None,
        "primary_color": "#2563eb",
        "accent_color": "#0f172a",
        "footer_text": "Powered by Hotspot Platform",
        "terms_url": None,
        "privacy_url": None,
        "custom_css": "",
    }
    location_name = None
    tenant_name = None
    row = None
    if nasid:
        result = await db.execute(sql_text(
            """
            SELECT n.id AS nas_id, n.name AS nas_name, n.location AS location_id,
                   n.tenant_id AS tenant_id,
                   t.company_name AS tenant_company_name,
                   l.name AS location_name,
                   l.portal_settings AS portal_settings
            FROM nas n
            LEFT JOIN tenants t ON t.id = n.tenant_id
            LEFT JOIN locations l ON CAST(l.id AS text) = n.location
            WHERE CAST(n.id AS text) = :nasid
            LIMIT 1
            """
        ), {"nasid": nasid})
        row = result.mappings().first()
        if row:
            if row.get("portal_settings"):
                portal_settings.update(row["portal_settings"])
            location_name = row.get("location_name")
            tenant_name = row.get("tenant_company_name")
            if tenant_name and portal_settings.get("brand_name") in (None, "", "WiFi", "Hotspot WiFi"):
                portal_settings["brand_name"] = tenant_name
    packages = []
    if row:
        rows = (await db.execute(sql_text(
            """
            SELECT id, name, price, currency, session_timeout, data_limit
            FROM hotspot_packages
            WHERE tenant_id = CAST(:tid AS uuid) AND is_active = true
              AND is_public = true AND deleted_at IS NULL
              AND price IS NOT NULL AND price > 0
            ORDER BY sort_order ASC, price ASC
            """
        ), {"tid": str(row["tenant_id"])})).mappings().all()
        packages = [{
            "id": str(r["id"]),
            "name": r["name"],
            "price_label": _portal_price_label(r["price"], r["currency"]),
            "meta": _portal_package_meta(r),
        } for r in rows]
    page_title = "%s - Buy WiFi access" % (portal_settings.get("brand_name") or "WiFi")
    return templates.TemplateResponse("portal/buy.html", {
        "request": request,
        "nasid": nasid,
        "portal": portal_settings,
        "location_name": location_name,
        "tenant_name": tenant_name,
        "packages": packages,
        "online_enabled": bool(PaystackService.is_configured()),
        "page_title": page_title,
    })

async def _fulfill_portal_offline_purchase(db, *, invoice, request):
    """Shared fulfillment for an approved portal offline purchase: issue voucher,
    pre-provision RADIUS. Caller has verified status == pending_review."""
    meta = invoice["metadata"] or {}
    tenant_id = str(invoice["tenant_id"])
    package_id = meta.get("package_id")
    guest = meta.get("guest") or {}
    now = datetime.now(timezone.utc)

    package = (await db.execute(
        sql_text(
            "SELECT id, name, download_speed, upload_speed, session_timeout, idle_timeout, "
            "simultaneous_devices, data_limit, uptime_limit, mikrotik_rate_limit, radius_attributes "
            "FROM hotspot_packages WHERE id = CAST(:pid AS uuid) AND deleted_at IS NULL LIMIT 1"
        ),
        {"pid": package_id},
    )).mappings().first()
    if not package:
        raise HTTPException(status_code=404, detail="Purchased package no longer exists")

    # Idempotency: voucher already issued for this invoice?
    existing = (await db.execute(
        sql_text(
            "SELECT code FROM vouchers WHERE tenant_id = CAST(:tid AS uuid) "
            "AND notes = :ref AND deleted_at IS NULL LIMIT 1"
        ),
        {"tid": tenant_id, "ref": "offline:" + str(invoice["id"])},
    )).mappings().first()
    if existing:
        return {"invoice_id": str(invoice["id"]), "duplicate": True,
                "voucher_code": existing["code"], "package": package["name"]}

    import secrets as _secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = "".join(_secrets.choice(alphabet) for _ in range(10))
    voucher_id = uuid4()
    expires_at = now + timedelta(seconds=int(package["uptime_limit"])) if package.get("uptime_limit") else None

    await db.execute(
        sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await db.execute(
        sql_text(
            """
            INSERT INTO vouchers (
                id, tenant_id, package_id, code, status, expires_at, notes, created_at, updated_at
            ) VALUES (
                :id, CAST(:tid AS uuid), :pid, :code, 'unused', :expires, :notes, :now, :now
            )
            """
        ),
        {"id": voucher_id, "tid": tenant_id, "pid": package_id, "code": code,
         "expires": expires_at, "notes": "offline:" + str(invoice["id"]), "now": now},
    )
    await db.commit()

    prov = await provision_radius_user(
        db, tenant_id=tenant_id, username=code, password=code, package=dict(package),
    )

    await write_audit_log(
        db,
        action="portal.offline.approved",
        resource_type="voucher",
        tenant_id=tenant_id,
        resource_id=voucher_id,
        new_values={"invoice_id": str(invoice["id"]), "package": package["name"],
                    "voucher_code": code, "radius_attributes": prov["attribute_count"]},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    guest_email = (guest or {}).get("email")
    return {"invoice_id": str(invoice["id"]), "duplicate": False,
            "voucher_code": code, "package": package["name"],
            "guest_email": guest_email,
            "expires_at": expires_at.isoformat() if expires_at else None}


@tenant_router.get("/portal/purchases/offline/pending")
async def tenant_pending_offline_purchases(
    token_data: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hotspot owner lists pending offline purchase requests from guests."""
    if token_data.tenant_id is None:
        tid_clause = ""
        params = {"limit": 200}
    else:
        tid_clause = "AND i.tenant_id = CAST(:tid AS uuid)"
        params = {"tid": token_data.tenant_id, "limit": 200}
    rows = (await db.execute(
        sql_text(
            "SELECT i.id, i.tenant_id, t.company_name, i.invoice_number, i.currency, i.amount_due, "
            "i.metadata, i.created_at, i.due_date "
            "FROM invoices i LEFT JOIN tenants t ON t.id = i.tenant_id "
            "WHERE i.provider = 'bank_transfer' AND i.status = 'pending_review' "
            "AND i.metadata->>'purpose' = 'portal_offline_purchase' " + tid_clause +
            " ORDER BY i.created_at ASC LIMIT :limit"
        ),
        params,
    )).mappings().all()
    return [dict(r) for r in rows]


@tenant_router.post("/portal/purchases/offline/{invoice_id}/approve")
async def tenant_approve_offline_purchase(
    invoice_id: UUID,
    request: Request,
    token_data: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hotspot owner approves a guest's offline payment: invoice paid, voucher
    issued (+ RADIUS pre-provisioned) so the guest can connect immediately."""
    if token_data.role not in ("tenant_admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Tenant admin access required")
    inv = (await db.execute(
        sql_text(
            "SELECT id, tenant_id, status, currency, amount_due, metadata "
            "FROM invoices WHERE id = :iid AND provider = 'bank_transfer' "
            "AND metadata->>'purpose' = 'portal_offline_purchase' LIMIT 1"
        ),
        {"iid": str(invoice_id)},
    )).mappings().first()
    if not inv:
        raise HTTPException(status_code=404, detail="Offline purchase request not found")
    if token_data.tenant_id and str(inv["tenant_id"]) != token_data.tenant_id:
        raise HTTPException(status_code=403, detail="Not your tenant's purchase request")
    if inv["status"] == "paid":
        raise HTTPException(status_code=409, detail="Already approved")
    if inv["status"] != "pending_review":
        raise HTTPException(status_code=409, detail="Invoice is '{}', cannot approve".format(inv["status"]))

    now = datetime.now(timezone.utc)
    await db.execute(
        sql_text(
            "UPDATE invoices SET status = 'paid', amount_paid = amount_due, "
            "amount_remaining = 0, paid_at = :now, updated_at = :now WHERE id = :iid"
        ),
        {"now": now, "iid": str(invoice_id)},
    )
    await db.commit()

    result = await _fulfill_portal_offline_purchase(db, invoice=inv, request=request)
    return {"status": "approved", "invoice_id": str(invoice_id),
            "currency": inv["currency"], "amount": str(inv["amount_due"]), **result}


@tenant_router.post("/portal/purchases/offline/{invoice_id}/reject")
async def tenant_reject_offline_purchase(
    invoice_id: UUID,
    request: Request,
    reason: Optional[str] = None,
    token_data: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hotspot owner rejects a guest's offline payment request (invoice voided)."""
    if token_data.role not in ("tenant_admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Tenant admin access required")
    inv = (await db.execute(
        sql_text(
            "SELECT id, tenant_id, status FROM invoices WHERE id = :iid "
            "AND provider = 'bank_transfer' AND metadata->>'purpose' = 'portal_offline_purchase' LIMIT 1"
        ),
        {"iid": str(invoice_id)},
    )).mappings().first()
    if not inv:
        raise HTTPException(status_code=404, detail="Offline purchase request not found")
    if token_data.tenant_id and str(inv["tenant_id"]) != token_data.tenant_id:
        raise HTTPException(status_code=403, detail="Not your tenant's purchase request")
    if inv["status"] != "pending_review":
        raise HTTPException(status_code=409, detail="Invoice is '{0}', cannot reject".format(inv["status"]))

    now = datetime.now(timezone.utc)
    updated = (await db.execute(
        sql_text(
            "UPDATE invoices SET status = 'void', updated_at = :now "
            "WHERE id = :iid AND status = 'pending_review' RETURNING id"
        ),
        {"now": now, "iid": str(invoice_id)},
    )).first()
    if not updated:
        raise HTTPException(status_code=409, detail="Invoice already processed")

    meta = (await db.execute(
        sql_text("SELECT metadata FROM invoices WHERE id = :iid"), {"iid": str(invoice_id)}
    )).scalar() or {}
    await db.commit()
    await write_audit_log(
        db,
        action="portal.offline.rejected",
        resource_type="invoice",
        tenant_id=inv["tenant_id"],
        actor_id=token_data.sub,
        resource_id=invoice_id,
        new_values={"reason": reason, "package": (meta or {}).get("package_name", "")},
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    return {"status": "rejected", "invoice_id": str(invoice_id)}


# =============================================================================
# PUBLIC ROUTES
# =============================================================================
@public_router.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


@public_router.get("/health/db")
async def health_check_db(db: AsyncSession = Depends(get_db)):
    """Database health check"""
    try:
        await db.execute(select(1))
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {e}")


@public_router.get("/health/redis")
async def health_check_redis(request: Request):
    """Redis health check"""
    try:
        await request.app.state.redis.ping()
        return {"status": "healthy", "redis": "connected"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {e}")


@public_router.post("/auth/login", response_model=TokenResponse)
async def login(
    login_data: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate admin user and return JWT tokens."""
    result = await db.execute(
        select(AdminUser).where(AdminUser.email == login_data.email)
    )
    admin = result.scalar_one_or_none()

    if not admin or not verify_password(login_data.password, admin.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not admin.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    # Update last login
    admin.last_login_at = datetime.now(timezone.utc)

    # Snapshot admin fields into plain locals BEFORE any commit so later
    # attribute access can't trigger an expired-instance lazy reload
    # (MissingGreenlet) in the async context.
    admin_id = admin.id
    admin_email = admin.email
    admin_full_name = admin.full_name
    admin_role = admin.role.value
    admin_tenant_id = admin.tenant_id
    admin_permissions = admin.permissions or []

    await db.commit()

    # Audit log: successful login (audit_user_login commits internally)
    _actor_type = ActorType.SUPERADMIN if admin_role == "superadmin" else ActorType.TENANT_ADMIN
    await audit_user_login(
        db,
        user_id=admin_id,
        tenant_id=admin_tenant_id,
        actor_type=_actor_type,
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )

    # Build token payload
    token_data = {
        "sub": str(admin_id),
        "tenant_id": str(admin_tenant_id) if admin_tenant_id else None,
        "email": admin_email,
        "role": admin_role,
        "permissions": admin_permissions,
    }
    access_token = create_access_token(token_data)
    refresh_token_val = create_refresh_token(token_data)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token_val,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user={
            "id": str(admin_id),
            "email": admin_email,
            "full_name": admin_full_name,
            "role": admin_role,
            "permissions": admin_permissions,
            "tenant_id": str(admin_tenant_id) if admin_tenant_id else None,
        },
    )


class RefreshRequest(BaseModel):
    refresh_token: str


@public_router.post("/auth/refresh", response_model=TokenResponse)
async def auth_refresh(body: RefreshRequest):
    """Issue a fresh access+refresh token pair from a valid refresh token.

    The admin SPA calls this on 401; without it a session expired mid-use can
    never be renewed and the UI dead-ends."""
    from app.core.config import settings as _settings

    try:
        payload = decode_token(body.refresh_token)
        if payload.type != 'refresh':
            raise HTTPException(status_code=401, detail='Invalid token type')
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token')
    token_data = {
        "sub": payload.sub, "tenant_id": payload.tenant_id, "email": payload.email,
        "role": payload.role, "permissions": payload.permissions,
    }
    new_access = create_access_token(token_data)
    new_refresh = create_refresh_token(token_data)
    return TokenResponse(
        access_token=new_access,
        refresh_token=new_refresh,
        token_type="bearer",
        expires_in=_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user={
            "id": payload.sub,
            "email": payload.email,
            "role": payload.role,
            "permissions": payload.permissions or [],
            "tenant_id": payload.tenant_id,
        },
    )


# =============================================================================
# PUBLIC SIGNUP — self-service tenant registration with trial
# =============================================================================
class PublicTenantSignup(BaseModel):
    """Request body for self-service tenant signup."""
    email: EmailStr
    company_name: str = Field(..., min_length=1, max_length=255)
    contact_name: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    city: Optional[str] = Field(None, max_length=100)
    state_province: Optional[str] = Field(None, max_length=100)
    country: str = Field(default="NG", min_length=2, max_length=2)
    timezone: str = Field(default="Africa/Lagos")
    locale: str = Field(default="en", min_length=2, max_length=10)
    admin_full_name: Optional[str] = Field(None, max_length=255)
    admin_password: str = Field(..., min_length=10, max_length=255)
    trial_days: int = Field(default=14, ge=1, le=90)


class PublicSignupResponse(BaseModel):
    """Response after successful self-service signup."""
    tenant_id: UUID
    admin_email: EmailStr
    trial_days: int
    trial_ends_at: datetime
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


@public_router.post("/signup", response_model=PublicSignupResponse, status_code=status.HTTP_201_CREATED)
async def public_signup(
    signup_data: PublicTenantSignup,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Self-service tenant registration.
    Creates tenant + trial subscription + tenant admin login in one atomic transaction.
    Returns JWT tokens so the new tenant is logged in immediately.
    """
    # Check email uniqueness
    existing = await db.execute(
        sql_text("SELECT id FROM tenants WHERE email = :email"),
        {"email": signup_data.email}
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    now = datetime.now(timezone.utc)
    trial_end = now + timedelta(days=signup_data.trial_days)

    # Pick the first active plan (lowest sort_order) as default starter
    plan_result = await db.execute(
        select(SaasPlan).where(SaasPlan.is_active == True).order_by(SaasPlan.sort_order.asc())
    )
    chosen_plan = plan_result.scalars().first()
    if not chosen_plan:
        raise HTTPException(status_code=503, detail="No active plans configured — contact platform operator")

    tier = (
        chosen_plan.tier.value if hasattr(chosen_plan.tier, 'value')
        else str(getattr(chosen_plan, 'tier', 'starter'))
    ).lower()

    tenant_id = uuid4()
    slug = (signup_data.company_name or "tenant").lower().strip()
    slug = "-".join("".join(ch if ch.isalnum() else " " for ch in slug).split())[:100] or f"tenant-{str(tenant_id)[:8]}"

    # Insert tenant
    tenant_insert = sql_text(
        """
        INSERT INTO tenants (
            id, name, slug, is_active, settings, subscription_tier, subscription_status,
            subscription_current_period_end, trial_ends_at, max_routers, max_vouchers, max_users,
            billing_email, created_at, updated_at, email, company_name, contact_name, phone,
            city, state_province, country, timezone, locale, status
        ) VALUES (
            :id, :name, :slug, :is_active, CAST(:settings AS jsonb), :subscription_tier, :subscription_status,
            :subscription_current_period_end, :trial_ends_at, :max_routers, :max_vouchers, :max_users,
            :billing_email, :created_at, :updated_at, :email, :company_name, :contact_name, :phone,
            :city, :state_province, :country, :timezone, :locale, :status
        )
        """
    )
    await db.execute(
        tenant_insert,
        {
            "id": tenant_id,
            "name": signup_data.company_name,
            "slug": slug,
            "is_active": True,
            "settings": '{}',
            "subscription_tier": tier,
            "subscription_status": "trial",
            "subscription_current_period_end": trial_end,
            "trial_ends_at": trial_end,
            "max_routers": chosen_plan.max_routers,
            "max_vouchers": getattr(chosen_plan, 'max_vouchers_per_month', 10000),
            "max_users": getattr(chosen_plan, 'max_concurrent_users', 500),
            "billing_email": signup_data.email,
            "created_at": now,
            "updated_at": now,
            "email": signup_data.email,
            "company_name": signup_data.company_name,
            "contact_name": signup_data.contact_name,
            "phone": signup_data.phone,
            "city": signup_data.city,
            "state_province": signup_data.state_province,
            "country": signup_data.country,
            "timezone": signup_data.timezone,
            "locale": signup_data.locale,
            "status": "trial",
        },
    )

    # Insert trial subscription
    sub_insert = sql_text(
        """
        INSERT INTO tenant_subscriptions (
            id, tenant_id, plan_tier, status, provider, quantity, currency, amount,
            interval, current_period_start, current_period_end, trial_end, created_at, updated_at,
            plan_id, billing_interval, payment_provider, trial_ends_at,
            usage_routers, usage_locations, usage_vouchers_this_period
        ) VALUES (
            :id, :tenant_id, :plan_tier, :status, :provider, :quantity, :currency, :amount,
            :interval, :current_period_start, :current_period_end, :trial_end, :created_at, :updated_at,
            :plan_id, :billing_interval, :payment_provider, :trial_ends_at,
            0, 0, 0
        )
        """
    )
    await db.execute(
        sub_insert,
        {
            "id": uuid4(),
            "tenant_id": tenant_id,
            "plan_tier": tier,
            "status": "trialing",
            "provider": "manual",
            "quantity": 1,
            "currency": chosen_plan.currency,
            "amount": (chosen_plan.price_monthly_cents or 0) / 100,
            "interval": "month",
            "current_period_start": now,
            "current_period_end": trial_end,
            "trial_end": trial_end,
            "created_at": now,
            "updated_at": now,
            "plan_id": chosen_plan.id,
            "billing_interval": "monthly",
            "payment_provider": "manual",
            "trial_ends_at": trial_end,
        },
    )

    # Create tenant admin user
    tenant_admin = AdminUser(
        email=signup_data.email,
        password_hash=get_password_hash(signup_data.admin_password),
        full_name=signup_data.admin_full_name or signup_data.contact_name or signup_data.company_name,
        role=AdminRole.TENANT_ADMIN,
        tenant_id=tenant_id,
        is_active=True,
        is_verified=True,
    )
    db.add(tenant_admin)

    await db.commit()

    # Audit log
    await audit_tenant_created(
        db,
        tenant_id=tenant_id,
        actor_id=tenant_id,
        actor_type=ActorType.TENANT_ADMIN,
        tenant_data={
            "email": signup_data.email,
            "company_name": signup_data.company_name,
            "contact_name": signup_data.contact_name,
            "phone": signup_data.phone,
            "city": signup_data.city,
            "state_province": signup_data.state_province,
            "country": signup_data.country,
            "timezone": signup_data.timezone,
            "locale": signup_data.locale,
        },
        ip_address=request.client.host if request else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )

    # Build JWT for immediate login
    token_data = {
        "sub": str(tenant_admin.id),
        "tenant_id": str(tenant_id),
        "email": signup_data.email,
        "role": "tenant_admin",
        "permissions": [],
    }
    access_token = create_access_token(token_data)
    refresh_token_val = create_refresh_token(token_data)

    return PublicSignupResponse(
        tenant_id=tenant_id,
        admin_email=signup_data.email,
        trial_days=signup_data.trial_days,
        trial_ends_at=trial_end,
        access_token=access_token,
        refresh_token=refresh_token_val,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


# =============================================================================
# TENANT PLAN UPGRADE — change plan mid-cycle (pro-rata handled by billing)
# =============================================================================
class PlanUpgradeRequest(BaseModel):
    plan_id: UUID
    billing_interval: BillingInterval = BillingInterval.MONTHLY


class PlanUpgradeResponse(BaseModel):
    subscription_id: UUID
    new_plan_id: UUID
    status: str
    current_period_end: datetime
    message: str


@tenant_router.post("/upgrade-plan", response_model=PlanUpgradeResponse)
async def upgrade_plan(
    upgrade_data: PlanUpgradeRequest,
    request: Request,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """
    Upgrade/downgrade the tenant's plan.
    Creates a new subscription row; the old one is marked cancelled.
    Production-compatible: uses raw SQL because the live schema uses varchar
    for subscription_status, not the ORM's enum type.
    """
    # Verify new plan exists and is active
    plan_result = await db.execute(
        select(SaasPlan).where(SaasPlan.id == upgrade_data.plan_id, SaasPlan.is_active == True)
    )
    new_plan = plan_result.scalar_one_or_none()
    if not new_plan:
        raise HTTPException(status_code=404, detail="Plan not found or inactive")

    tenant_id = str(tenant_context.tenant.id)
    now = datetime.now(timezone.utc)

    # Find current active/trialing subscription via raw SQL
    # Set RLS tenant context first
    await db.execute(sql_text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": tenant_id})
    current_sub_row = (await db.execute(sql_text(
        """
        SELECT id, plan_id, provider, payment_provider,
               current_period_end, billing_interval
        FROM tenant_subscriptions
        WHERE tenant_id = CAST(:tid AS uuid)
          AND status IN ('active', 'trialing')
        ORDER BY created_at DESC
        LIMIT 1
        """
    ), {"tid": tenant_id})).mappings().one_or_none()

    if not current_sub_row:
        raise HTTPException(status_code=404, detail="No active subscription to upgrade")

    # Cancel current subscription via raw SQL
    await db.execute(sql_text(
        """
        UPDATE tenant_subscriptions
        SET status = 'cancelled', cancelled_at = :now, cancel_at_period_end = true, updated_at = :now
        WHERE id = CAST(:sid AS uuid)
        """
    ), {"sid": str(current_sub_row["id"]), "now": now})

    # Determine period end
    current_period_end = current_sub_row["current_period_end"]
    period_start = max(current_period_end, now) if current_period_end else now
    if upgrade_data.billing_interval == BillingInterval.YEARLY:
        period_end = period_start + timedelta(days=365)
    else:
        period_end = period_start + timedelta(days=30)

    tier_val = (
        new_plan.tier.value if hasattr(new_plan.tier, 'value')
        else str(getattr(new_plan, 'tier', 'starter'))
    )

    price_cents = (
        new_plan.price_yearly_cents if upgrade_data.billing_interval == BillingInterval.YEARLY
        else new_plan.price_monthly_cents
    ) or 0

    # Create new subscription via raw SQL
    new_sub_id = uuid4()
    await db.execute(sql_text(
        """
        INSERT INTO tenant_subscriptions (
            id, tenant_id, plan_tier, status, provider, quantity, currency, amount,
            interval, current_period_start, current_period_end, trial_end, created_at, updated_at,
            plan_id, billing_interval, payment_provider,
            usage_routers, usage_locations, usage_vouchers_this_period
        ) VALUES (
            :id, :tenant_id, :plan_tier, 'active', :provider, 1, :currency, :amount,
            :interval, :period_start, :period_end, NULL, :now, :now,
            :plan_id, :billing_interval, :payment_provider,
            0, 0, 0
        )
        """
    ), {
        "id": str(new_sub_id),
        "tenant_id": tenant_id,
        "plan_tier": tier_val,
        "provider": current_sub_row["provider"] or "manual",
        "currency": new_plan.currency,
        "amount": price_cents / 100,
        "interval": "year" if upgrade_data.billing_interval == BillingInterval.YEARLY else "month",
        "period_start": period_start,
        "period_end": period_end,
        "now": now,
        "plan_id": str(new_plan.id),
        "billing_interval": upgrade_data.billing_interval.value,
        "payment_provider": current_sub_row["payment_provider"] or "manual",
    })

    # Update tenant quota columns via raw SQL
    await db.execute(sql_text(
        """
        UPDATE tenants
        SET max_routers = :max_routers,
            max_vouchers = :max_vouchers,
            max_users = :max_users,
            subscription_tier = :tier,
            subscription_status = 'active',
            subscription_current_period_end = :period_end,
            updated_at = :now
        WHERE id = CAST(:tid AS uuid)
        """
    ), {
        "max_routers": new_plan.max_routers,
        "max_vouchers": getattr(new_plan, 'max_vouchers_per_month', 10000),
        "max_users": getattr(new_plan, 'max_concurrent_users', 500),
        "tier": tier_val,
        "period_end": period_end,
        "now": now,
        "tid": tenant_id,
    })

    await db.commit()

    # Audit log
    try:
        await audit_plan_changed(
            db,
            tenant_id=tenant_context.tenant.id,
            actor_id=tenant_context.admin_user.id if tenant_context.admin_user else tenant_context.tenant.id,
            actor_type=ActorType.TENANT_ADMIN,
            old_plan_id=current_sub_row["plan_id"],
            new_plan_id=new_plan.id,
            ip_address=request.client.host if request else None,
            user_agent=request.headers.get("user-agent") if request else None,
        )
    except Exception:
        pass  # audit is fail-safe

    return PlanUpgradeResponse(
        subscription_id=new_sub_id,
        new_plan_id=new_plan.id,
        status="active",
        current_period_end=period_end,
        message=f"Plan upgraded to {new_plan.name}. New period ends {period_end.isoformat()}",
    )


# =============================================================================
# MAIN APP FACTORY
# =============================================================================
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager

templates = Jinja2Templates(directory="app/templates")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    from app.db.session import init_db
    await init_db()
    
    # Initialize Redis
    import redis.asyncio as redis
    app.state.redis = redis.from_url(settings.REDIS_URL, max_connections=settings.REDIS_MAX_CONNECTIONS)
    
    # Initialize background workers
    # ...
    
    yield
    
    # Shutdown
    await app.state.redis.close()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        docs_url=settings.DOCS_URL if settings.DEBUG else None,
        redoc_url=settings.REDOC_URL if settings.DEBUG else None,
        openapi_url=settings.OPENAPI_URL if settings.DEBUG else None,
        lifespan=lifespan,
    )
    
    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=settings.CORS_ALLOW_METHODS,
        allow_headers=settings.CORS_ALLOW_HEADERS,
    )
    
    # Routers
    app.include_router(superadmin_router)
    app.include_router(tenant_router)
    app.include_router(webhook_router)
    app.include_router(portal_router)
    app.include_router(public_router)
    
    # Static files
    app.mount("/static", StaticFiles(directory="app/static"), name="static")
    
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.DEBUG,
        workers=1 if settings.DEBUG else 4,
    )
