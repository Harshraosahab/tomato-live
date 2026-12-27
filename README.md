# Tomato Live

Order dispatch and live delivery tracking backend with a role-based React web application, built with FastAPI, SQLAlchemy 2.0, PostgreSQL, Redis/Memurai, and React 19.

Tomato Live coordinates customers, restaurants, riders, and operations administrators through the full delivery lifecycle—from idempotent order placement and signed payment verification to asynchronous rider dispatch, live location streaming, and grounded customer support.

---

## Project Overview

Food delivery systems must remain accurate when orders, payments, GPS updates, and rider acceptances arrive concurrently or when external dependencies experience transient failures. Tomato Live separates transactional state (PostgreSQL) from low-latency coordination (Redis/Memurai) so that:

- Order totals, payment settlements, dispatch offers, assignments, and audit logs are always persisted transactionally in PostgreSQL.
- Rider geospatial indexing, background dispatch queues, tracking event streams, surge zone caching, and rate-limit counters run on Redis/Memurai.
- Slow or retryable work—rider matching, offer expiration, and outbox publishing—executes in an independent worker process rather than inside HTTP request handlers.

---

## Problem Statement

Naive delivery backends often suffer from four classes of defects:

1. **Duplicate orders and payments** caused by client retries or repeated webhook deliveries.
2. **Double-assigned riders or exceeded capacity** caused by concurrent offer acceptance, expiration, and cancellation.
3. **Lost dispatch or tracking events** when a database commit succeeds immediately before a message broker outage or process crash.
4. **Polling-heavy tracking and ungrounded support answers** that fail to reflect actual order, payment, and dispatch state.

Tomato Live addresses each problem using explicit database constraints, row-level locking, a transactional outbox, Redis Streams, authenticated Server-Sent Events (SSE), and tool-grounded support responses.

---

## Core Capabilities

- **Authentication & Authorization:** Argon2id password hashing, HS256 JWT tokens, and role-based access control for `customer`, `restaurant`, `rider`, and `admin`.
- **Order Management:** Idempotent order creation with server-side `Decimal` pricing, strict order state machine, external status mapping (`PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED`), and immutable `order_status_history`.
- **Payment Processing:** Payment initiation, HMAC-SHA256 webhook verification with timestamp replay protection, webhook deduplication, and a mandatory payment gate before restaurant order acceptance.
- **Rider Location & Presence:** Redis GEO location indexing, PostgreSQL GPS history, separate online presence (60-second GPS freshness) and delivery availability (`available`, `busy`, `offline`), compensation on database failure, and a periodic stale-rider sweeper.
- **Background Dispatch & Offers:** PostgreSQL transactional outbox feeding a Redis Streams consumer group, standalone dispatch worker with pending-entry recovery and dead-letter handling, nearest-first rider matching, and 30-second rider offer expiry.
- **Concurrency Safety:** Canonical PostgreSQL `SELECT ... FOR UPDATE` lock order (`Order -> DispatchOffer -> RiderProfile`), partial unique indexes, conditional updates, and retry handling for deadlocks (`40P01`) and serialization failures (`40001`).
- **Live Order Tracking & ETA:** Authenticated SSE stream (`fetch` + `ReadableStream`), Redis Pub/Sub plus Stream `Last-Event-ID` replay, atomic tracking outbox events, Leaflet/OpenStreetMap visualization, and approximate Haversine ETA calculation.
- **AI Customer Support:** Role-scoped support chat backed by five allowlisted, authorization-checked backend tools, evidence-based delay classification, optional OpenAI-compatible LLM integration, and a deterministic grounded fallback.
- **Optional Dispatch Optimizations:** Multi-order smart batching (`BATCHING_ENABLED`), surge-aware assignment priority (`SURGE_DISPATCH_ENABLED`), and SLA-aware priority scoring (`SLA_PRIORITY_ENABLED`). Priority features never change customer order prices.
- **API Rate Limiting:** Distributed atomic Redis Lua fixed-window rate limiting with SHA-256 hashed keys, optional trusted-proxy handling, and configurable fail-open/fail-closed outage behavior.

