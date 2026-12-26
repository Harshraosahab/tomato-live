# Tomato Live — Order Dispatch and Live Tracking Backend

> **AccioJob AI Open Round 2 — Software Engineer (Backend) Challenge**  
> **Current Phase:** Part 1 — Full-Stack Project Initialization and Architecture

Tomato Live is a modular, production-oriented food delivery order dispatch and live tracking platform. Part 1 delivers the complete, working **React 19 + Vite** frontend shell and **FastAPI + SQLAlchemy 2.0 + Alembic + Redis** backend foundation—compatible with **Windows and PowerShell** without requiring Docker.

---

## Problem Statement

Modern food-delivery platforms must coordinate four distinct actors—**Customers**, **Restaurants**, **Riders**, and **Operations Admins**—across order lifecycle state machines, reliable payments, geo-spatial rider dispatch, and real-time location streaming. Before implementing those domain workflows, the platform needs a clean, testable, well-structured full-stack foundation with honest health/readiness probes and strict error contracts.

---

## Technology Stack

### Frontend
- React 19
- Vite 6
- JavaScript and JSX (no TypeScript)
- React Router DOM 7
- Axios (centralized client with interceptors and normalized error handling)
- Lucide React
- Regular CSS & CSS Modules (no Tailwind)
- Leaflet (installed and prepared for future OpenStreetMap tracking)
- Recharts (installed and prepared for future analytics)

### Backend
- Python 3.12+ (verified on Python 3.14)
- FastAPI & Uvicorn
- PostgreSQL (via SQLAlchemy 2.0 + `psycopg[binary]`)
- Alembic (migration environment configured)
- Redis (via `redis-py`)
- Pydantic v2 & `pydantic-settings`
- Pytest & `pytest-asyncio` & `httpx`
- `python-dotenv`
- Structured JSON logging

---

## Project Structure

```text
tomato/                           # Project root (tomato-live)
├── frontend/
│   ├── public/
│   │   └── favicon.svg
│   ├── src/
│   │   ├── assets/
│   │   ├── components/
│   │   │   ├── common/           # Logo, BackendStatusBadge
│   │   │   ├── layout/           # Navbar, Footer
│   │   │   └── ui/               # Button, Input, Card, Badge, Alert, EmptyState
│   │   ├── context/              # BackendStatusContext
│   │   ├── hooks/                # useBackendStatus
│   │   ├── layouts/              # PublicLayout, DashboardLayout
│   │   ├── pages/
│   │   │   ├── auth/             # LoginPage, RegisterPage
│   │   │   ├── dashboards/       # Customer, Restaurant, Rider, Admin shells
│   │   │   ├── LandingPage.jsx
│   │   │   └── NotFoundPage.jsx
│   │   ├── routes/               # AppRoutes, ProtectedRoute
│   │   ├── services/             # apiClient, healthService
│   │   ├── styles/               # variables.css, global.css
│   │   ├── utils/                # constants.js, validators.js
│   │   ├── App.jsx
│   │   └── main.jsx
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.js
│
├── backend/
│   ├── alembic/
│   │   ├── versions/
│   │   ├── env.py
│   │   └── script.py.mako
│   ├── app/
│   │   ├── api/
│   │   │   ├── v1/               # router.py, health.py
│   │   │   └── dependencies.py
│   │   ├── config/               # settings.py
│   │   ├── core/                 # constants.py, exceptions.py, logging.py
│   │   ├── database/             # base.py, session.py, redis.py
│   │   ├── integrations/         # Reserved for payments, AI, maps
│   │   ├── middleware/           # request_logging.py
│   │   ├── models/               # Reserved for ORM models (exports Base)
│   │   ├── repositories/         # Reserved for data access layer
│   │   ├── schemas/              # common.py
│   │   ├── services/             # health_service.py
│   │   ├── websocket/            # Reserved for live tracking
│   │   ├── workers/              # Reserved for dispatch workers
│   │   └── main.py
│   ├── tests/
│   │   ├── conftest.py
│   │   ├── test_app.py
│   │   ├── test_config_and_exceptions.py
│   │   └── test_infrastructure.py
│   ├── alembic.ini
│   ├── .env.example
│   ├── pytest.ini
│   └── requirements.txt
│
├── docs/
│   └── WINDOWS_SERVICES.md
├── scripts/
│   ├── run-tests.ps1
│   ├── start-backend.ps1
│   └── start-frontend.ps1
├── AI_USAGE.md
├── ARCHITECTURE.md
├── README.md
└── .gitignore
```

---

## Prerequisites (Windows)

