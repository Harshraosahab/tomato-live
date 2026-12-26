# Architecture Overview — Tomato Live (Part 1)

This document describes the foundational architecture established in Part 1 of **Tomato Live: Order Dispatch and Live Tracking Backend**.

---

## High-Level System Architecture

```mermaid
flowchart LR
    Browser["Browser (React 19 + Vite)"]
    Axios["Axios Client (apiClient.js)"]
    FastAPI["FastAPI App (/ & /api/v1)"]
    Middleware["CORS + RequestLoggingMiddleware"]
    Exceptions["Centralized Exception Handlers"]
    HealthSvc["Health Service"]
    SQLAlchemy["SQLAlchemy 2.0 Engine & Pool"]
    Postgres[("PostgreSQL")]
    RedisClient["Redis Client Manager"]
    Redis[("Redis")]

    Browser --> Axios
    Axios -->|"HTTP JSON + X-Request-ID"| Middleware
    Middleware --> FastAPI
    FastAPI --> Exceptions
    FastAPI --> HealthSvc
    HealthSvc -->|"SELECT 1"| SQLAlchemy
    SQLAlchemy --> Postgres
    HealthSvc -->|"PING"| RedisClient
    RedisClient --> Redis
```

---

## Frontend Architecture

- **Framework:** React 19 bundled with Vite 6 using plain JavaScript/JSX.
- **Styling:** Regular CSS (`variables.css`, `global.css`) and scoped CSS Modules (`*.module.css`) with a tomato-red (`#E23744`) design system.
- **Routing (`src/routes/`):** React Router DOM 7 separates public routes (`PublicLayout`), four role-scoped dashboard shells (`DashboardLayout`), a reusable `ProtectedRoute` wrapper (intentionally pass-through in Part 1 while auth is unimplemented), and a `NotFoundPage`.
- **State & Polling (`src/context/BackendStatusContext.jsx`):** Polls `/api/v1/health` and `/api/v1/health/ready` via `healthService.js`, surfacing four honest connection states: `checking`, `connected`, `degraded` (API alive but PostgreSQL/Redis down), and `offline`.
- **API Layer (`src/services/apiClient.js`):** Centralized Axios instance configured via `VITE_API_BASE_URL`, attaching `X-Request-ID` headers for cross-stack log correlation and normalizing backend error envelopes into `ApiError` instances.
- **Prepared Dependencies:** `leaflet` (OpenStreetMap tracking) and `recharts` (admin analytics) are installed without rendering fake maps or synthetic data.

---

## Backend Architecture

Organized into clear, single-responsibility layers under `backend/app/`:

1. **`config/`:** Typed Pydantic v2 `BaseSettings` (`settings.py`) parsing environment variables safely, including comma-separated `CORS_ORIGINS`.
2. **`core/`:** Constants, structured JSON logging (`StructuredJsonFormatter`), and centralized exception hierarchy/handlers (`AppException`, `NotFoundError`, `DependencyUnavailableError`, plus handlers for `RequestValidationError`, `StarletteHTTPException`, and unhandled `Exception`).
3. **`middleware/`:** `RequestLoggingMiddleware` assigns/propagates `X-Request-ID` and emits structured request duration logs.
4. **`database/`:**
   - `base.py`: SQLAlchemy 2.0 `DeclarativeBase` with deterministic constraint naming conventions.
   - `session.py`: Pooled engine creation (`pool_pre_ping`, `pool_size`, `max_overflow`, `pool_recycle`, `connect_timeout`), session factory, `get_db()` generator dependency, and `check_database_health()`.
   - `redis.py`: Lazy/lifespan-managed Redis client creation (`decode_responses=True`, socket timeouts), `get_redis()` dependency, and `check_redis_health()` using `PING`.
5. **`schemas/`:** Pydantic v2 response models for app info, liveness, readiness, and standardized errors.
6. **`services/`:** `health_service.py` orchestrates status payloads independently of HTTP routing.
7. **`api/`:** Dependency injection aliases (`SettingsDep`, `DbSessionDep`, `RedisDep`) and versioned `v1` router mounted at `/api/v1`. Root endpoints (`/`, `/health`, `/health/ready`) and OpenAPI docs (`/docs`, `/redoc`) are exposed on the app instance.
8. **Reserved Future Layers:** `models/`, `repositories/`, `workers/`, `websocket/`, and `integrations/` exist as clean package boundaries for upcoming parts.

---

## Application Lifecycle

1. **Startup (`lifespan`):**
   - Configures structured JSON logging based on `DEBUG`.
   - Initializes SQLAlchemy 2.0 engine and session factory (`init_db`). (Engine creation is lazy with respect to TCP sockets, so the process starts cleanly even if PostgreSQL is temporarily down, while `/health/ready` honestly reports `503`.)
   - Initializes the Redis client (`init_redis`).
2. **Request Handling:**
   - Passes through `CORSMiddleware` and `RequestLoggingMiddleware`.
   - Validates input/output via Pydantic v2 schemas.
   - Catches and maps all errors into `{ "success": false, "error": { "code", "message", "details" } }`.
3. **Shutdown (`lifespan`):**
   - Closes the Redis client (`close_redis`).
   - Disposes the SQLAlchemy engine and releases pooled connections (`dispose_db`).

---

## Alembic Migration Foundation

`backend/alembic/env.py` reads `DATABASE_URL` directly from `app.config.settings.get_settings()` (escaping `%` for `ConfigParser` safety) and binds `target_metadata = Base.metadata` from `app.models`. All 13 domain models are imported and registered in `backend/app/models/__init__.py`.

Initial migration revision: `0001_initial_schema` (`backend/alembic/versions/0001_initial_schema.py`).

---

## Database Architecture & Entity-Relationship Diagram (Part 2)

