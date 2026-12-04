# KHUSHI Diamond Exchange — Load & Latency Test Plan

## Safety Guardrail
- `backend/scripts/load_test.py` strictly validates `--base-url` hostname is `127.0.0.1` or `localhost` and runs exclusively against the isolated `khushi_marketplace_test` E2E test server (`http://127.0.0.1:8001`).

## Target Endpoints & Enforceable Gates
1. **Cold-start warmup separation:** Runs 4 sequential warm-up requests before timing concurrency so pool warmup outliers are reported separately (`warmup_max_ms`).
2. `GET /api/v1/health`: liveness baseline (`0` non-200 responses, steady-state `p95 <= 100 ms`).
3. `GET /api/v1/diamonds?page=1&page_size=12`: public catalogue query under concurrent read load (`16` threads, `80` requests, `0` non-200 responses, steady-state `p95 <= 100 ms`).
4. Concurrency correctness for high-contention writes (inventory reservations, webhook idempotency, capture-vs-void races, concurrent settlement & refund allocation locks) is tested directly against PostgreSQL row locks (`SELECT ... FOR UPDATE`) in `backend/tests/`.

## Running Locally Against Isolated Test Server
```bash
cd backend
./.venv/bin/python tests/e2e_server.py &
./.venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8001 --concurrency 16 --requests 80 --max-p95-ms 100
```
