# =============================================================================
# HOTSPOT PLATFORM - MULTI-TENANT CLOUD HOTSPOT MANAGEMENT PLATFORM
# =============================================================================
#
# Production-ready multi-tenant hotspot management platform with:
# - FreeRADIUS 3.0+ with PostgreSQL backend
# - Multi-tenant subscription management
# - MikroTik NAS integration
# - Voucher generation & management
# - Stripe/Paddle billing webhooks
# - Captive portal with tenant branding
# - Superadmin & Tenant admin dashboards
#
# =============================================================================

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                            EXTERNAL CLIENTS                                   │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────┐  │
│  │  MikroTik   │  │  End Users  │  │  Stripe/    │  │  Superadmin/        │
│  │  NAS/Routers│◄─┤  (Captive   │  │  Paddle     │  │  Tenant Admins      │  │
│  │  (RADIUS)   │  │   Portal)   │  │  (Webhooks) │  │  (Web UI)           │  │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └──────────┬──────────┘  │
└─────────┼────────────────┼────────────────┼─────────────────────┼─────────────┘
          │                │                │                     │
          ▼                ▼                ▼                     ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                            NGINX REVERSE PROXY                                │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────┐  │
│  │  admin.     │  │  portal.    │  │  api.       │  │  webhook.           │  │
│  │  domain.com │  │  domain.com │  │  domain.com │  │  domain.com         │  │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └──────────┬──────────┘  │
└─────────┼────────────────┼────────────────┼─────────────────────┼─────────────┘
          │                │                │                     │
          ▼                ▼                ▼                     ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          BACKEND SERVICES                                     │
│  ┌─────────────────────┐  ┌─────────────────────┐  ┌─────────────────────┐  │
│  │   FastAPI App       │  │   Celery Workers    │  │   FreeRADIUS        │  │
│  │   (API + Admin UI)  │  │   (Background Jobs) │  │   (RADIUS/CoA)      │  │
│  └──────────┬──────────┘  └──────────┬──────────┘  └──────────┬──────────┘  │
└─────────────┼─────────────────────────┼─────────────────────────┼─────────────┘
              │                         │                         │
              ▼                         ▼                         ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                            DATA LAYER                                         │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────────────┐  │
│  │   PostgreSQL    │  │     Redis       │  │   File Storage              │  │
│  │   (Primary DB)  │  │   (Cache/Queue) │  │   (Local/S3)                │  │
│  └─────────────────┘  └─────────────────┘  └─────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Quick Start

### Prerequisites

