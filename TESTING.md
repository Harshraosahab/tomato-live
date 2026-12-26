# Testing & Verification Guide — Tomato Live

This guide covers automated testing, live integration tests, the dispatch load simulator, configuration checks, and manual browser verification.

---

## 1. Full Automated Suite

From `D:\downloads\tomato`:

```powershell
.\scripts\run-tests.ps1
```

Executes:
1. Complete backend `pytest` suite (`backend/tests/`), including PostgreSQL concurrency and live Memurai/Redis integration tests.
2. Frontend production build (`npm run build` inside `frontend/`).

---

## 2. Targeted Test Suites

Run from `D:\downloads\tomato\backend`:

```powershell
# Application health, configuration, auth, orders, lifecycle, and payments
.\venv\Scripts\python.exe -m pytest tests/test_app.py tests/test_config_and_exceptions.py tests/test_auth.py tests/test_orders.py tests/test_order_lifecycle.py tests/test_payments.py -v

# Database models, migrations, and infrastructure
.\venv\Scripts\python.exe -m pytest tests/test_models.py tests/test_migrations.py tests/test_infrastructure.py -v

# Rider GPS presence, Redis GEO, compensation, and stale sweeper
.\venv\Scripts\python.exe -m pytest tests/test_rider_locations.py -v

# Dispatch queue, transactional outbox, E2E worker flows, and PostgreSQL concurrency
.\venv\Scripts\python.exe -m pytest tests/test_dispatch.py tests/test_dispatch_e2e.py tests/test_dispatch_concurrency.py -v

# Real-time SSE tracking, replay, ETA, and atomic tracking outbox
.\venv\Scripts\python.exe -m pytest tests/test_tracking.py -v

# AI order support, tool allowlist, delay classifier, and fallback
.\venv\Scripts\python.exe -m pytest tests/test_support.py -v

# Smart batching, surge-aware dispatch, rate limiting, SLA priority, and delivery checks
.\venv\Scripts\python.exe -m pytest tests/test_batches.py tests/test_surge.py tests/test_rate_limit.py tests/test_sla.py tests/test_part15_delivery.py -v
```

---

## 3. Dispatch Load Simulator (Live PostgreSQL + Memurai)

The simulator uses real PostgreSQL tables, Memurai/Redis Streams and GEO, signed HMAC webhooks, and actual application services. It cleans up all created database rows and isolated Redis keys in a `finally` block (never flushing the normal Redis database).

```powershell
cd D:\downloads\tomato\backend

# Quick local smoke run (20 orders, 10 riders)
.\venv\Scripts\python.exe scripts\dispatch_simulator.py --quick

# Full reproducible run (200 orders, 100 riders, capacity 2, seed 42)
.\venv\Scripts\python.exe scripts\dispatch_simulator.py --orders 200 --riders 100 --restaurants 10 --customers 50 --capacity 2 --seed 42
```

Invariants checked automatically (exits non-zero on violation):
- `duplicate_assignments == 0`
- `rider_over_capacity_violations == 0`
- `unpaid_order_dispatches == 0`

---

## 4. Production Configuration & Schema Checks

```powershell
cd D:\downloads\tomato\backend

# Secret-safe production config check
.\venv\Scripts\python.exe -m app.config.production_check

# Confirm live PostgreSQL migration head (expect: 0005_dispatch_batches (head))
.\venv\Scripts\alembic.exe current
```

---

## 5. Recorded Verification Results (2026-12-26)

All results below were recorded locally on Windows with PostgreSQL and Memurai running. They represent local test and simulation runs, not live production traffic.

### Backend Pytest & Frontend Build (`.\scripts\run-tests.ps1`)
- **Backend suite:** `174 passed, 1 warning in 157.65s (0:02:37)` (exit code `0`)
  - Warning: `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`
- **Frontend build (`vite build`):** `1754 modules transformed`, built in `14.54s`
  - `dist/index.html`: `0.90 kB` (gzip `0.47 kB`)
  - `dist/assets/index-DFvz_RQk.css`: `54.68 kB` (gzip `13.97 kB`)
  - `dist/assets/index-BYpR-rBA.js`: `644.83 kB` (gzip `195.55 kB`)
  - Standard Vite notice: main JS chunk exceeds 500 kB after minification.

### Dispatch Load Simulator (`scripts/dispatch_simulator.py`)
- **Quick run (`--quick`, 20 orders, 10 riders, capacity 2, seed 42):**
  - Duration: `6.62s`
  - Created: `20` (`19` paid, `1` unpaid) | Jobs published: `33` | Offers created: `33`
  - Accepted: `19` | Rejected: `3` | Expired: `11` | Delivered: `19` (100% of paid orders)
  - Invariants: `0` duplicate assignments, `0` over-capacity violations, `0` unpaid dispatches
  - Concurrency conflict rejections: `6` (`ConflictError: You must be AVAILABLE to accept a delivery offer.` when riders hit `max_order_capacity=2`; excess offers expired and redispatched)
- **Full run (200 orders, 100 riders, 10 restaurants, 50 customers, capacity 2, seed 42, 6 worker cycles):**
  - Duration: `37.96s`
  - Created: `200` (`178` paid, `22` unpaid) | Jobs published: `120` | Offers created: `60`
  - Accepted: `44` | Rejected: `9` | Expired: `5` | Delivered: `44`
  - Errors/conflicts: `0` failed operations, `0` Redis errors, `0` DB errors
  - Invariants: `0` duplicate assignments, `0` over-capacity violations, `0` unpaid dispatches
  - *Note:* Six bounded worker cycles processed 60 offers (22 unpaid + 134 paid orders remained in `NORMAL` SLA state awaiting additional worker cycles).

### Database Migration Head
- `alembic current`: `0005_dispatch_batches (head)`

---

## 6. Manual Browser Verification Checklist

1. **Customer:** Register → Log in → Browse restaurants → Add items to cart → Checkout → Initiate & complete sandbox payment → Open Live Tracking (SSE + Leaflet map) → Ask AI Support → Review order history.
2. **Restaurant:** Log in → Confirm paid order → Start preparation → Mark ready for pickup.
3. **Rider:** Log in → Enable GPS sharing → Receive/accept/reject 30-second offer → Mark picked up and delivered (and verify Active Batches when `BATCHING_ENABLED=true`).
4. **Admin:** Log in → Verify Platform Operations overview, live PostgreSQL/Redis readiness, Surge Monitor, and SLA Monitor (`/dashboard/admin` and `/dashboard/admin/dispatch`).
