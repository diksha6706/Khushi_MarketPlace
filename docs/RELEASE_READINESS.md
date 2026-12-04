# KHUSHI Diamond Exchange — Release Readiness & Operations Guide

## 1. Production Environment Checklist

### Backend (`backend/.env` / Secrets Manager)
- `APP_ENV=production` (automatically enforces `Secure=true` on refresh cookies, disables `/docs`, `/redoc`, and `/api/v1/openapi.json`, and activates strict startup config validation).
- `DATABASE_URL`: PostgreSQL 16+ TLS connection string pointing to production DB.
- `JWT_SECRET_KEY`: Cryptographically random secret (`>= 32` characters, no placeholder strings).
- `CORS_ORIGINS`: Exact comma-separated HTTPS frontend origins (e.g., `https://exchange.khushi.in`). Wildcards (`*`) are rejected in production.
- `S3_BUCKET_NAME`: Private S3/MinIO bucket with public access blocked.
- `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`: Required together for custom S3/MinIO endpoints; for AWS S3 with IAM instance roles, omit `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, and `S3_SECRET_KEY`.
- `PAYMENT_PROVIDER=disabled` (explicitly set or automatically defaulted to `disabled` whenever `APP_ENV=production`; setting `PAYMENT_PROVIDER=sandbox` in production fails fast at startup).
- `PAYMENT_WEBHOOK_SECRET`: Optional webhook HMAC secret in development/test (falls back to a non-production sandbox string only outside production); has **no default** in production and must come from Secrets Manager once a live gateway is integrated.
- `PAYMENT_WEBHOOK_TOLERANCE_SECONDS`: Replay tolerance window for webhook signatures (default `300` seconds; validated bounds `30–3600`).

### Frontend (`frontend/.env.production`)
- `NEXT_PUBLIC_API_BASE_URL`: Production HTTPS API base URL passed cleanly as a Docker build argument (`https://api.khushi.in/api/v1`).
- `NEXT_PUBLIC_DEFAULT_CURRENCY=INR`
- `NEXT_PUBLIC_SITE_URL`: Canonical public frontend URL for `sitemap.xml` and `robots.txt` (e.g., `https://exchange.khushi.in`).
- `INTERNAL_API_BASE_URL`: Server-side internal API base URL for Next.js SSR metadata and dynamic sitemap generation (e.g., `http://backend:8000/api/v1` in Docker).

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
- HTTP API responses include `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, and `Content-Security-Policy` (plus HSTS in production); Next.js responses set matching `Content-Security-Policy`, `Permissions-Policy`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and production HSTS via `next.config.mjs`.
- Upload validation runs `NoopMalwareScanner` (EICAR byte guard only) during file byte checks; production deployments must attach a dedicated signature/heuristic AV daemon (e.g., ClamAV).
- In-process auth rate limiting respects `TRUSTED_PROXY_HOSTS` per worker; multi-worker horizontal scaling requires a shared Redis rate-limit store.
- Unhandled server errors return structured JSON `500` with `request_id` while keeping tracebacks in server logs only.

---

## 4. Stage 5.2.1 & 5.2.2 Orders & Payments Architecture (Implemented Controls vs. Limits)

### Production Fail-Closed Behavior & Sandbox Restrictions
- **Production default:** `Settings.payment_provider_effective` resolves to `"disabled"` (`DisabledPaymentProvider`) when `APP_ENV=production` and `PAYMENT_PROVIDER` is unset.
- **Sandbox prohibition:** `Settings.validate_production_ready()` rejects `PAYMENT_PROVIDER=sandbox` with `ValueError`, and `SandboxPaymentProvider.__init__` raises `RuntimeError` if instantiated under `APP_ENV=production`.
- **Fail-closed runtime endpoints:** Under `DisabledPaymentProvider`, payment initiation, out-of-band reconciliation, refund dispatch, and incoming webhook processing reject requests cleanly with `503 Service Unavailable`. Read-only `GET /orders/{order_id}/payments` remains available for order status inspection and safe lazy expiry reconciliation.
- **No client-side simulation shortcuts:** No client or admin endpoint can mark an attempt as `CAPTURED`, `AUTHORIZED`, `FAILED`, `CANCELLED`, or `REFUNDED` directly; state changes occur only via verified HMAC-signed webhooks or authenticated provider reconciliation against the active `PaymentProvider` adapter.

### Webhook Security, Replay Protection & Identifier Consistency
- **Raw-body HMAC verification before DB writes:** Incoming webhooks (`POST /api/v1/payments/webhooks/{provider_name}`) check environment/provider enablement, enforce a `256 KB` body limit (`413` if exceeded), and verify `X-Khushi-Signature` HMAC over unmodified raw body bytes before acquiring connections or writing to PostgreSQL.
- **Replay & deduplication:** Enforces `PAYMENT_WEBHOOK_TOLERANCE_SECONDS` timestamp bounds (`401` on stale/future/invalid signatures), unique `(provider, provider_event_id)` deduplication (`PaymentWebhookEvent`), SHA-256 `payload_sha256` equality (`409` if replayed with altered payload), allowlisted payload sanitization (stripping PAN/CVV/PIN/token keys), and external monetary `Decimal` validation (`NaN`, `Infinity`, non-positive, >2dp, or `Numeric(14,2)` overflow rejected with `422`).
- **Strict identifier consistency:** Under canonical row locks (`Diamond -> Order -> SupplierOrder -> InventoryReservation -> PaymentAttempt -> PaymentRefund`), `attempt_id`, `provider_order_id`, and `provider_payment_id` are cross-checked against the locked `PaymentAttempt` and cross-attempt uniqueness constraints. Conflicts persist `PaymentWebhookProcessingStatus.FAILED` (`payment_webhook_identifier_mismatch` audit log) with zero payment/order/inventory mutation; missing payment/refund targets persist `UNMATCHED` (never `PROCESSED`).

### Initiation, Retries, Void/Cancellation, Late Capture & Refund Recovery
- **Payment initiation & retries:** Server derives authoritative order total and currency from `Order` (two-phase execution: advisory lock + short DB tx creates `INITIATED` attempt -> provider call with zero DB locks -> short commit to `PENDING_CUSTOMER_ACTION`). Replays check `PENDING_PAYMENT` and unexpired `reservation_expires_at` first. Retryable provider timeouts preserve `INITIATED` so same-key retry or `POST /orders/{order_id}/payments/reconcile` recovers safely without creating duplicate provider intents.
- **Reconciliation:** `POST /orders/{order_id}/payments/reconcile` executes `provider.fetch_payment_status` strictly outside DB locks, validates identifier consistency under canonical locks (`409` + audit log on mismatch), and converges `pending`, `authorized`, `captured`, `failed`, and `cancelled` states.
- **Cancellation & void handling:** Verified `payment.cancelled` / `payment.voided` webhooks and `"cancelled"` reconciliation responses transition only `INITIATED`, `PENDING_CUSTOMER_ACTION`, or `AUTHORIZED` attempts to `CANCELLED`, set order payment status to `FAILED` only if no other protected attempt (`CAPTURED`, `CAPTURE_ANOMALY`, `AUTHORIZED`, `INITIATED`, `PENDING_CUSTOMER_ACTION`) exists, never downgrade `CAPTURED` / `CAPTURE_ANOMALY` / `EXPIRED`, and unblock buyer payment retry, expiry, or cancellation.
- **Late capture & capture-after-void recovery:** Late capture after reservation expiry creates an idempotent `PaymentRefund` (`PENDING`) and dispatches automatically post-commit without consuming stock. Capture arriving on an unexpired cancelled/voided attempt releases `ACTIVE` reservations (`quantity_reserved` decremented, `quantity_available` untouched), marks the attempt `CAPTURE_ANOMALY` and order `REQUIRES_REFUND` / `CAPTURE_MISMATCH`, and opens `PaymentRefund(REQUIRES_MANUAL_INTERVENTION)`.
- **Refund dispatch & manual intervention:** Admin refund dispatch (`POST /api/v1/admin/payments/refunds/{refund_id}/dispatch`) uses lease-protected two-phase execution (`PROCESSING` + `last_dispatched_at` lease), rechecks `provider.fetch_refund_status` before `create_refund` when recovering retry/stale-lease attempts, and requires `confirm_anomaly_refund=true` for `REQUIRES_MANUAL_INTERVENTION` refunds.

---

## 5. Stage 5.2.3 Financial Ledger, Settlements & Platform Controls

- **PostgreSQL-enforced double-entry ledger:** `LedgerTransaction` + `LedgerEntry` (`Numeric(14,2)`) enforce zero-sum balance via deferrable constraint trigger (`khushi_assert_ledger_transaction_balanced`) and append-only immutability via row triggers (`khushi_prevent_ledger_mutation`).
- **Commission snapshots & settlement lifecycle:** Commission rates (`CommissionConfig`) are snapshotted per `OrderItem` / `SupplierOrder` at checkout; `SettlementBatch` transitions (`pending_approval -> approved -> processing -> settled / failed / cancelled`) are idempotent and row-locked against double settlement.
- **Notifications, Email & Security Hardening:** Persistent in-app `Notification` inbox (`/api/v1/notifications`), `DisabledEmailProvider` in production / `DevMemoryEmailProvider` in dev & test (`EmailDeliveryLog`), active session list/revocation (`/auth/sessions`), password rotation (`/auth/change-password`), in-process auth rate limiting, and `NoopMalwareScanner` / `sweep_orphan_storage_keys`.
- **Razorpay structural adapter:** `RazorpayPaymentProvider` supports live HMAC webhook and payment verification when configured, while staying fail-closed in production without `PAYMENT_LIVE_MODE_ENABLED=true` and full gateway secrets (`PAYMENT_PROVIDER` defaults to `disabled`).

## 6. Remaining Operational / Production Prerequisites Before Go-Live

- **External Gateway & Banking Activation:** Enable `PAYMENT_PROVIDER=razorpay`, `PAYMENT_LIVE_MODE_ENABLED=true`, and live Secrets Manager credentials only after merchant onboarding; replace `manual_bank_transfer_stub` payout execution when automated bank payout rails are contracted.
- **External Email / Antivirus / Infrastructure:** Configure managed SMTP/SES email transport, deploy ClamAV/external antivirus daemon alongside `MalwareScanner` if required beyond `NoopMalwareScanner`, configure AWS S3 + managed PostgreSQL TLS + WAF/CDN.
- **Editorial Photography Replacement:** Replace temporary assets in `frontend/public/images/placeholders/*.jpg` with final studio diamond photography prior to public launch.