```mermaid
erDiagram
    users ||--o{ restaurants : "owns (owner_user_id)"
    users ||--o| rider_profiles : "has profile (user_id)"
    users ||--o{ orders : "places (customer_user_id)"
    users ||--o{ order_status_history : "changes (changed_by_user_id)"
    users ||--o{ idempotency_records : "scopes (user_id)"
    users ||--o{ support_conversations : "opens (customer_user_id)"

    restaurants ||--o{ menu_items : "offers (restaurant_id)"
    restaurants ||--o{ orders : "fulfills (restaurant_id)"

    rider_profiles ||--o{ orders : "delivers (assigned_rider_id)"
    rider_profiles ||--o{ rider_locations : "reports (rider_id)"
    rider_profiles ||--o{ dispatch_offers : "receives (rider_id)"

    orders ||--o{ order_items : "contains (order_id)"
    menu_items ||--o{ order_items : "referenced by (menu_item_id)"
    orders ||--o{ payments : "paid via (order_id)"
    orders ||--o{ order_status_history : "tracks (order_id)"
    orders ||--o{ dispatch_offers : "dispatched via (order_id)"
    orders ||--o{ support_conversations : "linked to (order_id)"

    users {
        uuid id PK
        string full_name
        string email UK
        string phone_number
        string password_hash
        enum role
        enum account_status
        timestamptz created_at
        timestamptz updated_at
    }
    restaurants {
        uuid id PK
        uuid owner_user_id FK
        string name
        numeric latitude
        numeric longitude
        enum operating_status
        timestamptz created_at
        timestamptz updated_at
    }
    rider_profiles {
        uuid id PK
        uuid user_id FK
        enum vehicle_type
        enum availability_status
        int max_order_capacity
        int current_active_order_count
        timestamptz created_at
        timestamptz updated_at
    }
    menu_items {
        uuid id PK
        uuid restaurant_id FK
        string name
        numeric price
        bool is_available
        timestamptz created_at
        timestamptz updated_at
    }
    orders {
        uuid id PK
        uuid customer_user_id FK
        uuid restaurant_id FK
        uuid assigned_rider_id FK
        enum order_status
        numeric subtotal
        numeric delivery_fee
        numeric total
        string idempotency_key
        timestamptz created_at
        timestamptz updated_at
    }
    order_items {
        uuid id PK
        uuid order_id FK
        uuid menu_item_id FK
        int quantity
        numeric unit_price
        numeric item_subtotal
    }
    payments {
        uuid id PK
        uuid order_id FK
        string payment_provider
        string provider_transaction_id UK
        numeric amount
        enum payment_status
        timestamptz created_at
        timestamptz updated_at
    }
    order_status_history {
        uuid id PK
        uuid order_id FK
        enum previous_status
        enum new_status
        uuid changed_by_user_id FK
        timestamptz created_at
    }
    rider_locations {
        uuid id PK
        uuid rider_id FK
        numeric latitude
        numeric longitude
        timestamptz recorded_at
    }
    dispatch_offers {
        uuid id PK
        uuid order_id FK
        uuid rider_id FK
        enum offer_status
        timestamptz expires_at
        timestamptz accepted_at
        timestamptz created_at
    }
    idempotency_records {
        uuid id PK
        uuid user_id FK
        string idempotency_key
        string request_fingerprint
        jsonb stored_response
        timestamptz created_at
    }
    webhook_events {
        uuid id PK
        string provider_event_id UK
        string event_type
        enum processing_status
        jsonb payload
        timestamptz created_at
        timestamptz processed_at
    }
    support_conversations {
        uuid id PK
        uuid customer_user_id FK
        uuid order_id FK
        enum conversation_status
        timestamptz created_at
        timestamptz updated_at
    }
```

### Table Responsibilities

| Table | Responsibility |
|-------|----------------|
| `users` | Accounts for `customer`, `restaurant`, `rider`, and `admin` roles with hashed passwords and unique emails. |
| `restaurants` | Partner stores with location coordinates (`Numeric(9, 6)`) and operating status. |
| `rider_profiles` | One-to-one rider profile storing vehicle type, availability, and order capacity limits. |
| `menu_items` | Purchasable dishes owned by restaurants with exact decimal pricing. |
| `orders` | Core order record with pricing snapshot, delivery coordinates, rider assignment, and per-customer idempotency key. |
| `order_items` | Line items capturing point-in-time `unit_price`, `quantity`, and `item_subtotal`. |
| `payments` | Payment attempt/settlement records linked to orders with unique non-null provider transaction IDs. |
| `order_status_history` | Append-only audit log of order status transitions and actor attribution. |
| `rider_locations` | Time-series GPS coordinate samples for riders. |
| `dispatch_offers` | Time-bounded delivery offers sent to riders with expiry and acceptance timestamps. |
| `idempotency_records` | Per-user request idempotency keys, request fingerprints, and stored JSONB responses. |
| `webhook_events` | Inbound webhook ledger deduplicated by unique `provider_event_id`. |
| `support_conversations` | Customer support threads optionally linked to an order. |

### Key Constraints & Indexes