---

## Key Features by Workspace

| Workspace | Route | Available Functionality |
| --- | --- | --- |
| **Customer** | `/dashboard/customer` | Browse open restaurants and menus, single-restaurant cart with idempotent checkout, sandbox payment flow, order history and status timeline, live SSE tracking map with approximate ETA, and AI order support chat. |
| **Restaurant** | `/dashboard/restaurant` | View restaurant orders, confirm paid orders, advance preparation milestones, mark orders ready for dispatch, and cancel eligible orders. |
| **Rider** | `/dashboard/rider` | Manage delivery availability, stream browser GPS coordinates (`navigator.geolocation.watchPosition`), accept or reject 30-second offers, manage multi-order batches (when enabled), and mark pickup/delivery. |
| **Admin** | `/dashboard/admin` | Inspect live FastAPI/PostgreSQL/Redis readiness, real aggregate platform counts and feature flags, surge zone metrics, and SLA risk monitoring. |

---

## Technology Stack

- **Backend:** Python 3.12+ (tested on Python 3.14), FastAPI, Uvicorn, Pydantic v2, pydantic-settings, SQLAlchemy 2.0, Alembic, psycopg 3, Argon2id (`pwdlib` / `argon2-cffi`), PyJWT, redis-py, httpx.
- **Database:** PostgreSQL 15+ (authoritative state, constraints, row locking, transactional outbox).
- **In-Memory Store & Messaging:** Redis 6+/7+ or Memurai Developer Edition on Windows (GEO, Streams, consumer groups, Pub/Sub, caching, Lua rate limiting).
- **Frontend:** React 19, Vite 6, plain JavaScript/JSX, CSS Modules, React Router DOM 7, Axios, Leaflet (OpenStreetMap), Lucide React.
- **Testing & Tooling:** Pytest, FastAPI TestClient, Vite production build, custom dispatch load simulator.

No Docker installation is required for local development or testing.

---

## System Architecture Overview

Tomato Live runs as three runtime processes sharing PostgreSQL and Redis/Memurai:

1. **FastAPI Web API (`app.main:app`):** Handles HTTP JSON requests, middleware (CORS, request logging, rate limiting), authentication, transactional database writes, and authenticated SSE tracking streams. Also runs the lightweight periodic rider presence sweeper inside its lifespan when enabled.
2. **Standalone Dispatch Worker (`app.workers.dispatch_worker`):** Runs independently of Uvicorn to expire overdue 30-second offers, publish pending transactional outbox events to Redis Streams, reclaim pending entries via `XAUTOCLAIM`, prioritize jobs (when surge/SLA flags are enabled), and match nearby eligible riders.
3. **React 19 Frontend (`frontend/`):** Communicates exclusively with the FastAPI backend over HTTP JSON and authenticated `fetch` streaming.

See [ARCHITECTURE.md](ARCHITECTURE.md) for Mermaid diagrams, database entity relationships, locking rules, and design trade-offs.

---

## Application Workflow

1. **Order Placement:** Customer submits `POST /api/orders` with an `Idempotency-Key`. The backend computes exact totals from PostgreSQL menu prices and atomically stores the order, line items, initial status history, and idempotency record.
2. **Payment Verification:** Customer initiates payment (`POST /api/payments/initiate`). A signed webhook (`POST /api/payments/webhook` with `X-Signature: t=<unix>,v1=<hex>`) verifies HMAC-SHA256 over `"<t>.<raw_body>"`, checks timestamp freshness and exact amount, deduplicates by event ID, and records the payment outcome.
3. **Kitchen Confirmation & Ready:** Restaurant confirms the paid order (`pending -> confirmed`), prepares it (`preparing`), and marks it ready (`ready_for_pickup`). Marking an order ready writes an `order_ready` event and an `order_tracking` event to `dispatch_outbox_events` in the same PostgreSQL transaction.
4. **Background Dispatch:** The dispatch worker publishes pending outbox rows to Redis Streams (`dispatch:jobs`), looks up fresh nearby riders in Redis GEO, optionally evaluates smart order batching, and creates a 30-second `DispatchOffer` for the nearest eligible rider.
5. **Offer Handling:** The rider accepts or rejects the offer (`POST /api/riders/{rider_id}/offers/{offer_id}/accept|reject`). Unanswered offers expire after 30 seconds during the worker sweep. Rejections and expirations atomically enqueue a redispatch event.
6. **Fulfillment & Tracking:** The assigned rider transitions the order through `picked_up`, optional `in_transit`, and `delivered`. Authorized clients receive live status, GPS, and approximate ETA updates over `GET /api/orders/{order_id}/track`. Delivery decrements rider active order count atomically.

