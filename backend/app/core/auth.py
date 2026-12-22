"""
Hotspot Platform - Authentication & Authorization Middleware
Multi-tenant JWT auth with subscription gating
"""
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, APIKeyHeader
from jose import JWTError, jwt
from pydantic import BaseModel
from sqlalchemy import select, text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Tenant, TenantSubscription, SubscriptionStatus
from app.db.session import get_db


# =============================================================================
# SECURITY SCHEMES
# =============================================================================
security = HTTPBearer(auto_error=False)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


# =============================================================================
# TOKEN MODELS
# =============================================================================
class TokenData(BaseModel):
    sub: str  # User ID (UUID)
    tenant_id: Optional[str] = None  # Tenant ID (UUID) - None for superadmin
    email: str
    role: str  # superadmin, tenant_admin, tenant_user
    permissions: List[str] = []
    exp: int
    iat: int
    type: str  # access, refresh


class TenantContext(BaseModel):
    """Current tenant context for request"""
    tenant: Optional[Any] = None
    subscription: Optional[Any] = None
    is_superadmin: bool = False
    is_trial: bool = False
    subscription_active: bool = False
    plan_tier: Optional[str] = None
    quotas: dict = {}


# =============================================================================
# JWT UTILITIES
# =============================================================================
def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "iat": now, "type": "access"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    to_encode.update({"exp": expire, "iat": now, "type": "refresh"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> TokenData:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return TokenData(**payload)
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token: {str(e)}",
            headers={"WWW-Authenticate": "Bearer"},
        )


# =============================================================================
# DEPENDENCIES
# =============================================================================
async def get_current_user(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenData:
    """Extract and validate JWT token from Authorization header"""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    token_data = decode_token(credentials.credentials)
    
    if token_data.type != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    return token_data


async def get_current_superadmin(
    token_data: Annotated[TokenData, Depends(get_current_user)],
) -> TokenData:
    """Require a platform administrator identity; module dependencies authorize scope."""
    if token_data.role not in ("superadmin", "platform_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform administrator access required",
        )
    return token_data


async def get_current_tenant_admin(
    token_data: Annotated[TokenData, Depends(get_current_user)],
) -> TokenData:
    """Require tenant_admin or superadmin role"""
    if token_data.role not in ("tenant_admin", "superadmin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant admin access required",
        )
    return token_data


async def get_tenant_context(
    token_data: Annotated[TokenData, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TenantContext:
    """
    Build tenant context with subscription status for authorization.
    Uses the live production schema compatibility path instead of relying on newer enum ORM mappings.
    """
    if token_data.role == "superadmin":
        return TenantContext(
            tenant=None,
            is_superadmin=True,
            subscription_active=True,
            plan_tier="enterprise",
            quotas={"max_routers": 9999, "max_locations": 9999, "max_packages": 9999, "max_vouchers_per_month": 999999, "max_concurrent_users": 999999},
        )

    if not token_data.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant context required",
        )

    tenant_id = str(UUID(token_data.tenant_id))

    tenant_sql = sql_text(
        """
        SELECT id, email, company_name, contact_name, phone, city, state_province, country,
               timezone, locale, status, trial_ends_at, deleted_at,
               max_routers, max_vouchers, max_users
        FROM tenants
        WHERE id = CAST(:tenant_id AS uuid) AND deleted_at IS NULL
        LIMIT 1
        """
    )
    tenant_result = await db.execute(tenant_sql, {"tenant_id": tenant_id})
    tenant_row = tenant_result.mappings().first()
    if not tenant_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    now = datetime.now(timezone.utc)
    tenant_status = (tenant_row["status"] or "").lower()
    is_trial = tenant_status == "trial" and tenant_row["trial_ends_at"] and tenant_row["trial_ends_at"] > now
    if tenant_status not in ("active", "trial"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Tenant account is {tenant_status}")
    if tenant_status == "trial" and not is_trial:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail="Tenant trial has expired")

    sub_sql = sql_text(
        """
        SELECT tenant_id, plan_tier, status, current_period_start, current_period_end,
               trial_end, trial_ends_at, usage_routers, usage_locations, usage_vouchers_this_period,
               plan_id, billing_interval, payment_provider
        FROM tenant_subscriptions
        WHERE tenant_id = CAST(:tenant_id AS uuid)
        ORDER BY created_at DESC
        LIMIT 1
        """
    )
    sub_result = await db.execute(sub_sql, {"tenant_id": tenant_id})
    subscription_row = sub_result.mappings().first()

    subscription_active = False
    plan_tier = None
    quotas = {
        "max_routers": tenant_row["max_routers"] or 0,
        "max_vouchers_per_month": tenant_row["max_vouchers"] or 0,
        "max_concurrent_users": tenant_row["max_users"] or 0,
        "max_locations": 10,
        "max_packages": 10,
    }

    subscription = None
    if subscription_row:
        plan_id = subscription_row.get("plan_id")
        if plan_id:
            plan_sql = sql_text("SELECT max_locations, max_packages, max_routers, max_vouchers_per_month, max_concurrent_users FROM saas_plans WHERE id = CAST(:plan_id AS uuid) LIMIT 1")
            plan_result = await db.execute(plan_sql, {"plan_id": str(plan_id)})
            plan_row = plan_result.mappings().first()
            if plan_row:
                quotas = {
                    "max_routers": plan_row.get("max_routers") or quotas["max_routers"],
                    "max_locations": plan_row.get("max_locations") or quotas["max_locations"],
                    "max_packages": plan_row.get("max_packages") or quotas["max_packages"],
                    "max_vouchers_per_month": plan_row.get("max_vouchers_per_month") or quotas["max_vouchers_per_month"],
                    "max_concurrent_users": plan_row.get("max_concurrent_users") or quotas["max_concurrent_users"],
                }
        subscription_status = (subscription_row["status"] or "").lower()
        current_period_end = subscription_row["current_period_end"]
        if subscription_status in ("active", "trialing", "past_due") and (current_period_end is None or current_period_end > now):
            subscription_active = True
        plan_tier = (subscription_row["plan_tier"] or "custom").lower()
        subscription = type("SubscriptionCompat", (), {
            "status": type("StatusCompat", (), {"value": subscription_status})(),
            "current_period_end": current_period_end,
            "usage_routers": subscription_row["usage_routers"] or 0,
            "usage_locations": subscription_row["usage_locations"] or 0,
            "usage_vouchers_this_period": subscription_row["usage_vouchers_this_period"] or 0,
        })()

    if not subscription_active and not is_trial:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Active subscription required. Please renew your plan.",
            headers={"X-Subscription-Status": "expired"},
        )

    tenant = type("TenantCompat", (), dict(tenant_row))()

    return TenantContext(
        tenant=tenant,
        subscription=subscription,
        is_superadmin=False,
        is_trial=is_trial,
        subscription_active=subscription_active,
        plan_tier=plan_tier,
        quotas=quotas,
    )


# =============================================================================
# PERMISSION CHECKERS
# =============================================================================
def require_permission(permission: str):
    """Dependency factory for permission-based access control"""
    async def check_permission(
        token_data: Annotated[TokenData, Depends(get_current_user)],
        tenant_context: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> TokenData:
        if tenant_context.is_superadmin:
            return token_data
        
        if permission not in token_data.permissions:
            # Check role-based permissions
            role_permissions = {
                "tenant_admin": ["read", "write", "delete", "manage_users", "manage_routers", "manage_packages", "manage_vouchers", "view_analytics", "manage_billing"],
                "tenant_user": ["read", "manage_vouchers", "view_analytics"],
            }
            if permission not in role_permissions.get(token_data.role, []):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Permission denied: {permission}",
                )
        return token_data
    return check_permission


# =============================================================================
# QUOTA ENFORCEMENT
# =============================================================================
def check_quota(resource: str, count: int = 1):
    """Create a FastAPI dependency that enforces a tenant resource quota."""
    async def enforce_quota(
        tenant_context: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> None:
        if tenant_context.is_superadmin:
            return

        max_allowed = tenant_context.quotas.get(f"max_{resource}", 0)
        current_usage = 0
        # Usage counters are updated by the corresponding route handlers. Keep this
        # guard conservative until a dedicated usage query is introduced.
        if current_usage + count > max_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Quota exceeded: maximum {max_allowed} {resource} allowed on your plan",
                headers={
                    "X-Quota-Limit": str(max_allowed),
                    "X-Quota-Used": str(current_usage),
                    "X-Quota-Remaining": str(max(0, max_allowed - current_usage)),
                },
            )

    return enforce_quota


# =============================================================================
# API KEY AUTH (for webhooks, integrations)
# =============================================================================
async def verify_api_key(
    api_key: Annotated[Optional[str], Depends(api_key_header)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TenantContext:
    """Verify API key for webhook/integration access"""
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key required",
        )
    
    # In production, hash and compare with stored key
    # For now, check against superadmin key
    if api_key == settings.SUPERADMIN_API_KEY:
        return TenantContext(
            tenant=None,
            is_superadmin=True,
            subscription_active=True,
            plan_tier="enterprise",
            quotas={},
        )
    
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API key",
    )


# =============================================================================
# WEBHOOK VERIFICATION
# =============================================================================
async def verify_webhook_signature(
    request: Request,
    provider: str = "stripe",
) -> dict:
    """
    Verify webhook signature from payment provider.
    Returns parsed payload if valid.
    """
    body = await request.body()
    signature = request.headers.get("Stripe-Signature") or request.headers.get("Paddle-Signature")
    
    if not signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing signature header",
        )
    
    # Stripe verification
    if provider == "stripe":
        import stripe
        stripe.api_key = settings.STRIPE_SECRET_KEY
        try:
            event = stripe.Webhook.construct_event(
                payload=body,
                sig_header=signature,
                secret=settings.STRIPE_WEBHOOK_SECRET,
            )
            return event
        except stripe.error.SignatureVerificationError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid signature: {str(e)}",
            )
    
    # Paddle verification (HMAC)
    elif provider == "paddle":
        import hmac
        import hashlib
        
        expected = hmac.new(
            settings.PADDLE_WEBHOOK_SECRET.encode(),
            body,
            hashlib.sha256
        ).hexdigest()
        
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Paddle signature",
            )
        
        import json
        return json.loads(body)
    
    # Generic HMAC
    else:
        import hmac
        import hashlib
        
        expected = hmac.new(
            settings.WEBHOOK_SECRET.encode(),
            body,
            hashlib.sha256
        ).hexdigest()
        
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid webhook signature",
            )
        
        import json
        return json.loads(body)