- **Unique:** `users.email`, `rider_profiles.user_id`, `payments.provider_transaction_id` (nullable — multiple NULLs allowed in PostgreSQL), `webhook_events.provider_event_id`, `(orders.customer_user_id, orders.idempotency_key)`, `(idempotency_records.user_id, idempotency_records.idempotency_key)`.
- **Check constraints:** positive menu price (`price > 0`), positive payment amount (`amount > 0`), positive order item quantity/price/subtotal and `item_subtotal = unit_price * quantity`, non-negative order financials and `total = subtotal + delivery_fee`, rider capacity (`max_order_capacity >= 1`, `0 <= current_active_order_count <= max_order_capacity`), valid latitude (`-90..90`) / longitude (`-180..180`), and chronological timestamps (`accepted_at >= created_at`, `processed_at >= created_at`).
- **Delete behavior:** `RESTRICT` on core history references (`orders.customer_user_id`, `orders.restaurant_id`, `order_items.menu_item_id`, `payments.order_id`, `restaurants.owner_user_id`, `support_conversations.customer_user_id`); `SET NULL` on optional references (`orders.assigned_rider_id`, `order_status_history.changed_by_user_id`, `support_conversations.order_id`); `CASCADE` on owned child records (`menu_items`, `order_items`, `order_status_history`, `dispatch_offers`, `rider_profiles`, `rider_locations`, `idempotency_records`).
- **Composite indexes:** `ix_menu_items_restaurant_available`, `ix_orders_status_created_at`, `ix_orders_restaurant_status`, `ix_orders_customer_created_at`, `ix_order_status_history_order_created_at`, `ix_rider_locations_rider_recorded_at`, `ix_dispatch_offers_order_status`, `ix_dispatch_offers_rider_status`, `ix_support_conversations_customer_status`.

### PostgreSQL Enum Types

- `user_role_enum`: `customer`, `restaurant`, `rider`, `admin`
- `account_status_enum`: `active`, `inactive`, `suspended`
- `restaurant_operating_status_enum`: `open`, `closed`, `paused`
- `vehicle_type_enum`: `bicycle`, `scooter`, `motorcycle`, `car`
- `rider_availability_enum`: `available`, `busy`, `offline`
- `order_status_enum`: `pending`, `confirmed`, `preparing`, `ready_for_pickup`, `assigned`, `picked_up`, `in_transit`, `delivered`, `cancelled`
- `payment_status_enum`: `pending`, `successful`, `failed`, `refunded`
- `dispatch_offer_status_enum`: `pending`, `accepted`, `rejected`, `expired`, `cancelled`
- `webhook_processing_status_enum`: `pending`, `processed`, `failed`, `ignored`
- `conversation_status_enum`: `open`, `resolved`, `closed`

---

## Order Management, State Machine & Idempotency (Part 4)

### Order State Machine

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> confirmed: Restaurant / Admin
    pending --> cancelled: Restaurant / Admin
    confirmed --> preparing: Restaurant / Admin
    confirmed --> cancelled: Restaurant / Admin
    preparing --> ready_for_pickup: Restaurant / Admin
    preparing --> cancelled: Restaurant / Admin
    ready_for_pickup --> assigned: Reserved (Dispatch)
    assigned --> picked_up: Reserved (Rider)
    picked_up --> in_transit: Reserved (Rider)
    in_transit --> delivered: Reserved (Rider)
    delivered --> [*]
    cancelled --> [*]
```

Only `pending -> confirmed|cancelled`, `confirmed -> preparing|cancelled`, and `preparing -> ready_for_pickup|cancelled` are permitted via `POST /api/orders/{order_id}/status` in Part 4. Invalid or reserved transitions return `HTTP 409 Conflict`. Every successful update runs inside a transaction using `SELECT ... FOR UPDATE` (on PostgreSQL) plus a conditional atomic `UPDATE orders ... WHERE id = :id AND order_status = :expected` and inserts an immutable `OrderStatusHistory` row.

### Idempotency Design (`POST /api/orders`)

1. Client sends required `Idempotency-Key` header scoped to `(authenticated customer user_id, idempotency_key)`.
2. Backend computes a deterministic SHA-256 `request_fingerprint` over canonical JSON (`operation`, `restaurant_id`, aggregated sorted `items`, `delivery_address`, normalized `delivery_latitude` and `delivery_longitude`).
3. If the key already exists with a **matching** fingerprint, the stored JSON response is replayed (`HTTP 200`, `X-Idempotent-Replay: true`) without creating another order.
4. If the key already exists with a **different** fingerprint, the backend returns `HTTP 409 Conflict`.
5. On a new request, `Order`, `OrderItem`s, initial `OrderStatusHistory`, and `IdempotencyRecord` are committed in **one atomic database transaction**. Failed validations roll back completely so no misleading idempotency record remains.
6. Simultaneous duplicate requests are serialized by PostgreSQL unique constraints (`uq_idempotency_records_user_id_idempotency_key` and `uq_orders_customer_user_id_idempotency_key`); losing transactions roll back and replay the winning response.

---

## Payment Integration & Secure Webhook Processing (Part 5)

### Official Webhook Contract (`POST /api/payments/webhook`)
- **Signature header:** `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256>`
- **Signed payload:** `HMAC-SHA256(PAYMENT_WEBHOOK_SECRET, "<t>.<raw_body_bytes>")` using exact raw request body bytes and constant-time comparison (`hmac.compare_digest`).
- **Replay protection:** rejects timestamps older or newer than `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (default `300` s).
- **Mandatory JSON payload (no extra mandatory fields):**
  ```json
  { "id": "evt_123", "type": "payment.succeeded", "data": { "order_id": "order_123", "amount": 500 } }
  ```

### Webhook Idempotency, Concurrency & Payment Gate
1. Signature verification and payload/amount checks run before mutating payment state.
2. Event ID is claimed atomically via `INSERT INTO webhook_events (provider_event_id, ...)` backed by PostgreSQL unique index `ix_webhook_events_provider_event_id`.
3. Duplicate sequential or concurrent webhook deliveries catch `IntegrityError`, roll back, and return `200 OK` with `"status": "duplicate"` and `X-Webhook-Duplicate: true`.
4. Order and Payment rows are locked with `SELECT ... FOR UPDATE` on PostgreSQL; amount is checked strictly against `Order.total` using `Decimal`.
5. Late `payment.failed` or repeated `payment.succeeded` events on an already-paid order are safely marked `ignored` without downgrading or double-applying payment.
6. **State-machine payment gate:** `transition_order_status()` rejects `pending -> confirmed` with `HTTP 409` unless a `Payment` row with `payment_status = successful` exists for that order.
7. **Local sandbox flow:** `POST /api/payments/{payment_id}/sandbox-simulate` (disabled in `production`) signs a webhook server-side and routes through the exact same verifier and transaction pipeline; `PAYMENT_WEBHOOK_SECRET` is never exposed to the frontend.