### External Order Status Mapping

Internal database statuses are preserved for granular workflow control while API responses expose a simplified `external_status`:

| Internal Status | External Status |
| --- | --- |
| `pending` | `PLACED` |
| `confirmed`, `preparing` | `ACCEPTED` |
| `ready_for_pickup`, `assigned` | `READY` |
| `picked_up`, `in_transit` | `PICKED_UP` |
| `delivered` | `DELIVERED` |
| `cancelled` | `CANCELLED` |

---

## Database Overview

PostgreSQL stores 17 tables managed through five Alembic migrations (current head: `0005_dispatch_batches`):

- **Identity & Catalog:** `users`, `restaurants`, `menu_items`, `rider_profiles`
- **Orders & Audit:** `orders`, `order_items`, `order_status_history`, `idempotency_records`
- **Payments:** `payments`, `webhook_events`
- **Dispatch & Tracking:** `rider_locations`, `dispatch_offers`, `dispatch_outbox_events`, `dispatch_batches`, `dispatch_batch_orders`
- **Customer Support:** `support_conversations`, `support_messages`

Migration revisions in `backend/alembic/versions/`:
1. `0001_initial_schema`
2. `0002_dispatch_outbox_events`
3. `0003_part8_concurrency_indexes`
4. `0004_support_messages`
5. `0005_dispatch_batches`

---

## API Documentation

When the backend is running locally:

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`
- **OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`

Key route groups:

| Category | Endpoints |
| --- | --- |
| Health & Info | `GET /`, `GET /health`, `GET /health/ready`, `GET /api/v1/`, `GET /api/v1/health`, `GET /api/v1/health/ready` |
| Authentication | `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` |
| Catalog | `GET /api/restaurants`, `GET /api/restaurants/{restaurant_id}/menu` |
| Orders | `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/status` |
| Tracking | `GET /api/orders/{order_id}/tracking`, `GET /api/orders/{order_id}/track` (SSE) |
| Payments | `POST /api/payments/initiate`, `GET /api/payments/orders/{order_id}`, `POST /api/payments/webhook`, `POST /api/payments/{payment_id}/sandbox-simulate` |
| Riders & Offers | `GET /api/riders/me`, `PATCH /api/riders/me/availability`, `POST /api/riders/{rider_id}/location`, `GET /api/riders/{rider_id}/offers`, `POST /api/riders/{rider_id}/offers/{offer_id}/accept`, `POST /api/riders/{rider_id}/offers/{offer_id}/reject`, `GET /api/riders/me/dispatch-priority` |
| Smart Batching | `GET /api/riders/me/batches`, `GET /api/riders/me/batches/{batch_id}`, `GET /api/batches/{batch_id}`, `POST /api/riders/me/batches/{batch_id}/start`, `POST /api/riders/me/batches/{batch_id}/orders/{order_id}/picked-up`, `POST /api/riders/me/batches/{batch_id}/orders/{order_id}/delivered` |
| Support | `POST /api/support/ask`, `GET /api/support/conversations`, `GET /api/support/conversations/{conversation_id}` |
| Admin Monitoring | `GET /api/admin/overview`, `GET /api/admin/dispatch/surge-zones`, `GET /api/admin/dispatch/surge-zones/{zone_id}`, `GET /api/admin/dispatch/surge-metrics`, `GET /api/admin/dispatch/sla-metrics`, `GET /api/admin/dispatch/sla-orders`, `GET /api/admin/dispatch/sla-orders/{order_id}` |
| Evaluation Hook | `POST /api/eval/actors` (disabled by default; returns `404` unless `EVAL_ACTORS_ENABLED=true`) |

