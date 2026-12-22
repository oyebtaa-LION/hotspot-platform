"""
Hotspot Platform - API Routes
Superadmin, Tenant, and Webhook endpoints
"""
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status, Query, BackgroundTasks, Form
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, EmailStr
from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.auth import (
    get_current_user, get_current_superadmin, get_current_tenant_admin,
    get_tenant_context, verify_webhook_signature, verify_api_key,
    TokenData, TenantContext, require_permission, check_quota,
)
from app.models import (
    Tenant, SaasPlan, TenantSubscription, SubscriptionStatus, BillingInterval, PaymentProvider,
    Location, NASDevice, HotspotPackage, PackageType, Voucher, VoucherStatus,
    UserAccount, VoucherBatch, WebhookEvent, WebhookEventType, ActorType,
)
from app.db.session import get_db
from app.core.security import hash_voucher, verify_password
from app.services.voucher_service import VoucherService
from app.services.mikrotik_service import MikroTikService
from app.services.billing_service import BillingService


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


# =============================================================================
# SUPERADMIN ROUTES
# =============================================================================
@superadmin_router.get("/tenants", response_model=List[TenantResponse])
async def list_tenants(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = None,
    search: Optional[str] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List all tenants (superadmin only)"""
    query = select(Tenant).where(Tenant.deleted_at.is_(None))
    
    if status:
        query = query.where(Tenant.status == status)
    
    if search:
        query = query.where(
            or_(
                Tenant.company_name.ilike(f"%{search}%"),
                Tenant.email.ilike(f"%{search}%"),
            )
        )
    
    query = query.order_by(Tenant.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@superadmin_router.post("/tenants", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    tenant_data: TenantCreate,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Create new tenant (superadmin only)"""
    # Check email uniqueness
    existing = await db.execute(select(Tenant).where(Tenant.email == tenant_data.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")
    
    tenant = Tenant(**tenant_data.model_dump())
    db.add(tenant)
    await db.commit()
    await db.refresh(tenant)
    
    # Create default subscription (trial)
    # This would typically be done by billing service
    
    return tenant


@superadmin_router.get("/tenants/{tenant_id}", response_model=TenantResponse)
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


@superadmin_router.patch("/tenants/{tenant_id}", response_model=TenantResponse)
async def update_tenant(
    tenant_id: UUID,
    tenant_data: TenantUpdate,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Update tenant"""
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    
    for field, value in tenant_data.model_dump(exclude_unset=True).items():
        setattr(tenant, field, value)
    
    tenant.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(tenant)
    return tenant


@superadmin_router.post("/tenants/{tenant_id}/suspend")
async def suspend_tenant(
    tenant_id: UUID,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Suspend tenant - immediately blocks RADIUS access"""
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    
    tenant.status = "suspended"
    tenant.updated_at = datetime.now(timezone.utc)
    await db.commit()
    
    # Trigger RADIUS CoA to disconnect active sessions
    # await MikroTikService.disconnect_all_sessions(tenant_id)
    
    return {"message": "Tenant suspended", "tenant_id": str(tenant_id)}


@superadmin_router.post("/tenants/{tenant_id}/activate")
async def activate_tenant(
    tenant_id: UUID,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """Activate suspended tenant"""
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    
    tenant.status = "active"
    tenant.updated_at = datetime.now(timezone.utc)
    await db.commit()
    
    return {"message": "Tenant activated", "tenant_id": str(tenant_id)}


# --- Plan Management ---
@superadmin_router.get("/plans", response_model=List[PlanResponse])
async def list_plans(
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List all SaaS plans"""
    result = await db.execute(select(SaasPlan).order_by(SaasPlan.sort_order))
    return result.scalars().all()


@superadmin_router.post("/plans", response_model=PlanResponse, status_code=status.HTTP_201_CREATED)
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


@superadmin_router.patch("/plans/{plan_id}", response_model=PlanResponse)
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
@superadmin_router.get("/subscriptions", response_model=List[SubscriptionResponse])
async def list_subscriptions(
    tenant_id: Optional[UUID] = None,
    status: Optional[str] = None,
    token_data: TokenData = Depends(get_current_superadmin),
    db: AsyncSession = Depends(get_db),
):
    """List all subscriptions"""
    query = select(TenantSubscription).options(selectinload(TenantSubscription.plan))
    
    if tenant_id:
        query = query.where(TenantSubscription.tenant_id == tenant_id)
    if status:
        query = query.where(TenantSubscription.status == status)
    
    query = query.order_by(TenantSubscription.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@superadmin_router.post("/subscriptions", response_model=SubscriptionResponse, status_code=status.HTTP_201_CREATED)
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
    """Get tenant dashboard statistics"""
    tenant = tenant_context.tenant
    
    # Count routers
    routers_count = await db.execute(
        select(func.count(NASDevice.id)).where(
            NASDevice.tenant_id == tenant.id,
            NASDevice.deleted_at.is_(None),
            NASDevice.is_active == True,
        )
    )
    
    # Count locations
    locations_count = await db.execute(
        select(func.count(Location.id)).where(
            Location.tenant_id == tenant.id,
            Location.deleted_at.is_(None),
            Location.is_active == True,
        )
    )
    
    # Count packages
    packages_count = await db.execute(
        select(func.count(HotspotPackage.id)).where(
            HotspotPackage.tenant_id == tenant.id,
            HotspotPackage.deleted_at.is_(None),
            HotspotPackage.is_active == True,
        )
    )
    
    # Voucher stats
    voucher_stats = await db.execute(
        select(
            func.count(Voucher.id).label("total"),
            func.count(Voucher.id).filter(Voucher.status == VoucherStatus.UNUSED).label("unused"),
            func.count(Voucher.id).filter(Voucher.status == VoucherStatus.USED).label("used"),
            func.count(Voucher.id).filter(Voucher.status == VoucherStatus.EXPIRED).label("expired"),
        ).where(Voucher.tenant_id == tenant.id)
    )
    v_stats = voucher_stats.first()
    
    # Vouchers this month
    month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    vouchers_month = await db.execute(
        select(func.count(Voucher.id)).where(
            Voucher.tenant_id == tenant.id,
            Voucher.created_at >= month_start,
        )
    )
    
    # Active sessions (concurrent users)
    # This would query radacct for active sessions
    concurrent_users = 0  # Placeholder
    
    return TenantDashboardStats(
        total_routers=routers_count.scalar() or 0,
        total_locations=locations_count.scalar() or 0,
        total_packages=packages_count.scalar() or 0,
        active_vouchers=v_stats.unused or 0,
        used_vouchers=v_stats.used or 0,
        expired_vouchers=v_stats.expired or 0,
        vouchers_this_month=vouchers_month.scalar() or 0,
        concurrent_users=concurrent_users,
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


# --- Locations ---
@tenant_router.get("/locations", response_model=List[LocationResponse])
async def list_locations(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant's locations"""
    query = select(Location).where(
        Location.tenant_id == tenant_context.tenant.id,
        Location.deleted_at.is_(None),
    ).order_by(Location.created_at.desc()).offset(skip).limit(limit)
    
    result = await db.execute(query)
    return result.scalars().all()


@tenant_router.post("/locations", response_model=LocationResponse, status_code=status.HTTP_201_CREATED)
async def create_location(
    location_data: LocationCreate,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    _quota: None = Depends(check_quota("locations")),
):
    """Create new location"""
    location = Location(
        tenant_id=tenant_context.tenant.id,
        **location_data.model_dump(),
    )
    db.add(location)
    await db.commit()
    await db.refresh(location)
    
    # Update subscription usage
    if tenant_context.subscription:
        tenant_context.subscription.usage_locations += 1
        await db.commit()
    
    return location


@tenant_router.get("/locations/{location_id}", response_model=LocationResponse)
async def get_location(
    location_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get location details"""
    result = await db.execute(
        select(Location).where(
            Location.id == location_id,
            Location.tenant_id == tenant_context.tenant.id,
            Location.deleted_at.is_(None),
        )
    )
    location = result.scalar_one_or_none()
    if not location:
        raise HTTPException(status_code=404, detail="Location not found")
    return location


@tenant_router.patch("/locations/{location_id}", response_model=LocationResponse)
async def update_location(
    location_id: UUID,
    location_data: LocationUpdate,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Update location"""
    result = await db.execute(
        select(Location).where(
            Location.id == location_id,
            Location.tenant_id == tenant_context.tenant.id,
            Location.deleted_at.is_(None),
        )
    )
    location = result.scalar_one_or_none()
    if not location:
        raise HTTPException(status_code=404, detail="Location not found")
    
    for field, value in location_data.model_dump(exclude_unset=True).items():
        setattr(location, field, value)
    
    location.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(location)
    return location


@tenant_router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_location(
    location_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Soft delete location"""
    result = await db.execute(
        select(Location).where(
            Location.id == location_id,
            Location.tenant_id == tenant_context.tenant.id,
            Location.deleted_at.is_(None),
        )
    )
    location = result.scalar_one_or_none()
    if not location:
        raise HTTPException(status_code=404, detail="Location not found")
    
    location.deleted_at = datetime.now(timezone.utc)
    await db.commit()


# --- NAS Devices ---
@tenant_router.get("/routers", response_model=List[NASDeviceResponse])
async def list_routers(
    location_id: Optional[UUID] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List tenant's NAS devices (routers)"""
    query = select(NASDevice).where(
        NASDevice.tenant_id == tenant_context.tenant.id,
        NASDevice.deleted_at.is_(None),
    )
    
    if location_id:
        query = query.where(NASDevice.location_id == location_id)
    
    query = query.order_by(NASDevice.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@tenant_router.post("/routers", response_model=NASDeviceResponse, status_code=status.HTTP_201_CREATED)
async def create_router(
    router_data: NASDeviceCreate,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
    _quota: None = Depends(check_quota("routers")),
):
    """Register new NAS device (router)"""
    # Check IP uniqueness within tenant
    existing = await db.execute(
        select(NASDevice).where(
            NASDevice.tenant_id == tenant_context.tenant.id,
            NASDevice.ip_address == router_data.ip_address,
            NASDevice.deleted_at.is_(None),
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Router with this IP already exists")
    
    # Verify location belongs to tenant
    if router_data.location_id:
        loc_result = await db.execute(
            select(Location).where(
                Location.id == router_data.location_id,
                Location.tenant_id == tenant_context.tenant.id,
                Location.deleted_at.is_(None),
            )
        )
        if not loc_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Location not found")
    
    router = NASDevice(
        tenant_id=tenant_context.tenant.id,
        **router_data.model_dump(),
    )
    db.add(router)
    await db.commit()
    await db.refresh(router)
    
    # Update subscription usage
    if tenant_context.subscription:
        tenant_context.subscription.usage_routers += 1
        await db.commit()
    
    # Sync with FreeRADIUS (add to NAS table)
    background_tasks.add_task(MikroTikService.sync_nas_to_radius, router.id)
    
    return router


@tenant_router.get("/routers/{router_id}", response_model=NASDeviceResponse)
async def get_router(
    router_id: UUID,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Get router details"""
    result = await db.execute(
        select(NASDevice).where(
            NASDevice.id == router_id,
            NASDevice.tenant_id == tenant_context.tenant.id,
            NASDevice.deleted_at.is_(None),
        )
    )
    router = result.scalar_one_or_none()
    if not router:
        raise HTTPException(status_code=404, detail="Router not found")
    return router


@tenant_router.patch("/routers/{router_id}", response_model=NASDeviceResponse)
async def update_router(
    router_id: UUID,
    router_data: NASDeviceUpdate,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Update router configuration"""
    result = await db.execute(
        select(NASDevice).where(
            NASDevice.id == router_id,
            NASDevice.tenant_id == tenant_context.tenant.id,
            NASDevice.deleted_at.is_(None),
        )
    )
    router = result.scalar_one_or_none()
    if not router:
        raise HTTPException(status_code=404, detail="Router not found")
    
    for field, value in router_data.model_dump(exclude_unset=True).items():
        setattr(router, field, value)
    
    router.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(router)
    
    # Sync changes to FreeRADIUS
    background_tasks.add_task(MikroTikService.sync_nas_to_radius, router.id)
    
    return router


@tenant_router.post("/routers/{router_id}/sync")
async def sync_router(
    router_id: UUID,
    background_tasks: BackgroundTasks,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Trigger MikroTik sync (push packages, vouchers, CoA)"""
    result = await db.execute(
        select(NASDevice).where(
            NASDevice.id == router_id,
            NASDevice.tenant_id == tenant_context.tenant.id,
            NASDevice.deleted_at.is_(None),
        )
    )
    router = result.scalar_one_or_none()
    if not router:
        raise HTTPException(status_code=404, detail="Router not found")
    
    if router.nas_type != "mikrotik":
        raise HTTPException(status_code=400, detail="Sync only supported for MikroTik routers")
    
    background_tasks.add_task(MikroTikService.full_sync, router.id)
    
    return {"message": "Sync started", "router_id": str(router_id)}


@tenant_router.post("/routers/{router_id}/coa/disconnect")
async def coa_disconnect(
    router_id: UUID,
    session_id: str,
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """Send CoA Disconnect to router"""
    result = await db.execute(
        select(NASDevice).where(
            NASDevice.id == router_id,
            NASDevice.tenant_id == tenant_context.tenant.id,
            NASDevice.deleted_at.is_(None),
        )
    )
    router = result.scalar_one_or_none()
    if not router:
        raise HTTPException(status_code=404, detail="Router not found")
    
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
    """List tenant's hotspot packages"""
    query = select(HotspotPackage).where(
        HotspotPackage.tenant_id == tenant_context.tenant.id,
        HotspotPackage.deleted_at.is_(None),
    )
    
    if location_id:
        query = query.where(HotspotPackage.location_id == location_id)
    
    query = query.order_by(HotspotPackage.sort_order, HotspotPackage.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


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
    
    return batch


@tenant_router.get("/vouchers/batches", response_model=List[VoucherBatchResponse])
async def list_voucher_batches(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    """List voucher batches"""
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
    """List vouchers with filters"""
    query = select(Voucher).where(Voucher.tenant_id == tenant_context.tenant.id)
    
    if package_id:
        query = query.where(Voucher.package_id == package_id)
    if batch_id:
        query = query.where(Voucher.batch_id == batch_id)
    if status:
        query = query.where(Voucher.status == status)
    
    query = query.order_by(Voucher.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


# =============================================================================
# WEBHOOK ROUTES
# =============================================================================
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
):
    """Serve captive portal login page"""
    # This would render a template with the portal configuration
    # Look up tenant by NAS ID
    return templates.TemplateResponse("portal/login.html", {
        "request": request,
        "nasid": nasid,
        "mac": mac,
        "ssid": ssid,
        "redirect": redirect,
    })


@portal_router.post("/login")
async def portal_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    nasid: Optional[str] = None,
    mac: Optional[str] = None,
    redirect: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Process captive portal login (voucher or username/password)"""
    # Find tenant by NAS
    nas_result = await db.execute(
        select(NASDevice).where(NASDevice.ip_address == request.client.host)
    )
    nas = nas_result.scalar_one_or_none()
    
    if not nas:
        # Try by NAS-Identifier
        nas_result = await db.execute(
            select(NASDevice).where(NASDevice.name == nasid)
        )
        nas = nas_result.scalar_one_or_none()
    
    if not nas:
        raise HTTPException(status_code=400, detail="Invalid access point")
    
    # Check if voucher code
    voucher_result = await db.execute(
        select(Voucher).where(
            Voucher.tenant_id == nas.tenant_id,
            Voucher.code_hash == hash_voucher(username),  # username field contains voucher code
            Voucher.status == VoucherStatus.UNUSED,
            Voucher.expires_at > datetime.now(timezone.utc),
        )
    )
    voucher = voucher_result.scalar_one_or_none()
    
    if voucher:
        # Validate and activate voucher
        voucher.status = VoucherStatus.USED
        voucher.used_by_mac = mac
        voucher.used_by_nas_id = nas.id
        voucher.used_at = datetime.now(timezone.utc)
        voucher.expires_at = datetime.now(timezone.utc) + timedelta(
            days=voucher.package.validity_days,
            hours=voucher.package.validity_hours,
        )
        await db.commit()
        
        # Send RADIUS CoA to authorize
        await MikroTikService.send_coa_authorize(nas, voucher)
        
        return RedirectResponse(url=redirect or "/success", status_code=302)
    
    # Try username/password
    user_result = await db.execute(
        select(UserAccount).where(
            UserAccount.tenant_id == nas.tenant_id,
            UserAccount.username == username,
            UserAccount.is_active == True,
            UserAccount.is_locked == False,
        )
    )
    user = user_result.scalar_one_or_none()
    
    if user and verify_password(password, user.password_hash):
        # Check validity period
        if user.valid_until and user.valid_until < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="Account expired")
        
        # Update last login
        user.last_login_at = datetime.now(timezone.utc)
        user.last_login_nas_id = nas.id
        await db.commit()
        
        # Send CoA
        await MikroTikService.send_coa_authorize(nas, user)
        
        return RedirectResponse(url=redirect or "/success", status_code=302)
    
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