- Docker 24+ and Docker Compose 2.20+
- Domain name with DNS configured
- SSL certificates (Let's Encrypt via Certbot included)
- 4GB+ RAM, 2+ CPU cores recommended

### 1. Clone and Configure

```bash
git clone <repository>
cd hotspot-platform

# Copy environment template
cp .env.example .env

# Edit .env with your configuration
nano .env
```

### 2. Required Environment Variables

```bash
# Database
POSTGRES_PASSWORD=secure_password_here
POSTGRES_DB=hotspot
POSTGRES_USER=hotspot

# Redis
REDIS_PASSWORD=secure_redis_password

# FreeRADIUS
RADIUS_SECRET=your_radius_secret_min_16_chars
COA_SECRET=your_coa_secret_min_16_chars

# Application
SECRET_KEY=your_32_byte_hex_secret_key
ADMIN_DOMAIN=admin.yourdomain.com
PORTAL_DOMAIN=portal.yourdomain.com
API_DOMAIN=api.yourdomain.com
CERTBOT_EMAIL=admin@yourdomain.com

# Payment (choose one or both)
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
PADDLE_API_KEY=...
PADDLE_WEBHOOK_SECRET=...

# Email
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=noreply@example.com
SMTP_PASSWORD=your_smtp_password

# Superadmin (created on first run)
SUPERADMIN_EMAIL=admin@yourdomain.com
SUPERADMIN_PASSWORD=ChangeMe123!
```

### 3. Deploy

```bash
# Start all services
docker compose up -d

# View logs
docker compose logs -f

# Check status
docker compose ps
```

### 4. Verify Deployment

```bash
# Check health endpoints
curl https://admin.yourdomain.com/health
curl https://api.yourdomain.com/health
curl https://portal.yourdomain.com/health

# Check RADIUS
radtest testuser testpass localhost:1812 0 testing123
```

### 5. Access Admin UI

Navigate to `https://admin.yourdomain.com` and login with:
- Email: `SUPERADMIN_EMAIL` from .env
- Password: `SUPERADMIN_PASSWORD` from .env

**⚠️ Change the default password immediately!**

## Service Architecture

### PostgreSQL (Primary Database)
- **Port**: 5432 (internal)
- **Volume**: `postgres_data`
- **Features**: 
  - Multi-tenant schema with row-level security
  - Materialized views for RADIUS performance
  - Partitioned tables for accounting data
  - Automated backups via pg_dump cron

### Redis (Cache & Queue)
- **Port**: 6379 (internal)
- **Volume**: `redis_data`
- **Features**:
  - Session storage
  - Celery broker/result backend
  - Rate limiting counters
  - Materialized view cache

### FreeRADIUS (AAA Server)
- **Ports**: 1812/udp (auth), 1813/udp (acct), 3799/udp (CoA)
- **Volume**: `freeradius_config`, `freeradius_logs`
- **Features**:
  - PostgreSQL-backed user storage
  - Multi-tenant SQL queries with subscription validation
  - Dynamic CoA for session management
  - MikroTik-Rate-Limit attribute generation
  - Health check endpoint

### Backend API (FastAPI)
- **Port**: 8000 (internal)
- **Workers**: 4 Gunicorn + Uvicorn workers
- **Features**:
  - RESTful API with OpenAPI docs
  - JWT authentication with tenant scoping
  - Superadmin & Tenant role-based access
  - MikroTik API integration
  - Voucher batch generation (async)
  - Stripe/Paddle webhook handlers
  - Background tasks via Celery

### Celery Workers (Background Tasks)
- **Queues**: default, vouchers, nas, billing, notifications, maintenance
- **Features**:
  - Voucher batch generation
  - NAS device synchronization
  - Subscription expiry handling
  - Email notifications
  - Materialized view refresh (30s interval)
  - Expired data cleanup

### Nginx (Reverse Proxy & SSL)
- **Ports**: 80, 443
- **Volumes**: `nginx_conf`, `certbot_www`, `letsencrypt`
- **Features**:
  - SSL termination with Let's Encrypt
  - Rate limiting per endpoint
  - Security headers (HSTS, CSP, etc.)
  - WebSocket support
  - SPA routing for admin/portal
  - Separate server blocks per domain

### Certbot (SSL Automation)
- **Auto-renewal**: Daily cron at 00:00 and 12:00
- **Webroot**: `/var/www/certbot`
- **Staging**: Set `CERTBOT_STAGING=1` for testing

## API Documentation

Once deployed, access interactive API docs:
- **Swagger UI**: `https://api.yourdomain.com/docs`
- **ReDoc**: `https://api.yourdomain.com/redoc`

### Key Endpoints

#### Superadmin
```
GET    /api/superadmin/tenants              # List all tenants
POST   /api/superadmin/tenants              # Create tenant
GET    /api/superadmin/tenants/{id}         # Get tenant details
PATCH  /api/superadmin/tenants/{id}         # Update tenant
DELETE /api/superadmin/tenants/{id}         # Delete tenant
POST   /api/superadmin/tenants/{id}/suspend # Suspend tenant
POST   /api/superadmin/tenants/{id}/plans   # Create plan for tenant
GET    /api/superadmin/analytics/overview   # Platform analytics
GET    /api/superadmin/system/health        # System health check
```

#### Tenant Admin
```
GET    /api/tenant/profile                  # Tenant profile
PATCH  /api/tenant/profile                  # Update profile
GET    /api/tenant/dashboard/stats          # Dashboard statistics
GET    /api/tenant/nas                      # List NAS devices
POST   /api/tenant/nas                      # Register NAS
GET    /api/tenant/nas/{id}                 # Get NAS details
PATCH  /api/tenant/nas/{id}                 # Update NAS
DELETE /api/tenant/nas/{id}                 # Delete NAS
POST   /api/tenant/nas/{id}/sync            # Sync NAS config
GET    /api/tenant/packages                 # List packages
POST   /api/tenant/packages                 # Create package
PATCH  /api/tenant/packages/{id}            # Update package
DELETE /api/tenant/packages/{id}            # Delete package
GET    /api/tenant/vouchers                 # List vouchers
POST   /api/tenant/vouchers/generate        # Generate vouchers
POST   /api/tenant/vouchers/export          # Export vouchers
GET    /api/tenant/users                    # List users
GET    /api/tenant/usage                    # Usage analytics
```

#### Webhooks
```
POST   /api/webhooks/stripe                 # Stripe events
POST   /api/webhooks/paddle                 # Paddle events
```

#### Captive Portal
```
GET    /portal/                             # Portal landing
POST   /portal/api/login                    # Voucher/login
GET    /portal/api/status                   # Session status
POST   /portal/api/logout                   # Logout
```

## Database Schema

### Core Tables
- `tenants` - Multi-tenant organizations
- `tenant_subscriptions` - SaaS billing subscriptions
- `hotspot_packages` - Bandwidth/session packages
- `vouchers` - Prepaid access codes
- `users` - Platform users (superadmin, tenant_admin, radius_user)
- `nas_devices` - MikroTik routers/NAS
- `radius_sessions` - Active RADIUS sessions
- `radius_accounting` - Accounting records (partitioned monthly)

### FreeRADIUS Tables
- `radcheck` / `radreply` / `radusergroup` - User attributes
- `radgroupcheck` / `radgroupreply` - Group attributes
- `radacct` - Accounting (partitioned)
- `radpostauth` - Post-auth logging
- `nas` - NAS clients (synced from `nas_devices`)

### Materialized Views (Refreshed every 30s)
- `tenant_active_subscriptions_mv` - Active tenant subscriptions
- `tenant_nas_clients_mv` - NAS clients with secrets
- `tenant_radcheck_mv` - Valid user credentials
- `tenant_radreply_mv` - User reply attributes
- `tenant_radgroupreply_mv` - Group reply attributes

## RADIUS Authorization Logic

The critical `authorize_check_query` validates **both** user status AND tenant subscription in a **single query**:

```sql
-- Returns empty set if user invalid OR tenant subscription expired/suspended
-- Result: instant Access-Reject with zero latency
SELECT 
    u.id, u.username, u.password, u.is_active,
    t.id as tenant_id, t.is_active as tenant_active,
    ts.status as subscription_status,
    ts.current_period_end,
    p.name as package_name,
    p.download_speed, p.upload_speed,
    p.session_timeout, p.idle_timeout,
    p.simultaneous_use, p.volume_limit_mb
FROM tenant_active_subscriptions_mv ts
JOIN tenants t ON t.id = ts.tenant_id
JOIN users u ON u.tenant_id = t.id
JOIN hotspot_packages p ON p.id = u.package_id
WHERE u.username = '%{SQL-User-Name}'
  AND u.is_active = true
  AND t.is_active = true
  AND ts.status = 'active'
  AND ts.current_period_end > NOW()
  AND (p.volume_limit_mb IS NULL OR u.volume_used_mb < p.volume_limit_mb)
```

## MikroTik Integration

### NAS Registration (Tenant Side)
1. Tenant adds NAS in dashboard with IP, secret, name
2. System pushes to FreeRADIUS `nas` table via materialized view
3. FreeRADIUS accepts RADIUS requests from NAS IP/secret

### Dynamic Rate Limiting
Packages define `download_speed` / `upload_speed` (e.g., "10M", "512k")
System generates `MikroTik-Rate-Limit` attribute:
```
MikroTik-Rate-Limit = "10M/5M 20M/10M 30/60 60/60 8/8"
                    =  "rx-rate/tx-rate burst-rx/burst-tx burst-threshold/burst-time priority/idle-timeout"
```

### CoA (Change of Authorization)
- Disconnect user: `POST /api/tenant/users/{id}/disconnect`
- Update rate limit: `POST /api/tenant/users/{id}/rate-limit`
- Triggered automatically on voucher expiry, subscription change

## Voucher System

### Generation
```json
POST /api/tenant/vouchers/generate
{
  "package_id": "uuid",
  "quantity": 100,
  "prefix": "VIP",
  "length": 8,
  "validity_days": 30,
  "custom_fields": {"location": "lobby"}
}
```

### Format
- Alphanumeric: `VIP-A7K9M2X4`
- Batch export: CSV, PDF (printable cards)
- Unique constraint per tenant

### Validation Flow
1. User enters voucher on captive portal
2. Portal calls `/portal/api/login` with voucher code
3. Backend validates against `vouchers` table
4. Creates/updates RADIUS user in `radcheck`/`radreply`
5. Returns session token for auto-login

## Billing & Subscriptions

### Stripe Webhook Events Handled
- `customer.subscription.created` → Create `tenant_subscription`
- `customer.subscription.updated` → Update status, period
- `customer.subscription.deleted` → Mark cancelled
- `invoice.payment_failed` → Set `past_due`
- `invoice.payment_succeeded` → Reactivate if `past_due`

### Subscription States
| State | RADIUS Access | Admin Access |
|-------|--------------|--------------|
| `active` | ✅ Full | ✅ Full |
| `trialing` | ✅ Full | ✅ Full |
| `past_due` | ❌ Blocked | ✅ Read-only |
| `canceled` | ❌ Blocked | ❌ Blocked |
| `unpaid` | ❌ Blocked | ❌ Blocked |

### Expiry Handling (Automated)
1. Celery task runs every 5 min: `check_expired_subscriptions`
2. Finds subscriptions where `current_period_end < NOW()` and status != `canceled`
3. Updates status to `expired` / `past_due`
4. Triggers CoA disconnect for all tenant NAS devices
5. Sends notification email to tenant admin

## Monitoring & Maintenance

### Health Checks
```bash
# All services
docker compose ps

# Individual
curl http://localhost:8000/health          # Backend
curl http://localhost:1812/health          # FreeRADIUS (radclient)
redis-cli -a $REDIS_PASSWORD ping          # Redis
pg_isready -h localhost -U hotspot         # PostgreSQL
```

### Logs
```bash
# All services
docker compose logs -f

# Specific service
docker compose logs -f backend
docker compose logs -f freeradius
docker compose logs -f nginx
```

### Backup
```bash
# Database backup
docker compose exec postgres pg_dump -U hotspot hotspot > backup_$(date +%F).sql

# Full backup (DB + volumes)
./scripts/backup.sh
```

### Updates
```bash
# Pull latest images
docker compose pull

# Rebuild backend
docker compose build backend

# Rolling restart
docker compose up -d --force-recreate
```

## Security Considerations

### Network
- All inter-service communication on private Docker network
- Only Nginx exposes ports 80/443 to host
- RADIUS UDP ports only accessible to whitelisted NAS IPs (via firewall)

### Application
- JWT tokens with short expiry (15min access, 7d refresh)
- Password hashing: Argon2id
- Rate limiting on all auth endpoints
- CORS restricted to configured domains
- Security headers on all responses

### Database
- Row-level security on tenant tables
- Parameterized queries only (SQLAlchemy ORM)
- Read replicas for analytics queries

### FreeRADIUS
- Strong shared secrets (32+ chars)
- CoA secret separate from RADIUS secret
- TLS for RadSec (if enabled)

## Scaling Guidelines

| Component | Vertical Scale | Horizontal Scale |
|-----------|---------------|------------------|
| PostgreSQL | Increase CPU/RAM, tune `shared_buffers` | Read replicas, partitioning |
| Redis | Increase `maxmemory` | Redis Cluster (sharding) |
| Backend | Increase Gunicorn workers | Multiple replicas behind LB |
| Celery | Increase concurrency | More workers per queue |
| FreeRADIUS | Increase `max_requests` | Multiple instances + load balancer |
| Nginx | Worker processes = CPU cores | Multiple instances + DNS LB |

## Troubleshooting

### RADIUS Authentication Fails
```bash
# Test with radtest
radtest username password localhost:1812 0 testing123

# Check FreeRADIUS logs
docker compose logs freeradius -f

# Debug query
docker compose exec freeradius radclient -x localhost:1812 status testing123
```

### Certificate Issues
```bash
# Check certbot logs
docker compose logs certbot

# Force renewal
docker compose run --rm certbot certbot renew --force-renewal

# Check nginx config
docker compose exec nginx nginx -t
```

### Database Connection Issues
```bash
# Check PostgreSQL logs
docker compose logs postgres

# Test connection
docker compose exec backend python -c "from app.db.session import engine; print(engine.pool.status())"
```

## Development

### Local Development
```bash
# Start dev environment
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d

# Run tests
docker compose exec backend pytest

# Run migrations
docker compose exec backend alembic upgrade head

# Create migration
docker compose exec backend alembic revision --autogenerate -m "description"
```

### Project Structure
```
hotspot-platform/
├── backend/                 # FastAPI application
│   ├── app/
│   │   ├── api/            # API routes
│   │   ├── core/           # Config, security, celery
│   │   ├── db/             # Database session
│   │   ├── models/         # SQLAlchemy models
│   │   ├── schemas/        # Pydantic schemas
│   │   ├── services/       # Business logic
│   │   ├── tasks/          # Celery tasks
│   │   └── scripts/        # Utility scripts
│   ├── Dockerfile
│   └── requirements.txt
├── freeradius/              # FreeRADIUS config
│   ├── Dockerfile
│   ├── mods-available/
│   ├── mods-config/
│   └── radiusd.conf
├── nginx/                   # Nginx config
│   ├── nginx.conf
│   └── conf.d/
├── scripts/                 # Deployment scripts
├── docker-compose.yml
├── docker-compose.dev.yml
├── .env.example
└── README.md
```

## License

Proprietary - All rights reserved.

## Support

For issues and feature requests, contact: support@yourdomain.com