- **Python 3.12+** (`python --version`)
- **Node.js 20+** and **npm 10+** (`node --version`, `npm --version`)
- **PostgreSQL 15+** (local Windows installer or Winget; **no Docker required**)
- **Redis-compatible server** (Memurai Developer Edition or Redis via WSL2; **no Docker required**)

See [docs/WINDOWS_SERVICES.md](docs/WINDOWS_SERVICES.md) for detailed Windows setup instructions for PostgreSQL and Redis.

---

## Environment Configuration

Copy the example files without committing real `.env` files to Git:

```powershell
# Backend environment
Copy-Item backend\.env.example backend\.env

# Frontend environment
Copy-Item frontend\.env.example frontend\.env
```

Key backend variables (`backend/.env`):
- `DATABASE_URL=postgresql+psycopg://postgres:password@localhost:5432/tomato_live`
- `REDIS_URL=redis://localhost:6379/0`
- `CORS_ORIGINS=http://localhost:5173`
- Placeholder variables reserved for future parts: `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `PAYMENT_WEBHOOK_SECRET`, `AI_API_KEY`, `EVAL_ACTORS_ENABLED`.

Key frontend variable (`frontend/.env`):
- `VITE_API_BASE_URL=http://localhost:8000/api/v1`

---

## Backend Installation & Startup (Windows PowerShell)

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Copy env file if you have not already
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

# Start FastAPI with hot reload
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Or use the helper script from the project root:

```powershell
.\scripts\start-backend.ps1
```

### Run Backend Tests

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest
```

---

## Frontend Installation & Startup (Windows PowerShell)

```powershell
cd frontend
npm install

# Copy env file if you have not already
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

# Start Vite dev server
npm run dev
```

Or use the helper script from the project root:

```powershell
.\scripts\start-frontend.ps1
```

### Production Build

```powershell
cd frontend
npm run build
```

---

## API Documentation & Health Endpoints

Once the backend is running at `http://127.0.0.1:8000`:

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Service metadata (`name`, `version`, `environment`, `status`, `api_prefix`, `docs_url`). |
| `GET` | `/health` | Process liveness probe (`200 OK`, `{ "status": "alive", ... }`). |
| `GET` | `/health/ready` | Real readiness probe checking PostgreSQL (`SELECT 1`) and Redis (`PING`). Returns `200 OK` only when both are up, or `503 Service Unavailable` when either is unreachable. |
| `GET` | `/api/v1/` | Versioned service metadata. |
| `GET` | `/api/v1/health` | Versioned liveness probe (used by frontend). |
| `GET` | `/api/v1/health/ready` | Versioned readiness probe (used by frontend). |
| `GET` | `/docs` | Interactive Swagger UI documentation. |
| `GET` | `/redoc` | ReDoc documentation. |

### Standardized Error Envelope

All error responses follow a uniform JSON contract without exposing internal tracebacks or secrets:

```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": []
  }
}
```

---

## Current Implementation Status (Part 2)

Implemented in Part 1:
- Complete modular frontend & backend folder structure.
- FastAPI app factory, lifespan management, structured JSON logging, correlation ID middleware, CORS, centralized error handlers, API v1 routing.
- SQLAlchemy 2.0 pooled engine, session dependency injection, `Base` metadata naming conventions, Alembic configuration.
- Redis client lifecycle and real `PING` readiness check.
- React 19 + Vite landing page, login UI, registration UI with role selector and client-side validation, 4 responsive dashboard shells with honest empty states, reusable UI kit, live backend health badge powered by Axios.

Implemented in Part 2:
- 13 SQLAlchemy 2.0 ORM models (`users`, `restaurants`, `rider_profiles`, `menu_items`, `orders`, `order_items`, `payments`, `order_status_history`, `rider_locations`, `dispatch_offers`, `idempotency_records`, `webhook_events`, `support_conversations`) with UUID primary keys, `Numeric` decimal monetary fields, timezone-aware timestamps, foreign keys, delete behaviors, check constraints, unique constraints, and composite indexes.
- Reusable PostgreSQL native enums (`UserRole`, `OrderStatus`, `PaymentStatus`, `RiderAvailability`, `DispatchOfferStatus`, plus supporting status enums).
- Initial Alembic migration `0001_initial_schema` with full `upgrade()` and `downgrade()` including PostgreSQL enum lifecycle.
- Pydantic v2 request/response schemas (`from_attributes=True`) in `backend/app/schemas/` (no API endpoints implemented yet).
- Expanded Pytest suite covering models, relationships, constraints, enums, decimal precision, timestamps, Pydantic schemas, and Alembic migrations.

### Alembic Migration Commands (Windows PowerShell)