---

## Project Directory Structure

```text
tomato/
├── backend/
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/               # 0001 through 0005 migrations
│   ├── app/
│   │   ├── api/                    # FastAPI routers & auth dependencies
│   │   ├── config/                 # Settings & production config validator
│   │   ├── core/                   # Constants, exceptions, logging, security
│   │   ├── database/               # SQLAlchemy session, Redis client, tx retry
│   │   ├── middleware/             # Request logging & Redis Lua rate limiting
│   │   ├── models/                 # SQLAlchemy 2.0 ORM models & enums
│   │   ├── schemas/                # Pydantic v2 request/response schemas
│   │   ├── services/               # Domain logic (orders, payments, dispatch, tracking, AI, batching, surge, SLA)
│   │   ├── websocket/              # Authenticated SSE streaming handler
│   │   └── workers/                # Standalone dispatch worker & presence sweeper
│   ├── scripts/
│   │   ├── dispatch_simulator.py   # Live PG + Redis dispatch load simulator
│   │   └── seed_demo.py            # Idempotent evaluator demo data seeder
│   ├── tests/                      # Pytest unit, integration, E2E & concurrency suites
│   ├── .env.example
│   ├── alembic.ini
│   ├── pytest.ini
│   └── requirements.txt
├── docs/
│   └── WINDOWS_SERVICES.md         # Local PostgreSQL & Memurai/Redis setup on Windows
├── frontend/
│   ├── src/
│   │   ├── components/             # Shared UI, layout, and support chat components
│   │   ├── context/                # Auth, cart, and backend health contexts
│   │   ├── hooks/                  # React context hooks
│   │   ├── layouts/                # Public and dashboard layouts
│   │   ├── pages/                  # Landing, auth, 404, and role dashboards
│   │   ├── routes/                 # Router configuration & ProtectedRoute
│   │   ├── services/               # Axios API client & SSE fetch client
│   │   ├── styles/                 # Global CSS & design tokens
│   │   └── utils/                  # Constants, formatters, validators, token storage
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.js
├── scripts/
│   ├── run-tests.ps1               # Runs backend pytest suite + frontend build
│   ├── start-backend.ps1           # Starts FastAPI dev server
│   └── start-frontend.ps1          # Starts Vite dev server
├── AI_USAGE.md
├── ARCHITECTURE.md
├── DEPLOYMENT.md
└── TESTING.md
```

---

## Prerequisites

- **Windows 10/11** with PowerShell 5.1+
- **Python 3.12+**
- **Node.js 20+** and **npm**
- **PostgreSQL 15+** running locally (default port `5432`)
- **Memurai Developer Edition** or **Redis via WSL2** running locally (default port `6379`)

For Docker-free installation and verification steps for PostgreSQL and Memurai/Redis on Windows, see [docs/WINDOWS_SERVICES.md](docs/WINDOWS_SERVICES.md).

---

## Local Installation Instructions

All commands below assume PowerShell starting from `D:\downloads\tomato`.

### 1. Start PostgreSQL and Memurai

```powershell
Get-Service -Name "postgresql*"
Get-Service -Name "Memurai"
memurai-cli ping
```

Expected response from `memurai-cli ping`: `PONG`.

Create the local database if it does not already exist:

```powershell
psql -U postgres -c "CREATE DATABASE tomato_live;"
```

### 2. Backend Setup

```powershell
cd D:\downloads\tomato\backend
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\pip.exe install -r requirements.txt
Copy-Item .env.example .env
```

Update `backend\.env` with your local `DATABASE_URL`, a random 32+ character `JWT_SECRET_KEY`, and your `PAYMENT_WEBHOOK_SECRET`.

