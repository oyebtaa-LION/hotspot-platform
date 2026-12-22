"""
Hotspot Platform - Core Configuration
Centralized settings management using Pydantic Settings
"""
import os
from typing import List, Optional
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # =========================================================================
    # APPLICATION
    # =========================================================================
    APP_NAME: str = "Hotspot Platform API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "production"  # development, staging, production
    
    # API
    API_V1_PREFIX: str = "/api/v1"
    API_V2_PREFIX: str = "/api/v2"
    DOCS_URL: Optional[str] = "/docs"
    REDOC_URL: Optional[str] = "/redoc"
    OPENAPI_URL: Optional[str] = "/openapi.json"
    
    # CORS
    CORS_ORIGINS: List[str] = Field(
        default_factory=lambda: ["https://admin.hotspot-platform.com", "https://portal.hotspot-platform.com"]
    )
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_ALLOW_METHODS: List[str] = ["*"]
    CORS_ALLOW_HEADERS: List[str] = ["*"]

    # =========================================================================
    # DATABASE (PostgreSQL)
    # =========================================================================
    DATABASE_HOST: str = "postgresql"
    DATABASE_PORT: int = 5432
    DATABASE_USER: str = "hotspot"
    DATABASE_PASSWORD: str = ""
    DATABASE_NAME: str = "hotspot"
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_TIMEOUT: int = 30
    DATABASE_POOL_RECYCLE: int = 3600
    DATABASE_ECHO: bool = False
    
    @property
    def DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"
    
    @property
    def DATABASE_URL_SYNC(self) -> str:
        return f"postgresql://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"

    # =========================================================================
    # REDIS
    # =========================================================================
    REDIS_HOST: str = "redis"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: Optional[str] = None
    REDIS_DB: int = 0
    REDIS_MAX_CONNECTIONS: int = 50
    REDIS_SOCKET_TIMEOUT: int = 5
    REDIS_SOCKET_CONNECT_TIMEOUT: int = 5
    
    @property
    def REDIS_URL(self) -> str:
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    # =========================================================================
    # SECURITY & AUTH
    # =========================================================================
    SECRET_KEY: str = ""  # Must be set in production
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    PASSWORD_RESET_TOKEN_EXPIRE_HOURS: int = 1
    EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS: int = 24
    
    # Password hashing
    BCRYPT_ROUNDS: int = 12
    
    # Rate limiting
    RATE_LIMIT_REQUESTS: int = 100
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    
    # API Keys
    SUPERADMIN_API_KEY: Optional[str] = None
    
    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        if not v and os.getenv("ENVIRONMENT") == "production":
            raise ValueError("SECRET_KEY must be set in production")
        return v

    # =========================================================================
    # EMAIL (SMTP)
    # =========================================================================
    SMTP_HOST: str = "smtp.example.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_TLS: bool = True
    SMTP_SSL: bool = False
    EMAIL_FROM: str = "noreply@hotspot-platform.com"
    EMAIL_FROM_NAME: str = "Hotspot Platform"

    # =========================================================================
    # PAYMENT PROVIDERS (Webhooks)
    # =========================================================================
    # Stripe
    STRIPE_SECRET_KEY: Optional[str] = None
    STRIPE_PUBLISHABLE_KEY: Optional[str] = None
    STRIPE_WEBHOOK_SECRET: Optional[str] = None
    STRIPE_API_VERSION: str = "2023-10-16"
    STRIPE_BASE_URL: str = "https://api.stripe.com"
    STRIPE_BILLING_ENABLED: bool = False
    STRIPE_SUCCESS_URL: Optional[str] = None
    STRIPE_CANCEL_URL: Optional[str] = None
    STRIPE_DEFAULT_CURRENCY: str = "USD"
    STRIPE_WEBHOOK_TOLERANCE_SECONDS: int = 300

    # PayPal Orders v2
    PAYPAL_CLIENT_ID: Optional[str] = None
    PAYPAL_CLIENT_SECRET: Optional[str] = None
    PAYPAL_WEBHOOK_ID: Optional[str] = None
    PAYPAL_BASE_URL: str = "https://api-m.sandbox.paypal.com"
    PAYPAL_RETURN_URL: Optional[str] = None
    PAYPAL_CANCEL_URL: Optional[str] = None
    
    # Paddle
    PADDLE_VENDOR_ID: Optional[str] = None
    PADDLE_API_KEY: Optional[str] = None
    PADDLE_WEBHOOK_SECRET: Optional[str] = None
    PADDLE_ENVIRONMENT: str = "production"  # sandbox, production
    
    # Paystack (Nigeria / Africa: card, bank, USSD, mobile money)
    PAYSTACK_SECRET_KEY: Optional[str] = None
    PAYSTACK_PUBLIC_KEY: Optional[str] = None
    PAYSTACK_BASE_URL: str = "https://api.paystack.co"
    # Callback the customer is redirected to after payment on Paystack's page.
    PAYSTACK_CALLBACK_URL: Optional[str] = None
    # Default settlement currency for Paystack charges (NGN, GHS, ZAR, USD, KES).
    PAYSTACK_DEFAULT_CURRENCY: str = "NGN"

    # African mobile money providers
    MPESA_CONSUMER_KEY: Optional[str] = None
    MPESA_CONSUMER_SECRET: Optional[str] = None
    MPESA_SHORTCODE: Optional[str] = None
    MPESA_PASSKEY: Optional[str] = None
    MPESA_BASE_URL: str = "https://sandbox.safaricom.co.ke"
    MTN_MOMO_API_KEY: Optional[str] = None
    MTN_MOMO_SUBSCRIPTION_KEY: Optional[str] = None
    MTN_MOMO_API_USER: Optional[str] = None
    MTN_MOMO_BASE_URL: str = "https://sandbox.momodeveloper.mtn.com"
    AIRTEL_CLIENT_ID: Optional[str] = None
    AIRTEL_CLIENT_SECRET: Optional[str] = None
    AIRTEL_BASE_URL: str = "https://openapiuat.airtel.africa"
    MOBILE_MONEY_CALLBACK_BASE_URL: Optional[str] = None
    
    # Generic webhook
    WEBHOOK_SECRET: str = ""  # HMAC secret for webhook verification
    WEBHOOK_TOLERANCE_SECONDS: int = 300  # Timestamp tolerance

    # =========================================================================
    # FREERADIUS INTEGRATION
    # =========================================================================
    RADIUS_HOST: str = "freeradius"
    RADIUS_AUTH_PORT: int = 1812
    RADIUS_ACCT_PORT: int = 1813
    RADIUS_COA_PORT: int = 3799
    RADIUS_SECRET: str = "testing123"
    RADIUS_COA_SECRET: str = "coa_secret"
    RADIUS_TIMEOUT: int = 5
    RADIUS_RETRIES: int = 3
    
    # RADIUS Dynamic Clients (SQL)
    RADIUS_SQL_ENABLED: bool = True
    RADIUS_SQL_READ_CLIENTS: bool = True

    # =========================================================================
    # MIKROTIK API
    # =========================================================================
    MIKROTIK_API_PORT: int = 8728
    MIKROTIK_API_SSL_PORT: int = 8729
    MIKROTIK_API_TIMEOUT: int = 10
    MIKROTIK_USE_SSL: bool = True
    MIKROTIK_VERIFY_SSL: bool = False

    # =========================================================================
    # CAPTIVE PORTAL
    # =========================================================================
    PORTAL_DOMAIN: str = "hotspot-platform.com"
    PORTAL_SSL_ENABLED: bool = True
    PORTAL_CUSTOM_DOMAINS_ENABLED: bool = True
    PORTAL_SESSION_TIMEOUT: int = 3600
    PORTAL_RATE_LIMIT: int = 30  # requests per minute per IP

    # =========================================================================
    # VOUCHER GENERATION
    # =========================================================================
    VOUCHER_CODE_LENGTH: int = 10
    VOUCHER_CODE_CHARSET: str = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # No ambiguous chars
    VOUCHER_BATCH_MAX_SIZE: int = 50000
    VOUCHER_DEFAULT_VALIDITY_DAYS: int = 30

    # =========================================================================
    # FILE STORAGE (S3/MinIO)
    # =========================================================================
    STORAGE_TYPE: str = "local"  # local, s3, minio
    STORAGE_LOCAL_PATH: str = "/app/storage"
    STORAGE_S3_ENDPOINT: Optional[str] = None
    STORAGE_S3_BUCKET: Optional[str] = None
    STORAGE_S3_ACCESS_KEY: Optional[str] = None
    STORAGE_S3_SECRET_KEY: Optional[str] = None
    STORAGE_S3_REGION: str = "us-east-1"
    STORAGE_CDN_URL: Optional[str] = None

    # =========================================================================
    # CELERY (Background Tasks)
    # =========================================================================
    CELERY_BROKER_URL: str = "redis://redis:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/2"
    CELERY_TASK_ALWAYS_EAGER: bool = False
    CELERY_TASK_EAGER_PROPAGATES: bool = False
    CELERY_WORKER_PREFETCH_MULTIPLIER: int = 4
    CELERY_TASK_ACKS_LATE: bool = True
    CELERY_WORKER_MAX_TASKS_PER_CHILD: int = 1000

    # =========================================================================
    # MONITORING
    # =========================================================================
    SENTRY_DSN: Optional[str] = None
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1
    PROMETHEUS_METRICS_ENABLED: bool = True
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"  # json, console

    # =========================================================================
    # FEATURE FLAGS
    # =========================================================================
    FEATURE_MULTI_ADMIN: bool = True
    FEATURE_API_ACCESS: bool = True
    FEATURE_WEBHOOKS: bool = True
    FEATURE_CUSTOM_BRANDING: bool = True
    FEATURE_ADVANCED_ANALYTICS: bool = True
    FEATURE_WHITE_LABEL: bool = True

    # =========================================================================
    # TENANT LIMITS (Defaults, overridden by plan)
    # =========================================================================
    DEFAULT_MAX_ROUTERS: int = 5
    DEFAULT_MAX_LOCATIONS: int = 3
    DEFAULT_MAX_PACKAGES: int = 10
    DEFAULT_MAX_VOUCHERS_PER_MONTH: int = 10000
    DEFAULT_MAX_CONCURRENT_USERS: int = 500

    # =========================================================================
    # COMPUTED PROPERTIES
    # =========================================================================
    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT == "development"
    
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


@lru_cache()
def get_settings() -> Settings:
    return Settings()


# Export for convenience
settings = get_settings()