Ensure `backend\.env` exists with your local PostgreSQL `DATABASE_URL`:

```powershell
cd backend
.\venv\Scripts\Activate.ps1

# Apply all migrations to PostgreSQL
alembic upgrade head

# Check current revision
alembic current

# Roll back one revision (or back to base)
alembic downgrade -1
alembic downgrade base

# Preview SQL without executing
alembic upgrade head --sql
```

Implemented in Part 3:
- Argon2id password hashing + HS256 JWT authentication (`/api/auth/register`, `/api/auth/login`, `/api/auth/me`).
- Reusable role-based authorization dependencies (`get_current_user`, `require_roles`, role helpers) and frontend `AuthContext` + enforced `ProtectedRoute`.

Implemented in Part 4:
- Public restaurant & menu read APIs: `GET /api/restaurants`, `GET /api/restaurants/{restaurant_id}/menu`.
- Order creation (`POST /api/orders`, `CUSTOMER` only) using authoritative database `MenuItem.price`, exact `Decimal` arithmetic, and mandatory per-customer `Idempotency-Key` backed by `IdempotencyRecord` + unique constraints.
- Centralized order state machine (`POST /api/orders/{order_id}/status`, `RESTAURANT` owner or `ADMIN`) with atomic conditional updates and `OrderStatusHistory` audit logs.
- Role-scoped order retrieval (`GET /api/orders`, `GET /api/orders/{order_id}`) with pagination and `404` concealment for inaccessible orders.
- Customer ordering UI (restaurant discovery, menu, cart with single-restaurant guard, idempotent checkout retry key reuse, order list, order details with status timeline) and restaurant incoming-order management UI.

Implemented in Part 5:
- Payment initiation (`POST /api/payments/initiate`, `CUSTOMER` only) using authoritative database `Order.total`, preventing duplicate pending rows and blocking already-paid or cancelled orders.
- Payment status retrieval (`GET /api/payments/orders/{order_id}`) with strict ownership/role checks.
- Official AccioJob Round 2 HMAC-SHA256 webhook receiver (`POST /api/payments/webhook`) verifying `X-Signature: t=<unix>,v1=<hex>` over `"<t>.<raw_body>"` with `PAYMENT_WEBHOOK_SECRET` (`whsec_aiopen_r2_test` for local evaluation), constant-time comparison, ±300s timestamp freshness, exact amount validation, `WebhookEvent` deduplication, and PostgreSQL row locking.
- Mandatory state-machine gate: orders cannot be accepted/confirmed (`pending -> confirmed`) until a verified successful payment exists (`HTTP 409` otherwise).
- Local non-production sandbox completion helper (`POST /api/payments/{payment_id}/sandbox-simulate`) routing through the exact same signed webhook pipeline (never exposing `PAYMENT_WEBHOOK_SECRET` to React).
- Customer **My Orders** and **Order Details** UI updated with payment badges, clearly labeled sandbox payment controls, and restaurant acceptance gating indicators.

*Mock/sandbox notice:* No real payment gateway is connected. All browser payments are local sandbox simulations; no real cards are charged.

Implemented in Part 6:
- Rider GPS ingestion endpoint `POST /api/riders/{rider_id}/location` (rider own-profile only or `ADMIN`) accepting `lat`, `lng`, optional `accuracy`, `heading`, `speed`, storing server UTC timestamp in Redis GEO (`riders:geo`), `riders:last_seen`, `rider:location:<id>`, and PostgreSQL `rider_locations` history.
- Rider self-service presence endpoints: `GET /api/riders/me` and `PATCH /api/riders/me/availability` (`available` / `offline`).
- Reusable services: `get_rider_latest_location`, `find_nearby_riders` (Redis `GEOSEARCH` nearest-first, stale-filtered), and restart/multi-worker-safe `detect_and_mark_stale_riders` (60-second threshold).
- Controlled `HTTP 503` failure when Redis is unavailable (never silently reporting success or diverging from PostgreSQL).
- Rider dashboard UI with real browser `navigator.geolocation.watchPosition` sharing (~5s throttle), permission state, online/offline and availability badges, last update timestamp, error handling, and automatic cleanup on stop/unmount/logout.

