# KHUSHI — Diamond Marketplace

A production-oriented B2C & B2B diamond marketplace built with Next.js (JavaScript + Tailwind CSS), FastAPI, SQLAlchemy 2.0 (synchronous sessions), PostgreSQL, Alembic, and private S3-compatible document storage (MinIO locally, AWS S3 in production).

## Architecture Highlights & Core Invariants

1. **Multi-Certificate Diamonds:** Each diamond supports multiple laboratory certificates (`diamond_certifications` as a one-to-many relationship).
2. **Multi-Supplier Orders & Sub-Orders:** Buyer checkouts create one parent `order` split into supplier-wise `supplier_orders` for independent fulfilment and tracking.
3. **Separated Payment Reconciliation & Supplier Settlement:** Parent-order payment reconciliation (including partial payments, refunds, and failed payment attempts) is strictly decoupled from `supplier_orders` settlement and `commission_ledger`.
4. **Currency & Monetary Precision:** All monetary values use `NUMERIC` / `Decimal` (never floating-point). `INR` is the default currency, with one currency enforced per checkout in the initial MVP.
5. **Concurrency Safety:** Inventory reservations, order state transitions, and payment webhook/reconciliation updates run inside PostgreSQL transactions using canonical row-level lock ordering (`Diamond -> Order -> SupplierOrder -> InventoryReservation -> PaymentAttempt -> PaymentRefund`), with zero external provider calls inside DB locks.
6. **Payment Abstraction & Double-Entry Finance (Stages 5.2.2 & 5.2.3):** Gateway orchestration sits behind `PaymentProvider` (`DisabledPaymentProvider` by default in production, `SandboxPaymentProvider` in dev/test, plus structural `RazorpayPaymentProvider`). Stage 5.2.3 adds immutable PostgreSQL trigger-verified double-entry ledger accounts/entries, configurable commission rules & order item snapshots, supplier fulfilment progression, settlement batch approval/payout workflows, persistent notifications + email delivery audit, session revocation, password rotation, and Next.js Buyer/Supplier/Admin operational portals.
7. **Extensible Business Memberships:** `business_accounts` + `business_memberships` allow multiple team members per B2B buyer or supplier organization.

## Order & Payment Configuration & Testing Notes

- Production defaults: `PAYMENT_PROVIDER` resolves to `disabled` when `APP_ENV=production` (all payment mutation endpoints fail closed with `503`); `PAYMENT_WEBHOOK_SECRET` has no production fallback; `PAYMENT_WEBHOOK_TOLERANCE_SECONDS` defaults to `300`.
- See [docs/RELEASE_READINESS.md](docs/RELEASE_READINESS.md) for full Stage 5.2.1 / 5.2.2 operational controls, sandbox limits, and explicitly deferred production scope.
- Automated backend tests run strictly against the isolated `khushi_marketplace_test` PostgreSQL database (enforced by `backend/tests/conftest.py`). Never run automated tests against development (`khushi_marketplace`) or production databases.

## Phase 1 Setup (Foundation & Design Shell)

### 1. Infrastructure (Docker Compose)
```bash
cp .env.example .env
# Edit .env with local credentials and JWT_SECRET_KEY (>= 32 chars)
docker compose up -d                 # Postgres + MinIO only (for local host dev)
# Optional full-stack container profile:
docker compose --profile app up --build
```

*(If running on macOS with Homebrew PostgreSQL instead of Docker, configure `DATABASE_URL` in `backend/.env` to point to your local PostgreSQL instance.)*

### 2. Backend (FastAPI + SQLAlchemy + Alembic)
```bash
cd backend
cp .env.example .env
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Health check endpoint: `GET http://localhost:8000/api/v1/health` (executes `SELECT 1` against PostgreSQL).

### 3. Frontend (Next.js App Router + Tailwind CSS)
```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

Open `http://localhost:3000`.