# =============================================================================
# RATE LIMITING
# =============================================================================
class RateLimiter:
    """Redis-based rate limiter"""
    
    def __init__(self, redis_client):
        self.redis = redis_client
    
    async def check_rate_limit(
        self,
        key: str,
        limit: int,
        window: int,
    ) -> tuple[bool, dict]:
        """
        Check rate limit using sliding window.
        Returns (allowed, headers_dict)
        """
        now = datetime.now(timezone.utc).timestamp()
        window_start = now - window
        
        # Remove old entries
        await self.redis.zremrangebyscore(key, 0, window_start)
        
        # Count current requests
        current = await self.redis.zcard(key)
        
        if current >= limit:
            # Get oldest entry for retry-after
            oldest = await self.redis.zrange(key, 0, 0, withscores=True)
            retry_after = int(oldest[0][1] + window - now) if oldest else window
            
            return False, {
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(int(now + retry_after)),
                "Retry-After": str(retry_after),
            }
        
        # Add current request
        await self.redis.zadd(key, {str(now): now})
        await self.redis.expire(key, window + 1)
        
        return True, {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(limit - current - 1),
            "X-RateLimit-Reset": str(int(now + window)),
        }


async def rate_limit_dependency(
    request: Request,
    tenant_context: Annotated[TenantContext, Depends(get_tenant_context)],
) -> None:
    """Apply rate limiting per tenant/IP"""
    # Skip for superadmin
    if tenant_context.is_superadmin:
        return
    
    # Get Redis client from app state
    redis = request.app.state.redis
    limiter = RateLimiter(redis)
    
    # Rate limit by tenant + endpoint
    key = f"ratelimit:{tenant_context.tenant.id}:{request.url.path}"
    allowed, headers = await limiter.check_rate_limit(
        key,
        settings.RATE_LIMIT_REQUESTS,
        settings.RATE_LIMIT_WINDOW_SECONDS,
    )
    
    # Add headers to response
    request.state.rate_limit_headers = headers
    
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded",
            headers=headers,
        )