Implemented in Part 7 (including final audit & transactional outbox):
- **PostgreSQL Transactional Outbox** (`dispatch_outbox_events`, Alembic migration `0002_dispatch_outbox_events`): `ready_for_pickup`, `offer_rejected`, and `offer_expired` events are committed in the **same PostgreSQL transaction** as the domain state update. No Redis call executes synchronously during the restaurant's status transition, preventing lost jobs during Redis outages.
- **Outbox Publisher & Idempotent Consumer:** `publish_pending_outbox_events()` runs inside `dispatch_worker.py`, claims due pending rows safely (`FOR UPDATE SKIP LOCKED` on PostgreSQL), publishes each stable `event_id` to Redis Streams (`dispatch:jobs`), and retries transient Redis errors with bounded exponential backoff. `process_dispatch_job()` deduplicates by `event_id` (`dispatch:processed_events:<event_id>`) and checks PostgreSQL active offers so duplicate events never create duplicate offers.
- **Durable Redis Streams queue** (`dispatch:jobs`) with consumer group (`dispatch_workers`), retries (`DISPATCH_JOB_MAX_RETRIES`), dead-letter stream (`dispatch:jobs:dlq`), and pending-message recovery (`XAUTOCLAIM`).
- **Official External Order Status Mapping (`external_status`):** Maps internal statuses to `PLACED`, `ACCEPTED`, `READY`, `PICKED_UP`, `DELIVERED`, and `CANCELLED` without renaming existing DB enums. Assigned riders complete fulfillment via `POST /api/orders/{order_id}/status` (`assigned -> picked_up`, `picked_up -> in_transit|delivered`, `in_transit -> delivered`), releasing active order count and availability on delivery.
- **Dedicated standalone background worker** (`backend/app/workers/dispatch_worker.py`) running independently from Uvicorn with graceful shutdown (`SIGINT`/`SIGTERM`), 30-second offer expiry sweeps, outbox publishing, pending recovery, and candidate selection via Part 6 `find_nearby_riders()`.
- **Offer lifecycle & exact evaluator endpoints:**
  - `GET /api/riders/{rider_id}/offers` (`{ "offers": [{ "offer_id", "order_id", "external_order_status", ... }] }`, no customer PII)
  - `POST /api/riders/{rider_id}/offers/{offer_id}/accept`
  - `POST /api/riders/{rider_id}/offers/{offer_id}/reject`
- **Rider Dashboard Incoming Delivery Offers UI** (`RiderOffersView.jsx`) with 5s polling, visual 30s countdown, pickup/drop-off details, Accept/Reject actions, and expired states.

### Apply Migrations & Start the Dispatch Worker (Windows PowerShell)

```powershell
# 1. Apply migrations (includes 0002_dispatch_outbox_events)
cd backend
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current

# 2. Start the standalone dispatch worker (separate terminal from Uvicorn)
.\venv\Scripts\python.exe -m app.workers.dispatch_worker
```

### Part 7 Environment Variables (defaults in `settings.py`, placeholders in `backend/.env.example`)
- `DISPATCH_STREAM_KEY=dispatch:jobs`
- `DISPATCH_CONSUMER_GROUP=dispatch_workers`
- `DISPATCH_CONSUMER_NAME=` (auto-generated from host + PID if blank)
- `DISPATCH_SEARCH_RADIUS_KM=10.0`
- `DISPATCH_MAX_CANDIDATES=20`
- `DISPATCH_OFFER_EXPIRY_SECONDS=30`
- `DISPATCH_JOB_MAX_RETRIES=3`
- `DISPATCH_PENDING_IDLE_MS=5000`
- `DISPATCH_WORKER_BLOCK_MS=1000`
- `DISPATCH_WORKER_POLL_INTERVAL_SECONDS=1.0`
- `DISPATCH_OUTBOX_BATCH_SIZE=20`
- `DISPATCH_OUTBOX_BASE_BACKOFF_SECONDS=2.0`
- `DISPATCH_OUTBOX_MAX_BACKOFF_SECONDS=60.0`
- `DISPATCH_EVENT_DEDUP_TTL_SECONDS=86400`

### Manual Part 7 Verification Steps
1. Ensure PostgreSQL and Memurai/Redis are running.
2. Start backend (`.\scripts\start-backend.ps1`), frontend (`.\scripts\start-frontend.ps1`), and dispatch worker (`.\venv\Scripts\python.exe -m app.workers.dispatch_worker`).
3. Log in as a **Rider**, set availability to `available`, and click **Start Location Sharing** so Redis GEO holds a fresh coordinate.
4. As **Customer**, place and sandbox-pay an order. As **Restaurant**, advance `confirmed -> preparing -> ready_for_pickup`.
5. Confirm the dispatch worker logs `offer_created` and the Rider sees the offer with a 30-second countdown. Test rejecting/letting it expire (worker moves to next eligible rider or leaves order `ready_for_pickup` pending dispatch) and accepting (order becomes `assigned`, rider becomes `busy`).