---

## Rider Location Management & Redis GEO Presence (Part 6)

### Redis Key Strategy
| Key | Type | Purpose |
|-----|------|---------|
| `riders:geo` | Sorted Set (GEO) | Stores latest `(lng, lat)` indexed by `rider_profile.id` for `GEOSEARCH` radius lookups. |
| `riders:last_seen` | Hash | Maps `rider_profile.id` → UTC Unix timestamp of last valid GPS ping. |
| `rider:location:<rider_id>` | Hash (TTL 3600s) | Latest telemetry metadata (`lat`, `lng`, `accuracy`, `heading`, `speed`, `recorded_at`, `last_seen_ts`). |

### Presence & Stale-Rider Detection
- `POST /api/riders/{rider_id}/location` snapshots the prior Redis state (including `rider:location:<id>` TTL), writes Redis GEO + `riders:last_seen` + metadata in one pipeline, and then inserts a `RiderLocation` row in PostgreSQL.
  - If Redis fails, the API returns `HTTP 503` without writing PostgreSQL.
  - If PostgreSQL fails after Redis succeeds, the DB transaction rolls back, Redis is compensated back to its previous snapshot (or deleted if none existed) **only if no newer GPS ping superseded it** (optimistic `riders:last_seen` timestamp check), and the API returns `HTTP 503`.
  - *Cross-system consistency limitations:* Without distributed two-phase commit (2PC) or server-side Lua compare-and-restore across Redis and PostgreSQL, (1) a narrow race window remains between the timestamp check and pipeline rollback during compensation, and (2) simultaneous PostgreSQL failure and Redis compensation failure can leave temporary drift until the next valid GPS ping or stale-rider sweep (explicitly logged with `compensation_failed=True`, `redis_compensation_status="failed"`).
- **Presence vs. availability separation:**
  - `presence_status` (`online` / `offline`, `is_online`) is derived **strictly** from GPS last-seen freshness (`age <= RIDER_STALE_AFTER_SECONDS`, default `60` s).
  - `availability_status` (`available` / `busy` / `offline`) is independent: a GPS ping refreshes presence to `online` without changing an explicitly `offline` or `busy` availability status.
- **Periodic stale-rider sweeper (`app/workers/rider_presence_sweeper.py`):** Started inside FastAPI `lifespan` (`RIDER_PRESENCE_SWEEPER_ENABLED=true`, every `RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS=15` s; skipped when `ENVIRONMENT=test`). Runs in a worker thread via `asyncio.to_thread` and shuts down gracefully before Redis/DB disposal. Invokes `detect_and_mark_stale_riders()` using shared Redis and PostgreSQL connections with zero in-memory timers, removing stale and orphan `riders:geo` members (and safely treating malformed `riders:last_seen` timestamps as stale) and updating `AVAILABLE` riders to `OFFLINE` (never downgrading `BUSY` riders).

---

## Background Dispatch Queue, Transactional Outbox & Rider Offers (Part 7)

### Transactional Outbox (`dispatch_outbox_events`)
- **Migration:** `0002_dispatch_outbox_events` (`outbox_event_status_enum`: `pending`, `published`, `failed`; unique `event_id`; composite index `(status, next_retry_at, created_at)`).
- **Atomic Persistence (`app/services/dispatch_outbox_service.py`):**
  - Transitioning a paid order `preparing -> ready_for_pickup`, rejecting a pending offer (`offer_rejected`), or expiring an overdue offer (`offer_expired`) writes its `DispatchOutboxEvent` row inside the **same PostgreSQL transaction** as the domain state update.
  - Restaurant HTTP requests return immediately after the PostgreSQL commit without touching Redis or running rider selection. A Redis outage can no longer silently lose dispatch events.