### 3. Frontend Setup

```powershell
cd D:\downloads\tomato\frontend
npm install
Copy-Item .env.example .env
```

---

## Environment Variable Configuration

Copy `backend/.env.example` to `backend/.env` and `frontend/.env.example` to `frontend/.env`. Never commit `.env` files or real secrets.

Key backend variables:

| Variable | Default / Example | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://postgres:password@127.0.0.1:5432/tomato_live` | PostgreSQL connection string |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis / Memurai connection URL |
| `JWT_SECRET_KEY` | placeholder (replace with 32+ random chars) | HS256 JWT signing key |
| `PAYMENT_WEBHOOK_SECRET` | placeholder | HMAC-SHA256 webhook verification secret |
| `CORS_ORIGINS` | `http://localhost:5173` | Allowed frontend origins (comma-separated) |
| `RIDER_STALE_AFTER_SECONDS` | `60` | GPS staleness threshold |
| `DISPATCH_OFFER_EXPIRY_SECONDS` | `30` | Rider offer expiration window |
| `AI_API_KEY` | empty | Optional OpenAI-compatible LLM key (empty uses deterministic fallback) |
| `BATCHING_ENABLED` | `false` | Enables smart multi-order batching |
| `SURGE_DISPATCH_ENABLED` | `false` | Enables surge-aware dispatch priority |
| `SLA_PRIORITY_ENABLED` | `false` | Enables SLA-aware priority scoring |
| `RATE_LIMIT_ENABLED` | `true` | Enables Redis Lua API rate limiting |
| `EVAL_ACTORS_ENABLED` | `false` | Gates `POST /api/eval/actors` (`404` when false) |

Frontend variable:

| Variable | Default | Purpose |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `http://localhost:8000/api/v1` | Backend API base URL |

---

## Database Migration Instructions

From `D:\downloads\tomato\backend`:

```powershell
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current
```

Expected current revision: `0005_dispatch_batches (head)`.

---

## Startup Instructions

Run each component in its own PowerShell terminal.

### Backend API Server

```powershell
cd D:\downloads\tomato
.\scripts\start-backend.ps1
```

Or directly:

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify readiness:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/ready | ConvertTo-Json -Depth 5
```

### Dispatch Worker

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\python.exe -m app.workers.dispatch_worker
```

Stop gracefully with `Ctrl+C`.

### Frontend Development Server

```powershell
cd D:\downloads\tomato
.\scripts\start-frontend.ps1
```

Or directly:

```powershell
cd D:\downloads\tomato\frontend
npm run dev
```

Frontend URL: `http://localhost:5173`.

---

## Testing Instructions

Run the complete backend Pytest suite and frontend production build:

```powershell
cd D:\downloads\tomato
.\scripts\run-tests.ps1
```

Run the reproducible live PostgreSQL + Redis dispatch load simulator:

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\python.exe scripts\dispatch_simulator.py --quick
.\venv\Scripts\python.exe scripts\dispatch_simulator.py --orders 200 --riders 100 --restaurants 10 --customers 50 --capacity 2 --seed 42
```

Run the secret-safe production configuration validator:

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\python.exe -m app.config.production_check
```

For targeted test suites, simulator options, and the manual browser checklist, see [TESTING.md](TESTING.md).

---

## Demo Accounts & Seed Data

Tomato Live includes an idempotent, manually invoked demo seed script ([backend/scripts/seed_demo.py](backend/scripts/seed_demo.py)) that populates all four role dashboards with realistic sample data without overwriting existing user passwords or running automatically on startup.

**No passwords are hardcoded or published in this repository.** Demo passwords are supplied strictly via environment variables when seeding (minimum `8` characters locally, minimum `12` characters in `ENVIRONMENT=production`) and are never printed or logged.

### Evaluator Demo Accounts