Implemented in Part 8:
- **PostgreSQL Row-Level Locking & Canonical Lock Order** (`Order → DispatchOffer → RiderProfile`, with `populate_existing=True` and `app/database/tx.py` bounded retry for PostgreSQL `40P01`/`40001`).
- **Partial Unique Indexes** (Alembic migration `0003_part8_concurrency_indexes`): `uq_dispatch_offers_one_pending_per_order` and `uq_dispatch_offers_one_accepted_per_order` enforce database-authoritative offer uniqueness across workers even if Redis dedup markers disappear.
- **No Redis/network I/O under DB locks:** `process_dispatch_job()` uses a 3-phase flow (short locked check → unlocked Redis GEO → short locked assignment).
- **Multi-capacity rider support (`capacity=1` and `capacity=2`):** Riders stay `AVAILABLE` while `current_active_order_count < max_order_capacity`, transition to `BUSY` when full, and release capacity atomically on `delivered`.
- **Cancellation & fulfillment race protection:** Cancelling a `ready_for_pickup` order atomically cancels all `pending` offers inside the same transaction; concurrent pickup/delivery calls cannot duplicate history rows or double-decrement rider counts.
- **Real PostgreSQL concurrency test suite** (`backend/tests/test_dispatch_concurrency.py`, Scenarios A–J) with `ThreadPoolExecutor` + `threading.Barrier`, separate sessions, and reusable database invariant checks.

### Apply Migrations & Run Concurrency Tests (Windows PowerShell)

```powershell
cd backend
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current
.\venv\Scripts\python.exe -m pytest tests/test_dispatch_concurrency.py -v
```

Implemented in Part 9:
- **Real-Time Order Tracking via Server-Sent Events (SSE):**
  - `GET /api/orders/{order_id}/tracking` — Authoritative JSON tracking snapshot (status, `external_status`, restaurant & delivery coordinates, non-PII assigned rider summary, latest rider GPS freshness, approximate Haversine ETA, status history).
  - `GET /api/orders/{order_id}/track` — Authenticated `text/event-stream` SSE endpoint (standard `Authorization: Bearer <jwt>` header; never pass JWTs in URL query params). Sends initial `tracking_snapshot`, replays missed events strictly after `Last-Event-ID` from Redis Streams, streams live updates via Redis Pub/Sub, emits periodic `: heartbeat` comments, and releases the SQLAlchemy session **before** streaming starts.
- **Event Types:** `tracking_snapshot`, `order_status_updated`, `rider_location_updated`, `eta_updated`, `order_delivered`, `order_cancelled`. Zero customer or rider PII (email, phone, full name, password hash) is included.
- **Approximate ETA Service (`app/services/eta_service.py`):** Explainable Haversine straight-line estimate using `ETA_AVERAGE_SPEED_KMH` (default `25.0` km/h). Targets restaurant coordinates while `assigned` and customer coordinates while `picked_up`/`in_transit`. Clearly flagged `is_approximate: true` (no road routing or live traffic claims). Returns `null` when GPS is missing, stale (>60s), or order is not in an active rider leg.
- **Frontend Live Tracking UI (`OrderTrackingView.jsx` + `trackingService.js`):** Authenticated `fetch()` + `ReadableStream` SSE client with `Last-Event-ID` auto-reconnect and bounded backoff, Leaflet + OpenStreetMap map with `L.divIcon` markers (no fake coordinates or fabricated movement), live status/ETA cards, connection state indicator, terminal order banners, order selector on `/dashboard/customer/tracking`, and direct tracking route `/dashboard/customer/orders/:orderId/track`.

### Part 9 Environment Variables (defaults in `settings.py`, placeholders in `backend/.env.example`)
- `ETA_AVERAGE_SPEED_KMH=25.0`
- `TRACKING_SSE_HEARTBEAT_SECONDS=15.0`
- `TRACKING_EVENT_HISTORY_MAXLEN=200`
- `TRACKING_EVENT_HISTORY_TTL_SECONDS=86400`
- `TRACKING_CHANNEL_PREFIX=order:tracking:`

### Manual Part 9 Verification Steps (Windows PowerShell)
```powershell
# 1. Start PostgreSQL, Memurai/Redis, backend, frontend, and dispatch worker.
# 2. Obtain a customer/restaurant/assigned-rider JWT from POST /api/auth/login.
# 3. Inspect snapshot JSON:
curl.exe -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8000/api/orders/<ORDER_ID>/tracking

# 4. Stream live SSE updates (use -N to disable buffering):
curl.exe -N -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8000/api/orders/<ORDER_ID>/track

# 5. Test replay after reconnect:
curl.exe -N -H "Authorization: Bearer <TOKEN>" -H "Last-Event-ID: <STREAM_ID>" http://127.0.0.1:8000/api/orders/<ORDER_ID>/track

# 6. Run Part 9 tests (includes live PostgreSQL + Memurai Pub/Sub & Stream replay):
cd backend
.\venv\Scripts\python.exe -m pytest tests/test_tracking.py -v
```