- **At-Least-Once Publisher:** Integrated into `dispatch_worker.py` (`publish_pending_outbox_events()`). Claims due `pending` rows (using `SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL so multiple publishers claim disjoint batches), publishes each stable `event_id` to Redis Streams (`dispatch:jobs`), and marks the row `published` only after Redis acknowledges `XADD`. Transient Redis errors keep the row `pending` with incremented `attempts`, secret-free `last_error`, and bounded exponential `next_retry_at` backoff (`DISPATCH_OUTBOX_BASE_BACKOFF_SECONDS` .. `DISPATCH_OUTBOX_MAX_BACKOFF_SECONDS`).
- **Consumer Idempotency:** Because outbox publishing is at-least-once, `process_dispatch_job()` checks a Redis dedup marker (`dispatch:processed_events:<event_id>`, TTL `DISPATCH_EVENT_DEDUP_TTL_SECONDS`) **and** verifies PostgreSQL state (no duplicate active `pending` offer, order still `ready_for_pickup` and unassigned).

### Queue & Worker Architecture
- **Durable Queue (`app/services/dispatch_queue_service.py`):** Redis Streams (`dispatch:jobs`) with consumer group (`dispatch_workers`, created idempotently from ID `0` with `MKSTREAM`) using the shared Redis client singleton.
- **Standalone Worker (`app/workers/dispatch_worker.py`):** Run independently via `python -m app.workers.dispatch_worker`. Each cycle executes: (1) authoritative 30s offer expiry sweep (`expire_overdue_offers`), (2) pending outbox publication (`publish_pending_outbox_events`), (3) pending-entry recovery via `XAUTOCLAIM` (`reclaim_pending_jobs`), and (4) new-message consumption via `XREADGROUP`. Retries transient processing errors up to `DISPATCH_JOB_MAX_RETRIES`, then records in `dispatch:jobs:dlq` and `XACK`s.

### Official External Order Status Mapping (`order_state_machine.py`)
| Internal `OrderStatus` | Official `external_status` | Exposed Transition Status |
|---|---|---|
| `pending` | `PLACED` | Active (customer creation) |
| `confirmed` | `ACCEPTED` | Active (restaurant/admin; payment verified required) |
| `preparing` | `ACCEPTED` | Active (restaurant/admin) |
| `ready_for_pickup` | `READY` | Active (restaurant/admin; triggers `order_ready` outbox) |
| `assigned` | `READY` | Active (rider offer accept; awaiting pickup) |
| `picked_up` | `PICKED_UP` | Active (assigned rider only) |
| `in_transit` | `PICKED_UP` | Active (assigned rider only) |
| `delivered` | `DELIVERED` | Active (assigned rider only; releases rider capacity) |
| `cancelled` | `CANCELLED` | Active (restaurant/admin prior to pickup) |

### Rider Selection & Offer Lifecycle
- **Rider Selection (`app/services/dispatch_service.py`):** Reuses Part 6 `find_nearby_riders()` (radius `DISPATCH_SEARCH_RADIUS_KM`, cap `DISPATCH_MAX_CANDIDATES`, sorted nearest-first, stale riders `> 60s` excluded) and filters authoritatively against PostgreSQL: active user account, `AVAILABLE` status, capacity remaining, and no prior `PENDING`/`REJECTED`/`EXPIRED`/`ACCEPTED` offer for the order. If none qualify, the order explicitly remains `ready_for_pickup` (dispatch-pending).
- **Offer Lifecycle & APIs:** Reuses `DispatchOffer` with default 30s UTC expiry (`DISPATCH_OFFER_EXPIRY_SECONDS`):
  - `GET /api/riders/{rider_id}/offers` → `{ "offers": [{ "offer_id", "order_id", "external_order_status", ... }] }` (no customer PII)
  - `POST /api/riders/{rider_id}/offers/{offer_id}/accept` → conditionally updates offer (`accepted`), order (`assigned`), rider (`busy`, active count +1), and `OrderStatusHistory` in one transaction.
  - `POST /api/riders/{rider_id}/offers/{offer_id}/reject` → marks offer `rejected` (or `expired` once only via `rowcount == 1`) and records the outbox redispatch event atomically.
- **Canonical Locking Strategy & Deadlock Prevention (Part 8):** See section below.

---

## Concurrency Safety, Locking & Multi-Worker Dispatch (Part 8)

### Discovered Race Conditions Addressed
1. **Unprotected offer acceptance:** `accept_rider_offer()` previously relied on unlocked reads and stale `RiderProfile` snapshots without checking `User.account_status` inside the transaction.
2. **Capacity-2 bug:** Previously, `accept_rider_offer()` unconditionally marked a rider `BUSY` after accepting a single order even when `max_order_capacity == 2`.
3. **Missing DB guard against duplicate active offers:** Multiple workers losing Redis dedup markers could simultaneously insert two `pending` offers for the same order.
4. **Redis I/O and unlocked `Order` in `process_dispatch_job()`:** Offers were previously inserted without re-locking `Order` and `RiderProfile` after calling Redis GEO.
5. **Offer acceptance vs. expiration vs. cancellation races:** Without consistent row locks across `accept_rider_offer()`, `expire_overdue_offers()`, `reject_rider_offer()`, and `transition_order_status()`, concurrent operations could deadlock or leave a cancelled order with pending offers.
6. **Unlocked rider decrement on `delivered` and stale sweeper interference:** `detect_and_mark_stale_riders()` could flip a capacity-2 rider carrying 1 active order to `offline`.

### Canonical PostgreSQL Lock Acquisition Order
Every critical transaction acquires `SELECT ... FOR UPDATE` row locks (with `populate_existing=True` so ORM reads always reflect post-lock DB state) in a strict total order:

1. **`Order`**
2. **`DispatchOffer`** (ordered by `id ASC` when locking multiple)
3. **`RiderProfile`**

| Operation | Lock Order | Notes |
|---|---|---|
| `process_dispatch_job()` | Phase 1: `Order → DispatchOffer`; Phase 2: *no locks* (Redis GEO); Phase 3: `Order → DispatchOffer → RiderProfile` | Zero Redis/network I/O under DB locks; `IntegrityError` fallback on partial unique index |
| `accept_rider_offer()` | `Order → DispatchOffer → RiderProfile` | Re-verifies account active, `AVAILABLE`, capacity, expiry, and eligibility; conditional `UPDATE`s as defense-in-depth |
| `reject_rider_offer()` | `Order → DispatchOffer` | Creates `offer_rejected` (or `offer_expired` once) outbox row atomically |
| `expire_overdue_offers()` | `Order → DispatchOffer` (sorted by `order_id, id`) | Cannot overwrite an already-accepted offer |
| `transition_order_status()` | `Order → DispatchOffer` (cancel) / `Order → RiderProfile` (deliver) | Cancelling cancels all `pending` offers atomically; delivering decrements count safely |

### Database Constraints (Migration `0003_part8_concurrency_indexes`)
- `uq_dispatch_offers_one_pending_per_order`: partial unique index on `dispatch_offers (order_id) WHERE offer_status = 'pending'`.
- `uq_dispatch_offers_one_accepted_per_order`: partial unique index on `dispatch_offers (order_id) WHERE offer_status = 'accepted'`.
- Existing `rider_profiles` check constraints (`max_capacity_positive`, `active_orders_non_negative`, `active_orders_within_capacity`) remain active.

### Deadlock & Serialization Retries (`app/database/tx.py`)
- `run_with_tx_retry()` retries pure single-transaction DB callables up to 2 times after rollback on PostgreSQL SQLSTATE `40P01` (`deadlock_detected`) and `40001` (`serialization_failure`).
- Non-retryable exceptions are never swallowed, and Redis/network side effects always execute **outside** retried DB transactions.

### Rider Capacity Protection
- On accept: `new_count = current_active_order_count + 1`; rider becomes `BUSY` when `new_count >= max_order_capacity`, otherwise stays `AVAILABLE` (supports `capacity >= 2`).
- On deliver: `new_count = max(0, current_active_order_count - 1)`; rider returns to `AVAILABLE` when `BUSY` and `new_count < max_order_capacity`.
- `detect_and_mark_stale_riders()` only marks `AVAILABLE` riders `OFFLINE` when `current_active_order_count == 0`.

---

## Real-Time Order Tracking & Approximate ETA (Part 9)

### SSE & Hybrid Redis Architecture
```mermaid
flowchart LR
    Commit["PostgreSQL Commit\n(Order / Offer / RiderLocation)"] -->|"post-commit only\n(no DB locks held)"| Pub["publish_tracking_event()"]
    Pub --> Dedup["SET order:tracking:pub_dedup:<event_id> NX EX 300"]
    Pub --> Stream["Redis Stream\norder:tracking:stream:<order_id>\n(XADD MAXLEN ~ + EXPIRE)"]
    Pub --> PubSub["Redis Pub/Sub\norder:tracking:channel:<order_id>\n(PUBLISH)"]
    Stream -->|"Last-Event-ID replay\n(XRANGE exclusive)"| SSE["GET /api/orders/{order_id}/track\n(FastAPI StreamingResponse)"]
    PubSub -->|"low-latency push"| SSE
    SSE -->|"fetch + ReadableStream\n(Authorization: Bearer)"| UI["OrderTrackingView.jsx\n(Leaflet + OpenStreetMap)"]
```

- **Authoritative State & Outage Durability:** PostgreSQL remains the single source of truth; Redis failures never roll back or fail committed order/location writes.
  - **Critical lifecycle events (`order_status_updated`, `order_delivered`, `order_cancelled`):** Enqueued into the existing `dispatch_outbox_events` table with `aggregate_type="order_tracking"` and stable `event_id`s **inside the same PostgreSQL transaction** as `transition_order_status()` and `accept_rider_offer()` (zero schema change, zero process-crash loss window). After commit (outside DB locks), `publish_committed_tracking_event()` attempts immediate low-latency delivery via `publish_tracking_event_with_status()` and marks the row `PUBLISHED` on `"published"` or `"duplicate"`. If Redis `XADD` fails (dedup claim released) or the process crashes after commit, the `PENDING` row remains in PostgreSQL and `publish_pending_outbox_events()` in `dispatch_worker.py` retries it with bounded exponential backoff once Redis recovers. Part 7 dispatch assertions scope queries to `aggregate_type="order"`.
  - **High-frequency telemetry (`rider_location_updated`, `eta_updated`):** Intentionally kept best-effort (latest GPS is already persisted in `rider_locations` and Redis GEO).
- **Session Safety:** `GET /api/orders/{order_id}/track` authenticates, authorizes (`ADMIN` any; `CUSTOMER` own else `404`; `RESTAURANT` own else `404`; `RIDER` assigned else `403`), builds the initial snapshot, and calls `db.close()` **before** returning the `StreamingResponse`.
- **Event Envelope:** Stable `event_id`, `event_type` (`tracking_snapshot`, `order_status_updated`, `rider_location_updated`, `eta_updated`, `order_delivered`, `order_cancelled`), `order_id`, UTC `timestamp`, and non-PII `payload`.
- **Example SSE Frame:**
```text
id: 1735152000123-0
event: rider_location_updated
data: {"id":"1735152000123-0","event_id":"uuid","event_type":"rider_location_updated","order_id":"uuid","timestamp":"2026-12-25T18:40:00+00:00","payload":{"rider_id":"uuid","lat":12.968,"lng":77.598,"location_fresh":true}}
```
- **Subscribe-Before-Replay & Reconnect:** Clients send the last received Redis Stream ID in `Last-Event-ID`. `stream_order_tracking_events()` subscribes to Redis Pub/Sub **before** reading replay/emitting the snapshot (closing the subscribe-after-replay race), catches up any events written between snapshot build and subscribe, deduplicates overlap by stable `event_id` using a bounded FIFO `OrderedDict` (max 500 IDs, no bulk `.clear()`), and falls back to `tracking_snapshot` if `Last-Event-ID` was trimmed (`MAXLEN ~ 200`), expired (`TTL 86400s`), or malformed. On mid-stream Redis Pub/Sub drop, it emits `retry: 3000`, re-subscribes, replays missed events from `last_stream_id`, and always unsubscribes/closes Pub/Sub in `finally:`.
- **Duplicate Location Suppression:** `should_publish_rider_location()` rounds coordinates to 5 decimals (~1.1 m) and skips redundant broadcasts via `order:tracking:last_loc:<rider_id>`.

### ETA Calculation (`app/services/eta_service.py`)
- Computes great-circle Haversine distance (`EARTH_RADIUS_KM = 6371.0`) divided by `ETA_AVERAGE_SPEED_KMH` (default `25.0` km/h), rounded up (`max(1, ceil(minutes))`).
- Targets restaurant coordinates while `assigned` and customer delivery coordinates while `picked_up` or `in_transit`.
- Returns `null` when coordinates are missing, stale (`location_fresh != True`), or the order is not in an active rider leg. Always marked `is_approximate: true`, `method: "haversine_straight_line_estimate"` (does **not** claim road routing or live traffic).

### Security & Frontend Notes
- JWTs are sent strictly via the `Authorization: Bearer <token>` header using a `fetch()` + `ReadableStream` SSE client (`frontend/src/services/trackingService.js`), never in URL query parameters.
- Leaflet uses `L.divIcon` markers (no Vite PNG asset path issues) and renders only real coordinates from the backend. No fabricated movement or mock rider coordinates.
- Zero Alembic migrations required for Part 9.
- Swagger UI (`/docs`) documents the snapshot and SSE endpoints, though interactive SSE streaming is best verified via `curl.exe -N` or the React Live Tracking UI.

---

## AI-Powered Order Support (Part 10)

```mermaid
flowchart LR
    UI["SupportChat.jsx\n(React 19 + CSS Modules)"] -->|"POST /api/support/ask\n(JWT Bearer)"| API["support.py Router"]
    API --> Svc["support_service.py\n(Order Resolution + History)"]
    Svc --> DB[("PostgreSQL\nsupport_conversations\nsupport_messages")]
    Svc --> Tools["support_tool_service.py\n(Allowlist + Pydantic Args + Auth)"]
    Tools --> P9["Part 9 tracking_event_service\n& eta_service"]
    Tools --> Delay["delay_classification_service.py"]
    Svc --> AI["ai_provider_service.py\n(OpenAI-compat httpx / Fallback)"]
```

- **Database Migration (`0004_support_messages`):** Reuses `support_conversations` from Part 2 and adds `support_messages` (`conversation_id` FK ON DELETE CASCADE, `sender_role`, `content`, `order_id`, `delay_category`, `tools_used` JSON, `grounded_in_order_data`, `provider`, `created_at`). Needed because `support_conversations` only stores metadata and cannot persist multi-turn chat history across restarts.
- **Tool Allowlist & Security:** `execute_support_tool()` enforces an explicit 5-tool allowlist (`get_order_status`, `get_order_tracking`, `get_payment_status`, `get_dispatch_status`, `classify_delivery_delay`), forbids extra arguments (`ConfigDict(extra="forbid")`), and runs `authorize_order_tracking()` inside **every** tool invocation. Never exposes email, phone, full name, password hash, payment secrets/transaction IDs, system prompts, or internal queue secrets.
- **Order Resolution:** When `order_id` is omitted, auto-selects a single active order, asks a clarification question (`needs_clarification=True`, `candidate_order_ids=[...]`) when multiple active orders exist, or picks the most recent completed order.
- **Provider Abstraction & Fallback:** Calls `{AI_BASE_URL}/chat/completions` with tool definitions and bounded tool-call rounds (max 3) via `httpx` when `AI_API_KEY` is configured and `AI_PROVIDER != "fallback"`. On missing key, timeout, HTTP error, or malformed output, falls back cleanly to the deterministic data-grounded engine and reports `provider="deterministic_fallback"`.
- **Delay Classification:** Classifies strictly from verifiable timestamps and state (`PAYMENT_PENDING`, `RESTAURANT_ACCEPTANCE_DELAY`, `PREPARATION_DELAY`, `WAITING_FOR_RIDER`, `RIDER_ASSIGNMENT_DELAY`, `RIDER_PICKUP_DELAY`, `IN_TRANSIT_DELAY`, `LOCATION_UNAVAILABLE`, `NO_DELAY_DETECTED`, `UNKNOWN`). Returns evidence list, confidence score, and `is_approximate=True`.

---

## Smart Order Batching (Part 11 — Optional Bonus)

- **Database Schema (`0005_dispatch_batches`):**
  - `dispatch_batches`: `rider_id`, `batch_status` (`created`, `assigned`, `pickup_in_progress`, `in_transit`, `completed`, `cancelled`), `max_capacity >= 2`, `current_order_count` within capacity, `total_route_distance_km >= 0`, `estimated_completion_minutes`, `estimated_completion_at`, `completed_at`.
  - `dispatch_batch_orders`: `batch_id`, `order_id`, unique `(batch_id, order_id)`, unique `(batch_id, stop_sequence)`, `CHECK (delivery_sequence > pickup_sequence)`, and partial unique index `uq_dispatch_batch_orders_one_active_per_order` (`WHERE is_active = true`).
- **Matching & Greedy Route Ordering (`app/services/batch_service.py`):**
  - Bounded query (limit 20) for eligible `ready_for_pickup`, paid, unassigned, non-batched orders.
  - Pairwise Haversine compatibility checks for `BATCH_MAX_PICKUP_DISTANCE_KM` and `BATCH_MAX_DELIVERY_DISTANCE_KM`.
  - Greedy nearest-feasible-stop heuristic starting from the rider's fresh GPS location enforces every pickup before its corresponding delivery and rejects routes exceeding `BATCH_MAX_ROUTE_DISTANCE_KM`. Clearly flagged approximate (straight-line Haversine, not road navigation).
- **Concurrency & Dispatch Integration:**
  - Inside `process_dispatch_job()`, runs only when `BATCHING_ENABLED=true`; falls back seamlessly to single-order offer dispatch when disabled or no compatible batch exists.
  - Phase 1 runs unlocked candidate lookup + Redis GEO; Phase 2 locks `Order (sorted id ASC) → DispatchOffer (sorted id ASC) → RiderProfile` via `run_with_tx_retry()`, updates capacity atomically, cancels lingering pending offers, enqueues atomic `order_tracking` outbox events, and handles `IntegrityError` cleanly; Phase 3 publishes committed tracking events post-commit.
  - `sync_batch_on_order_status_change()` runs inside `transition_order_status()` so cancelling or delivering one order preserves other valid orders in the batch and only marks the batch `COMPLETED` when all active orders finish.
- **Privacy & Tracking:** `GET /api/batches/{batch_id}` and Part 9 `tracking_snapshot.batch_info` never expose other customers' names, phones, emails, exact addresses, or unrelated order IDs.

---

## Surge-Aware Dispatch (Part 12 — Optional Bonus)

- **Priority Only (No Surge Pricing):** Modifies dispatch queue processing order inside `dispatch_worker.py` (`prioritize_dispatch_jobs()`) strictly outside PostgreSQL locks. Never modifies `Order.total`, `delivery_fee`, or payment records.
- **Dynamic Grid Zones (`zone_key_for_coords()`):** Groups eligible order pickup coordinates into cells sized by `SURGE_ZONE_RADIUS_KM` (`lat_step = radius_km / 111.0`, `lng_step = radius_km / max(20.0, 111.0 * cos(radians(lat)))`). Zone centers are rounded to 3 decimals for privacy.
- **Demand & Supply Formulas:**
  - `demand_count`: unique paid, unassigned `ready_for_pickup` orders updated within `SURGE_LOOKBACK_MINUTES` (excludes cancelled, delivered, unpaid, and assigned).
  - `available_supply_count`: distinct `ACTIVE` riders with fresh GPS (`<= 60s`) inside `SURGE_ZONE_RADIUS_KM` who are `AVAILABLE` and below `max_order_capacity`.
  - `ratio = demand_count / available_supply_count` (`None` with `zero_supply=True` when supply is `0`, never dividing by zero).
- **Classifications & Aging Score:**
  - `demand_count < SURGE_MIN_ORDERS` → `INSUFFICIENT_DATA` (`mult = 1.0`).
  - `zero_supply` or `ratio >= max(3.0, high * 1.5)` → `CRITICAL` (`mult = SURGE_MAX_PRIORITY_MULTIPLIER`).
  - `ratio >= SURGE_HIGH_THRESHOLD` → `HIGH`; `ratio >= SURGE_MEDIUM_THRESHOLD` → `MEDIUM`; else `NORMAL`.
  - `aging_boost = min(2.0, wait_seconds / SURGE_MAX_WAIT_SECONDS)`; `score = clamp(0.0, 10.0, mult + aging_boost)` so low-demand orders never starve indefinitely.
- **Redis Cache & Fallback:** Cached under `dispatch:surge:zones` with TTL `SURGE_REFRESH_INTERVAL_SECONDS`; falls back cleanly to live PostgreSQL calculation when Redis is unavailable. Zero Alembic migration required.

---

## Distributed API Rate Limiting (Part 13 — Optional Bonus)

- **Atomic Redis Lua Script (`app/services/rate_limit_service.py`):** Runs `INCR`, conditional `EXPIRE`, and `TTL` repair inside a single Redis/Memurai `EVAL`, preventing concurrent bursts across workers from exceeding configured limits.
- **Privacy-Safe Key Format:** `ratelimit:<policy>:<sha256(identity)[:24]>:<window_bucket>`. Passwords, JWTs, emails, and raw IP addresses are never stored in Redis keys.
- **Middleware Order (`app/main.py`):** `RateLimitMiddleware` sits **inside** `RequestLoggingMiddleware` so `429`/`503` responses receive `X-Request-ID` and structured access logs.
- **Identity & Proxy Security:** Valid signed JWTs use `user:<id>:<role>`; forged/expired tokens and login/registration routes use IP. `X-Forwarded-For` / `X-Real-IP` are ignored unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true` and validated with `ipaddress.ip_address`.
- **Failure Policy & Recovery:** Throttles Redis outage warnings (1 per 30s). `RATE_LIMIT_REDIS_FAIL_OPEN=true` permits traffic; `false` returns safe HTTP `503`. Recovers automatically once Redis returns. Zero database migrations required.

---

## SLA-Aware Priority Dispatch (Part 14 — Optional Bonus)

- **Deadline & Risk Classification (`app/services/sla_service.py`, zero migrations):**
  - Derives UTC-aware fallback deadline from `Order.created_at + SLA_DEFAULT_PREPARATION_MINUTES + SLA_DEFAULT_DELIVERY_MINUTES` (`None` / `UNKNOWN` if missing; `NOT_APPLICABLE` for terminal orders).
  - `remaining_seconds = deadline - now_utc`: `<= 0` → `BREACHED`, `<= critical` → `CRITICAL`, `<= high` → `HIGH`, `<= medium` → `MEDIUM`, else `NORMAL`.
- **Combined Priority Formula:**
  - `surge_component = clamp(1.0, SURGE_MAX_PRIORITY_MULTIPLIER, mult)` if `SURGE_DISPATCH_ENABLED` else `1.0`.
  - `sla_component = min(max_boost, max_boost * risk_fraction + prep_boost)` if `SLA_PRIORITY_ENABLED` else `0.0` (`BREACHED=0.90`, `CRITICAL=0.80`, `HIGH=0.55`, `MEDIUM=0.25`, `NORMAL=0.0`).
  - `aging_boost = min(2.0, wait_seconds / SURGE_MAX_WAIT_SECONDS)`.
  - `score = clamp(0.0, 25.0, surge_component + sla_component + aging_boost)` (finite, deterministic tie-break on message ID).
- **Integrations:** Runs inside `prioritize_dispatch_jobs()` outside PostgreSQL locks (preserving Part 8 lock order, Part 7 outbox/recovery/30s expiry), and rejects batches in `try_create_and_assign_batch()` when projected approximate route duration exceeds any order's SLA deadline. Supports all combinations of SLA, Surge, and Batching flags.