| Role | Email | Password Env Var | Dashboard Route | Seeded Data & Access Scope |
| --- | --- | --- | --- | --- |
| **Customer** | `customer.demo@tomatolive.dev` | `DEMO_CUSTOMER_PASSWORD` | `/dashboard/customer` | 3 open restaurants, 12 menu items, 9 orders across lifecycle states, live tracking on active orders, and 1 grounded support conversation |
| **Restaurant** | `restaurant.demo@tomatolive.dev` | `DEMO_RESTAURANT_PASSWORD` | `/dashboard/restaurant` | Owns **Saffron Spice Kitchen** with incoming orders in `pending` (paid), `confirmed`, `preparing`, `ready_for_pickup`, `assigned`, `in_transit`, and `delivered` |
| **Rider** | `rider.demo@tomatolive.dev` | `DEMO_RIDER_PASSWORD` | `/dashboard/rider` | Available motorcycle rider (capacity `3`, active count `2`, 1 slot free) with `assigned` and `in_transit` deliveries plus completed history |
| **Admin (Read-Only)** | `admin.demo@tomatolive.dev` | `DEMO_ADMIN_PASSWORD` | `/dashboard/admin` | **Read-only** metrics access (`GET /api/admin/overview`, surge, SLA). All mutating requests return `HTTP 403`, and order/tracking/support reads are scoped exclusively to demo records (zero access to real customer data). |

> **Security:** Existing user passwords, roles, and statuses are **never** overwritten on re-seed. Never commit demo passwords or share a reusable production admin password publicly. For external evaluations, share non-privileged demo credentials privately or rotate them immediately after the review.

### Seeding & Resetting Demo Data

**Local PowerShell** (from `D:\downloads\tomato\backend`):

```powershell
$env:DEMO_CUSTOMER_PASSWORD = "<strong-local-customer-password>"
$env:DEMO_RESTAURANT_PASSWORD = "<strong-local-restaurant-password>"
$env:DEMO_RIDER_PASSWORD = "<strong-local-rider-password>"
$env:DEMO_ADMIN_PASSWORD = "<strong-local-admin-password>"

# Idempotent seed (safe to run repeatedly — never creates duplicates)
.\venv\Scripts\python.exe -m scripts.seed_demo

# Reset only demo-prefixed orders/conversations and re-seed (never touches non-demo data)
.\venv\Scripts\python.exe -m scripts.seed_demo --reset
```

**Production / Render Shell** (requires explicit env vars with `>= 12` chars and explicit confirmation flags):

```bash
# Additive idempotent seeding only (never deletes data)
python -m scripts.seed_demo --confirm-production

# Reset ONLY demo-prefixed orders/conversations (requires separate explicit flag)
python -m scripts.seed_demo --reset --confirm-production --confirm-production-reset
```

### Runtime Dependencies, Deployment & Limitations

- **Dispatch Worker Required for Live Dispatch:** Marking an order `ready_for_pickup` writes a real `order_ready` event to `dispatch_outbox_events`. Assigning it to a rider requires **Redis** and the standalone worker process (`python -m app.workers.dispatch_worker`). Do **not** assume live dispatch is operational if Redis or the dispatch worker is not running—`READY` orders will remain honestly in `ready_for_pickup` with a `pending` outbox event.
- **Sandbox Payment Simulation:** `POST /api/payments/{payment_id}/sandbox-simulate` is disabled when `ENVIRONMENT=production` (`HTTP 403`). Production payment verification uses HMAC-signed `POST /api/payments/webhook` requests.
- **Evaluator Hook (`POST /api/eval/actors`):** Remains strictly disabled by default (`EVAL_ACTORS_ENABLED=false`, returns `HTTP 404`) and never creates admin accounts.
- **Deployment Checklist:** See [DEPLOYMENT.md](DEPLOYMENT.md) for Render Web API (`uvicorn app.main:app`), Render Background Worker (`python -m app.workers.dispatch_worker`), `alembic upgrade head`, Redis, `CORS_ORIGINS`, and Vercel (`VITE_API_BASE_URL`) configuration.

---

## Security Considerations