Implemented in Part 10:
- **AI-Powered Order Support (`POST /api/support/ask`, `GET /api/support/conversations`, `GET /api/support/conversations/{conversation_id}`):**
  - JWT-authenticated, role-scoped (`CUSTOMER` own else `404`, `RESTAURANT` own else `404`, `RIDER` assigned else `403`, `ADMIN` platform-wide).
  - Allowlisted backend tool-calling layer (`app/services/support_tool_service.py`): `get_order_status`, `get_order_tracking` (reusing Part 9 snapshot/ETA), `get_payment_status` (no secrets/tx IDs), `get_dispatch_status`, and `classify_delivery_delay`.
  - Evidence-based delay classification (`PAYMENT_PENDING`, `RESTAURANT_ACCEPTANCE_DELAY`, `PREPARATION_DELAY`, `WAITING_FOR_RIDER`, `RIDER_ASSIGNMENT_DELAY`, `RIDER_PICKUP_DELAY`, `IN_TRANSIT_DELAY`, `LOCATION_UNAVAILABLE`, `NO_DELAY_DETECTED`, `UNKNOWN`).
  - Provider-independent AI service (`app/services/ai_provider_service.py`): supports any OpenAI-compatible Chat Completions API via `httpx` when `AI_API_KEY` is configured in `backend/.env`, and cleanly falls back to a deterministic order-data-grounded engine when no key is set or the provider times out/returns invalid output (honestly reporting `provider: "deterministic_fallback"`).
  - Persists multi-turn chat history in `support_messages` (Alembic migration `0004_support_messages`, linked to existing `support_conversations`).
- **Frontend AI Support Chat UI (`SupportChat.jsx` + `SupportMessage.jsx` + `SupportInput.jsx`):** Available at `/dashboard/customer/support` (and via **Ask Support** on Order Details) with suggested questions, conversation history sidebar, order selector, structured badges (status, ETA, delay category, grounded indicator, engine/tools used), loading state, retry on failure, and auto-scroll.

### Part 10 Environment Variables (placeholders in `backend/.env.example`)
- `AI_API_KEY=` *(optional; keep real key exclusively in local `backend/.env`)*
- `AI_PROVIDER=auto` (`auto`, `openai_compatible`, or `fallback`)
- `AI_MODEL=gpt-4o-mini`
- `AI_BASE_URL=https://api.openai.com/v1`
- `AI_TIMEOUT_SECONDS=10.0`
- `SUPPORT_MAX_QUESTION_LENGTH=1000`
- `SUPPORT_MAX_HISTORY_MESSAGES=20`
- `DELAY_ACCEPTANCE_MINUTES=5`, `DELAY_PREPARATION_MINUTES=25`, `DELAY_RIDER_WAIT_MINUTES=5`, `DELAY_RIDER_PICKUP_MINUTES=15`, `DELAY_IN_TRANSIT_MINUTES=30`

### Manual Part 10 Verification Steps (Windows PowerShell)
```powershell
cd backend
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current
.\venv\Scripts\python.exe -m pytest tests/test_support.py -v

# Ask the support endpoint with a valid JWT:
curl.exe -X POST http://127.0.0.1:8000/api/support/ask `
  -H "Authorization: Bearer <TOKEN>" `
  -H "Content-Type: application/json" `
  -d '{"question":"Why is my order late?","order_id":"<ORDER_ID>"}'
