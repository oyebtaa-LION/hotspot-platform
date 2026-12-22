"""
Hotspot Platform - Main Application Entry Point
FastAPI application factory with lifespan management
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html

from app.core.config import settings
from app.db.session import init_db, close_db
from app.api.routes import (
    superadmin_router, tenant_router, webhook_router,
    portal_router, public_router
)
from app.api.guest_selfcare import router as guest_selfcare_router
from app.api.pms import router as pms_router
from app.api.marketing import router as marketing_router
from app.api.mobile_money import router as mobile_money_router
from app.api.provider_checkout import router as provider_checkout_router
from app.api.provider_webhooks import router as provider_webhooks_router
from app.api.accounting_enrichment import router as accounting_enrichment_router
from app.api.superadmin_accounts import router as superadmin_accounts_router


# Global templates instance
templates = Jinja2Templates(directory="app/templates")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager"""
    # Startup
    await init_db()
    
    # Initialize Redis connection
    import redis.asyncio as redis
    app.state.redis = redis.from_url(
        settings.REDIS_URL,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
        decode_responses=True,
    )
    
    # Initialize background tasks
    # await start_background_tasks(app)
    
    yield
    
    # Shutdown
    await close_db()
    await app.state.redis.close()


def create_app() -> FastAPI:
    """Create and configure FastAPI application"""
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Multi-tenant Cloud Hotspot Management Platform API",
        docs_url=None,
        redoc_url=None,
        openapi_url=settings.OPENAPI_URL,
        lifespan=lifespan,
    )
    
    # CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=settings.CORS_ALLOW_METHODS,
        allow_headers=settings.CORS_ALLOW_HEADERS,
    )
    
    # Custom middleware
    # app.add_middleware(RequestLoggingMiddleware)
    # app.add_middleware(RateLimitMiddleware)
    
    # Include routers
    app.include_router(superadmin_router)
    app.include_router(tenant_router)
    app.include_router(webhook_router)
    app.include_router(portal_router)
    app.include_router(guest_selfcare_router)
    app.include_router(pms_router)
    app.include_router(marketing_router)
    app.include_router(mobile_money_router)
    app.include_router(provider_checkout_router)
    app.include_router(provider_webhooks_router)
    app.include_router(accounting_enrichment_router)
    app.include_router(superadmin_accounts_router)
    app.include_router(public_router)
    
    # Static files
    app.mount("/static", StaticFiles(directory="app/static"), name="static")
    
    # Store templates in app state
    app.state.templates = templates

    @app.get("/health", tags=["Health"])
    async def health() -> dict:
        return {"status": "ok", "service": settings.APP_NAME, "version": settings.APP_VERSION}

    if settings.DOCS_URL:
        @app.get(settings.DOCS_URL, include_in_schema=False)
        async def swagger_ui():
            return get_swagger_ui_html(
                openapi_url=f"/api{settings.OPENAPI_URL}",
                title=f"{settings.APP_NAME} - Swagger UI",
            )

    if settings.REDOC_URL:
        @app.get(settings.REDOC_URL, include_in_schema=False)
        async def redoc_ui():
            return get_redoc_html(
                openapi_url=f"/api{settings.OPENAPI_URL}",
                title=f"{settings.APP_NAME} - ReDoc",
            )
    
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