- Passwords are hashed with Argon2id; user passwords and JWTs are never logged or returned in API responses.
- Public registration rejects the `admin` role.
- Payment webhooks verify HMAC-SHA256 over raw request bytes using `hmac.compare_digest` and reject stale timestamps.
- Authenticated SSE tracking sends JWTs in the `Authorization: Bearer` header via `fetch` + `ReadableStream`, never in URL query parameters.
- The AI support tool layer enforces a strict 5-tool allowlist, rejects unknown arguments, and checks order ownership inside every tool call.
- Rate limiting stores only SHA-256 hashed identity prefixes in Redis keys and ignores `X-Forwarded-For` / `X-Real-IP` unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true`.
- Keep `EVAL_ACTORS_ENABLED=false` outside dedicated evaluation runs.

---

## Performance and Scalability Considerations

- Dispatch work, offer expiration, and outbox publishing run outside HTTP request handlers in an independent worker process.
- PostgreSQL `FOR UPDATE SKIP LOCKED` allows multiple outbox publisher workers to claim disjoint batches without duplicate work.
- Redis GEO (`GEOSEARCH`) indexes rider coordinates for fast nearest-neighbor lookups; stale entries are evicted by the periodic sweeper.
- SSE tracking closes the PostgreSQL session before streaming so long-lived client connections do not hold pooled database connections.
- Redis Streams (`MAXLEN ~`) and bounded FIFO event deduplication keep replay memory bounded.
- Redis rate limiting executes atomically in a Lua script so multi-worker bursts cannot bypass limits.

---

## Known Limitations

- **No live deployment:** Deployment configuration is documented in [DEPLOYMENT.md](DEPLOYMENT.md), but the application has not been deployed to a cloud host.
- **Sandbox payments only:** No live payment gateway or real card processing is connected.
- **Approximate ETA and batch routing:** Distances and ETAs use straight-line Haversine distance divided by a configurable average speed rather than road routing or live traffic data.
- **Optional external LLM:** Without `AI_API_KEY`, customer support uses a deterministic database-grounded engine rather than an external language model.
- **Client-side JWT storage:** The SPA stores JWTs in `localStorage`; hardened production deployments should consider `HttpOnly`, `Secure`, `SameSite` cookies and server-side token revocation.
- **Redis/PostgreSQL compensation window:** Location writes compensate Redis on PostgreSQL failure using an optimistic timestamp check; without distributed 2PC, a narrow race remains between checking and rolling back Redis during simultaneous failures.
- **Optimistic multi-offer assignment:** A rider with capacity greater than 1 can briefly hold more concurrent pending offers than remaining capacity; PostgreSQL locking rejects excess accepts with `HTTP 409` and redispatches after expiry.
- **Admin directory and analytics charts:** Aggregate platform counts, surge zones, and SLA risk views are live; standalone user-editing, restaurant menu-editing, and historical time-series chart endpoints are not implemented.
- **Frontend chunk size:** Vite reports a standard bundle-size notice for the main JS chunk (code-splitting is not yet configured).

---

## Future Improvements

- Add self-service restaurant menu CRUD and store-settings management endpoints.
- Add road-network routing and live traffic ETA integration behind the existing `eta_service.py` interface.
- Add `HttpOnly` cookie session support and Redis-backed JWT revocation/logout blocklisting.
- Add historical delivery analytics time-series endpoints for the Admin Analytics view.
- Add dynamic route imports in Vite to split Leaflet and dashboard bundles.

---

## Additional Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — System design, database schema, locking rules, and diagrams.
- [TESTING.md](TESTING.md) — Test commands, load simulator, and manual verification checklist.
- [DEPLOYMENT.md](DEPLOYMENT.md) — Docker-free deployment guide and environment reference.
- [AI_USAGE.md](AI_USAGE.md) — Disclosure of AI-assisted development and AI support design.
- [docs/WINDOWS_SERVICES.md](docs/WINDOWS_SERVICES.md) — Installing PostgreSQL and Memurai/Redis on Windows.

---

## License

No license file is currently included in this repository.