```

Implemented in Part 11 (Optional Bonus — disabled by default):
- **Smart Order Batching (`dispatch_batches`, `dispatch_batch_orders`, Alembic migration `0005_dispatch_batches`):**
  - Groups geographically compatible `ready_for_pickup` paid unassigned orders onto a single rider with sufficient remaining capacity.
  - Bounded greedy nearest-feasible-stop route ordering strictly guarantees every pickup occurs before its corresponding delivery (`CHECK delivery_sequence > pickup_sequence`). **All route distances and completion times are approximate straight-line Haversine estimates — not actual road navigation or live traffic.**
  - Reuses Part 8 canonical PostgreSQL lock order (`Order → DispatchOffer → RiderProfile`), `run_with_tx_retry`, zero Redis I/O under DB locks, and partial unique index `uq_dispatch_batch_orders_one_active_per_order` so no order can enter multiple active batches.
  - Falls back cleanly to single-order dispatch when `BATCHING_ENABLED=false` or no compatible batch exists.
- **Batch APIs:**
  - `GET /api/riders/me/batches`, `GET /api/riders/me/batches/{batch_id}`
  - `GET /api/batches/{batch_id}` (role-scoped; customers receive privacy-safe summary with zero other customer PII/addresses/order IDs)
  - `POST /api/riders/me/batches/{batch_id}/start`, `POST /api/riders/me/batches/{batch_id}/orders/{order_id}/picked-up`, `POST /api/riders/me/batches/{batch_id}/orders/{order_id}/delivered`
- **Part 9 Tracking Integration:** Adds optional privacy-safe `batch_info` to tracking snapshots when an order belongs to a batch.
- **Rider Dashboard UI (`RiderBatchesView.jsx`):** Active Batches tab (`/dashboard/rider/batches`) showing stop sequence, approx. route distance, per-order status, and Start / Mark Picked Up / Mark Delivered actions.

### Part 11 Environment Variables (placeholders in `backend/.env.example`)
- `BATCHING_ENABLED=false` *(set `true` to enable in `dispatch_worker.py`)*
- `BATCH_MAX_ORDERS=2`
- `BATCH_MAX_PICKUP_DISTANCE_KM=2.0`
- `BATCH_MAX_DELIVERY_DISTANCE_KM=3.0`
- `BATCH_MAX_ROUTE_DISTANCE_KM=12.0`
- `BATCH_MAX_WAIT_SECONDS=120`

Implemented in Part 12 (Optional Bonus — disabled by default):
- **Surge-Aware Dispatch (`app/services/surge_service.py`, zero DB migrations):**
  - Adjusts **rider assignment priority only** — never changes customer order totals or delivery fees.
  - Dynamic grid-cell geographic zones derived from real order pickup coordinates (`SURGE_ZONE_RADIUS_KM`, no hardcoded city boundaries).
  - Counts unique paid, unassigned `ready_for_pickup` orders inside `SURGE_LOOKBACK_MINUTES` against distinct active riders with fresh GPS (`<= 60s`) and remaining capacity. Handles zero supply safely (no divide-by-zero / `inf`).
  - Classifications: `INSUFFICIENT_DATA`, `NORMAL`, `MEDIUM`, `HIGH`, `CRITICAL`, with priority multiplier capped at `SURGE_MAX_PRIORITY_MULTIPLIER` and waiting-time aging (`SURGE_MAX_WAIT_SECONDS`) preventing starvation of low-demand orders.
  - Redis JSON cache (`dispatch:surge:zones`, TTL `SURGE_REFRESH_INTERVAL_SECONDS`) with safe live PostgreSQL fallback on cache outage.
  - Independently composable with Part 11 smart order batching.
- **Surge APIs:**
  - `GET /api/admin/dispatch/surge-zones`, `GET /api/admin/dispatch/surge-zones/{zone_id}`, `GET /api/admin/dispatch/surge-metrics` (`ADMIN` only)
  - `GET /api/riders/me/dispatch-priority` (`RIDER` only; privacy-safe own-zone summary)
- **Admin Surge Monitoring UI (`AdminSurgeMonitorView.jsx`):** Mounted at `/dashboard/admin/dispatch` showing live backend zone counts, ratios, classifications, multipliers, freshness, and manual refresh.

### Part 12 Environment Variables (placeholders in `backend/.env.example`)
- `SURGE_DISPATCH_ENABLED=false`
- `SURGE_ZONE_RADIUS_KM=3.0`
- `SURGE_LOOKBACK_MINUTES=15`
- `SURGE_MIN_ORDERS=3`
- `SURGE_HIGH_THRESHOLD=2.0`
- `SURGE_MEDIUM_THRESHOLD=1.3`
- `SURGE_MAX_PRIORITY_MULTIPLIER=2.0`
- `SURGE_REFRESH_INTERVAL_SECONDS=30`
- `SURGE_MAX_WAIT_SECONDS=180`

Implemented in Part 13 (Optional Bonus — enabled by default outside `ENVIRONMENT=test`):
- **Distributed API Rate Limiting (`app/services/rate_limit_service.py`, `app/middleware/rate_limit.py`):**
  - Uses an atomic Redis/Memurai Lua script (`INCR` + conditional `EXPIRE` + `TTL`) shared across FastAPI workers (eliminates `GET`/`INCR` races).
  - Redis keys follow `ratelimit:<policy>:<sha256_prefix>:<window_bucket>` — never stores passwords, JWTs, emails, or raw IP addresses.
  - Route-specific policies evaluated before general limits (no double-counting); health/docs/OPTIONS exempt; SSE tracking frames are never charged per event.
  - Returns HTTP `429 Too Many Requests` using the standard error envelope (`RATE_LIMIT_EXCEEDED`), `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`.
  - Ignores `X-Forwarded-For` / `X-Real-IP` unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true`.
  - Explicit Redis outage policy: `RATE_LIMIT_REDIS_FAIL_OPEN=true` allows requests with throttled warning logs; `false` returns safe HTTP `503`.
