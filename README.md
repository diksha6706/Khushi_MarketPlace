# KHUSHI — Diamond Marketplace

A production-oriented B2C & B2B diamond marketplace built with Next.js (JavaScript + Tailwind CSS), FastAPI, SQLAlchemy 2.0 (synchronous sessions), PostgreSQL, Alembic, and private S3-compatible document storage (MinIO locally, AWS S3 in production).

## Architecture Highlights & Core Invariants

1. **Multi-Certificate Diamonds:** Each diamond supports multiple laboratory certificates (`diamond_certifications` as a one-to-many relationship).
2. **Multi-Supplier Orders & Sub-Orders:** Buyer checkouts create one parent `order` split into supplier-wise `supplier_orders` for independent fulfilment and tracking.
3. **Separated Payment Reconciliation & Supplier Settlement:** Parent-order payment reconciliation (including partial payments, refunds, and failed payment attempts) is strictly decoupled from `supplier_orders` settlement and `commission_ledger`.
4. **Currency & Monetary Precision:** All monetary values use `NUMERIC` / `Decimal` (never floating-point). `INR` is the default currency, with one currency enforced per checkout in the initial MVP.
5. **Concurrency Safety:** Inventory reservations and checkouts run inside PostgreSQL transactions using row-level locking (`SELECT ... FOR UPDATE`) to prevent double-selling unique stones.
6. **Payment Abstraction:** Gateway logic sits behind a `PaymentProvider` interface (Razorpay as the initial India-focused candidate, Stripe as a future provider), introduced in Phase 7 after verifying marketplace split-settlement eligibility.
7. **Extensible Business Memberships:** `business_accounts` + `business_memberships` allow multiple team members per B2B buyer or supplier organization.

## Phase 1 Setup (Foundation & Design Shell)

### 1. Infrastructure (Docker Compose)
```bash
cp .env.example .env
# Edit .env with local credentials
docker compose up -d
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
