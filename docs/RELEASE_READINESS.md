# KHUSHI Diamond Exchange — Release Readiness & Operations Guide

## 1. Production Environment Checklist

### Backend (`backend/.env` / Secrets Manager)
- `APP_ENV=production` (automatically enforces `Secure=true` on refresh cookies, disables `/docs`, `/redoc`, and `/api/v1/openapi.json`, and activates strict startup config validation).
- `DATABASE_URL`: PostgreSQL 16+ TLS connection string pointing to production DB.
- `JWT_SECRET_KEY`: Cryptographically random secret (`>= 32` characters, no placeholder strings).
- `CORS_ORIGINS`: Exact comma-separated HTTPS frontend origins (e.g., `https://exchange.khushi.in`). Wildcards (`*`) are rejected in production.
- `S3_BUCKET_NAME`: Private S3/MinIO bucket with public access blocked.
- `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`: Required together for custom S3/MinIO endpoints; for AWS S3 with IAM instance roles, omit `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, and `S3_SECRET_KEY`.

### Frontend (`frontend/.env.production`)
- `NEXT_PUBLIC_API_BASE_URL`: Production HTTPS API base URL (e.g., `https://api.khushi.in/api/v1`).
- `NEXT_PUBLIC_DEFAULT_CURRENCY=INR`

---

## 2. Database Migration & Backup Runbook

### Pre-Deployment Backup
```bash
pg_dump --format=custom --no-owner --no-privileges \
  --file="khushi_backup_$(date -u +%Y%m%dT%H%M%SZ).dump" \
  "$DATABASE_URL"
```

### Apply Migrations Safely
```bash
cd backend
alembic current
alembic upgrade head
```

### Restore Verification (Staging / Isolated DB Only)
```bash
pg_restore --clean --if-exists --no-owner --no-privileges \
  --dbname="$STAGING_DATABASE_URL" \
  khushi_backup_TIMESTAMP.dump
```

---

## 3. Private Storage & Security Controls
- All corporate KYC, supplier KYC, diamond certificates, and diamond media are stored in a private bucket (`S3_BUCKET_NAME`) and served exclusively via short-lived presigned URLs (`PRESIGNED_URL_EXPIRE_SECONDS=300`).
- HTTP responses include `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin`.
- Unhandled server errors return structured JSON `500` with `request_id` while keeping tracebacks in server logs only.

---

## 4. Deferred Scope (Not Yet Built for Production)
- **Phase 4 / Post-Phase 4 UI & Commerce:**
  - Supplier Verification Portal UI, Supplier Diamond Inventory UI, Admin Diamond Moderation UI, and `/diamonds/[id]` detail page.
  - Multi-supplier Order, Cart, Checkout, and Live Payment Gateway integrations.
  - Production transactional email provider (SMTP/SES) for verification & order notifications.
- **Temporary Placeholder Photography:**
  - `frontend/public/images/placeholders/*.jpg` contains 6 temporary editorial placeholder assets to be replaced with studio photography before public launch.