- **Frontend (`apiClient.js`):** Surfaces a clear `429` message honoring `Retry-After` (`error.retryAfter`) with zero automatic retry loops.

### Part 13 Default Limits & Environment Variables (`backend/.env.example`)
| Env Variable | Default | Scope |
|---|---:|---|
| `RATE_LIMIT_ENABLED` | `true` | Global toggle |
| `RATE_LIMIT_REDIS_FAIL_OPEN` | `true` | Fail-open (`true`) vs. fail-closed HTTP `503` (`false`) |
| `RATE_LIMIT_TRUST_PROXY_HEADERS` | `false` | Trust `X-Forwarded-For` / `X-Real-IP` only behind a trusted proxy |
| `RATE_LIMIT_LOGIN_PER_MIN` | `5` | `POST /api/auth/login` (per IP) |
| `RATE_LIMIT_REGISTER_PER_HOUR` | `5` | `POST /api/auth/register` (per IP) |
| `RATE_LIMIT_PAYMENT_INIT_PER_MIN` | `10` | `POST /api/payments/initiate` (per user) |
| `RATE_LIMIT_PAYMENT_WEBHOOK_PER_MIN` | `120` | `POST /api/payments/webhook` (per IP) |
| `RATE_LIMIT_SUPPORT_PER_MIN` | `10` | `POST /api/support/ask` (per user) |
| `RATE_LIMIT_ORDER_CREATE_PER_MIN` | `20` | `POST /api/orders` (per user) |
| `RATE_LIMIT_RIDER_LOCATION_PER_MIN` | `15` | `POST /api/riders/{id}/location` (per user) |
| `RATE_LIMIT_GENERAL_AUTH_PER_MIN` | `120` | Other authenticated endpoints (per user) |
| `RATE_LIMIT_GENERAL_ANON_PER_MIN` | `60` | Other anonymous endpoints (per IP) |

Implemented in Part 14 (Optional Bonus — disabled by default):
- **SLA-Aware Priority Dispatch (`app/services/sla_service.py`, zero DB migrations):**
  - Prioritizes dispatch work based on deadline risk without modifying customer totals, delivery fees, or payment amounts.
  - Legacy fallback deadline derived cleanly in UTC: `Order.created_at + SLA_DEFAULT_PREPARATION_MINUTES + SLA_DEFAULT_DELIVERY_MINUTES` (missing timestamps yield `UNKNOWN`, never fabricated breaches).
  - Risk levels: `NORMAL`, `MEDIUM`, `HIGH`, `CRITICAL`, `BREACHED`, `UNKNOWN`, `NOT_APPLICABLE`.
  - Bounded deterministic priority combining `surge_component + sla_component + aging_boost` (strictly finite, clamped `[0.0, 25.0]`), supporting all 4 combinations of `SLA_PRIORITY_ENABLED` × `SURGE_DISPATCH_ENABLED`.
  - Batch compatibility guard rejects candidate batches whose projected straight-line route duration would breach an order's SLA deadline when `SLA_PRIORITY_ENABLED=true`.
- **Admin SLA APIs (ADMIN only, zero customer PII):**
  - `GET /api/admin/dispatch/sla-metrics`
  - `GET /api/admin/dispatch/sla-orders` (paginated)
  - `GET /api/admin/dispatch/sla-orders/{order_id}`
- **Admin Dashboard UI (`AdminSlaMonitorView.jsx`):** Mounted alongside surge monitoring at `/dashboard/admin/dispatch`.

### Part 14 Environment Variables (`backend/.env.example`)
- `SLA_PRIORITY_ENABLED=false`
- `SLA_DEFAULT_PREPARATION_MINUTES=20`
- `SLA_DEFAULT_DELIVERY_MINUTES=30`
- `SLA_CRITICAL_THRESHOLD_MINUTES=5`
- `SLA_HIGH_THRESHOLD_MINUTES=10`
- `SLA_MEDIUM_THRESHOLD_MINUTES=20`
- `SLA_MAX_PRIORITY_BOOST=5.0`
- `SLA_PRIORITY_REFRESH_SECONDS=30`

Not yet implemented (planned for future parts):
- Full admin dashboard expansion, final deployment, and submission packaging (Part 15).
