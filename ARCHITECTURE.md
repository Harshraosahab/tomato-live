# Architecture Overview — Tomato Live

This document describes the runtime architecture, data model, concurrency guarantees, and key technical trade-offs of **Tomato Live**.

---

## High-Level System Architecture

```mermaid
flowchart LR
    Browser["Browser (React 19 + Vite)"]
    API["FastAPI Web API\n(uvicorn app.main:app)"]
    MW["CORS + RequestLogging +\nRateLimitMiddleware"]
    Sweeper["Rider Presence Sweeper\n(lifespan background loop)"]
    Worker["Standalone Dispatch Worker\n(app.workers.dispatch_worker)"]
    PG[("PostgreSQL 15+\n(Authoritative State + Outbox)")]
    Redis[("Redis / Memurai\n(GEO, Streams, Pub/Sub, Cache, Lua)")]
    LLM["Optional OpenAI-Compatible\nLLM Endpoint"]

    Browser -->|"HTTP JSON + JWT"| MW
    Browser -->|"fetch SSE (Authorization: Bearer)"| API
    MW --> API
    API --> PG
    API --> Redis
    API -.->|"optional httpx tool calls"| LLM
    Sweeper --> PG
    Sweeper --> Redis
    Worker --> PG
    Worker --> Redis
```

---

## Frontend Architecture

- **Framework:** React 19 bundled with Vite 6 using plain JavaScript/JSX (no TypeScript or Tailwind).
- **Styling:** Global design tokens (`src/styles/variables.css`, `src/styles/global.css`) and scoped CSS Modules (`*.module.css`).
- **Routing (`src/routes/AppRoutes.jsx`):** React Router DOM 7 separates public routes (`PublicLayout`) from role-protected workspaces (`ProtectedRoute` enforcing `customer`, `restaurant`, `rider`, and `admin`).
- **State Contexts (`src/context/`):**
  - `AuthContext.jsx` manages login, registration, logout, profile hydration via `/api/auth/me`, and automatic logout on `401`/`403`.
  - `CartContext.jsx` manages the customer cart with a single-restaurant guard.
  - `BackendStatusContext.jsx` polls `/api/v1/health` and `/api/v1/health/ready`, reporting `checking`, `connected`, `degraded`, or `offline`.
- **Service Layer (`src/services/`):**
  - `apiClient.js` wraps Axios with `X-Request-ID` correlation headers, Bearer JWT injection, standardized `ApiError` normalization, and `429` handling honoring `Retry-After` without auto-retrying rate-limited calls.
  - `trackingService.js` implements an authenticated `fetch()` + `ReadableStream` SSE client supporting `Last-Event-ID` reconnects and automatic abort/cleanup on unmount or logout.
  - Leaflet (`OrderTrackingView.jsx`) renders real restaurant, rider, and delivery coordinates using `L.divIcon` markers over OpenStreetMap tiles.

---

## Backend Architecture

Organized into single-responsibility packages under `backend/app/`:

- **`config/`:** Pydantic v2 `BaseSettings` (`settings.py`) and secret-safe production config checker (`production_check.py`).
- **`core/`:** Application constants, Argon2id hashing and HS256 JWT utilities (`security.py`), structured JSON logging (`logging.py`), and exception hierarchy/handlers returning `{ "success": false, "error": { "code", "message", "details" } }` (`exceptions.py`).
- **`middleware/`:** `RequestLoggingMiddleware` assigns/propagates `X-Request-ID` and emits duration logs. `RateLimitMiddleware` sits inside `RequestLoggingMiddleware` so `429`/`503` responses carry correlation IDs and access logs.
- **`database/`:**
  - `base.py`: SQLAlchemy 2.0 `DeclarativeBase` with deterministic constraint naming conventions.
  - `session.py`: Pooled engine (`pool_pre_ping`, `pool_size`, `max_overflow`, `pool_recycle`, `connect_timeout`), session factory, `get_db()`, and `check_database_health()`.
  - `redis.py`: Lifespan-managed Redis client singleton, `get_redis()`, and `check_redis_health()`.
  - `tx.py`: `run_with_tx_retry()` retries pure database transactions on PostgreSQL SQLSTATE `40P01` (`deadlock_detected`) and `40001` (`serialization_failure`).
- **`models/` & `schemas/`:** 17 SQLAlchemy 2.0 ORM models and Pydantic v2 request/response contracts.
- **`services/`:** All business logic isolated from HTTP routers (auth, restaurants, orders, state machine, payments, rider locations, dispatch, outbox, queue, tracking, ETA, support tools, delay classification, AI provider, batching, surge, SLA, rate limiting).
- **`websocket/`:** Authenticated SSE streaming endpoint handler (`sse.py`).
- **`workers/`:** Standalone dispatch worker (`dispatch_worker.py`) and lifespan-managed rider presence sweeper (`rider_presence_sweeper.py`).
- **`api/`:** Routers for all endpoints plus dependency aliases and role checks (`auth_dependencies.py`).

### Application Lifespan

1. **Startup:** Configures JSON logging, initializes lazy SQLAlchemy engine (`init_db`), initializes Redis client (`init_redis`), and starts the periodic rider presence sweeper (`RIDER_PRESENCE_SWEEPER_ENABLED=true`, skipped in `ENVIRONMENT=test`).
2. **Shutdown:** Stops the rider presence sweeper cleanly before closing Redis (`close_redis`) and disposing the SQLAlchemy connection pool (`dispose_db`).

---

## Authentication and Authorization

- Passwords hashed with Argon2id via `pwdlib`.
- Stateless HS256 JWT access tokens containing user ID (`sub`), `role`, and expiration (`ACCESS_TOKEN_EXPIRE_MINUTES`).
- Public registration strictly disallows `admin`.
- Every request verifies the authenticated user's current `account_status == active` in PostgreSQL.
- Role-scoped access matrix:
  - `customer`: own orders, payments, tracking, and support conversations only (inaccessible orders return `404` to avoid ID enumeration).
  - `restaurant`: own restaurant's orders, status transitions, and tracking.
  - `rider`: own profile, location updates, offers, batches, assigned-order fulfillment, and assigned-order tracking.
  - `admin`: overview, surge/SLA monitoring, and administrative read access.

**Trade-off:** JWTs are stored in browser `localStorage` for SPA simplicity without CSRF cookie handling. Server-side token revocation/blocklisting is not currently implemented.

---

## PostgreSQL Data Layer

All 17 tables are managed via Alembic (`backend/alembic/versions/`):

1. `0001_initial_schema` — Core 13 domain tables, enums, checks, and indexes.
2. `0002_dispatch_outbox_events` — Transactional outbox table and `outbox_event_status_enum`.
3. `0003_part8_concurrency_indexes` — Partial unique indexes preventing duplicate active/accepted offers per order.
4. `0004_support_messages` — Multi-turn support message history linked to `support_conversations`.
5. `0005_dispatch_batches` — `dispatch_batches` and `dispatch_batch_orders` tables with stop-order constraints.

```mermaid
erDiagram
    users ||--o{ restaurants : owns
    users ||--o| rider_profiles : has
    users ||--o{ orders : places
    users ||--o{ order_status_history : changes
    users ||--o{ idempotency_records : scopes
    users ||--o{ support_conversations : opens

    restaurants ||--o{ menu_items : offers
    restaurants ||--o{ orders : fulfills

    rider_profiles ||--o{ orders : delivers
    rider_profiles ||--o{ rider_locations : reports
    rider_profiles ||--o{ dispatch_offers : receives
    rider_profiles ||--o{ dispatch_batches : carries

    orders ||--o{ order_items : contains
    menu_items ||--o{ order_items : referenced_by
    orders ||--o{ payments : paid_via
    orders ||--o{ order_status_history : tracks
    orders ||--o{ dispatch_offers : dispatched_via
    orders ||--o{ dispatch_batch_orders : batched_in
    dispatch_batches ||--o{ dispatch_batch_orders : includes
    orders ||--o{ support_conversations : linked_to
    support_conversations ||--o{ support_messages : contains
```

Standalone operational tables: `webhook_events` (unique `provider_event_id`) and `dispatch_outbox_events` (unique `event_id`).

### Key Integrity Constraints

- Unique constraints on `users.email`, `rider_profiles.user_id`, `payments.provider_transaction_id` (nullable), `webhook_events.provider_event_id`, `dispatch_outbox_events.event_id`, `(orders.customer_user_id, orders.idempotency_key)`, `(idempotency_records.user_id, idempotency_records.idempotency_key)`.
- Partial unique indexes:
  - `uq_dispatch_offers_one_pending_per_order` (`WHERE offer_status = 'pending'`)
  - `uq_dispatch_offers_one_accepted_per_order` (`WHERE offer_status = 'accepted'`)
  - `uq_dispatch_batch_orders_one_active_per_order` (`WHERE is_active = true`)
- Check constraints enforcing positive prices/amounts/quantities, `total = subtotal + delivery_fee`, `item_subtotal = unit_price * quantity`, `0 <= current_active_order_count <= max_order_capacity`, valid latitude/longitude bounds, and batch `delivery_sequence > pickup_sequence`.

---

## Order Lifecycle and Idempotency

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> confirmed: Restaurant / Admin (paid only)
    pending --> cancelled: Restaurant / Admin
    confirmed --> preparing: Restaurant / Admin
    confirmed --> cancelled: Restaurant / Admin
    preparing --> ready_for_pickup: Restaurant / Admin (writes outbox)
    preparing --> cancelled: Restaurant / Admin
    ready_for_pickup --> assigned: Rider accepts offer / Batch assignment
    assigned --> picked_up: Assigned rider
    picked_up --> in_transit: Assigned rider
    picked_up --> delivered: Assigned rider
    in_transit --> delivered: Assigned rider
    delivered --> [*]
    cancelled --> [*]
```

- **External Status Contract (`order_state_machine.py`):** Maps internal enums to `PLACED`, `ACCEPTED`, `READY`, `PICKED_UP`, `DELIVERED`, and `CANCELLED` without renaming database enum values.
- **Order Idempotency (`POST /api/orders`):** Computes a deterministic SHA-256 `request_fingerprint` scoped to `(customer_user_id, Idempotency-Key)`. Matching retries replay the stored response (`HTTP 200`, `X-Idempotent-Replay: true`); mismatched payloads return `HTTP 409`. PostgreSQL unique constraints serialize simultaneous duplicate submissions.

---

## Payment Webhook Processing

- **Signature Verification (`POST /api/payments/webhook`):** Parses `X-Signature: t=<unix>,v1=<hex>`, computes `HMAC-SHA256(PAYMENT_WEBHOOK_SECRET, "<t>.<raw_body_bytes>")`, checks equality using `hmac.compare_digest`, and enforces `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (default `300` s).
- **Idempotency & Locking:** Claims `provider_event_id` in `webhook_events` via PostgreSQL unique constraint (returning `200` with `X-Webhook-Duplicate: true` on duplicates), locks `Order` and `Payment` rows with `SELECT ... FOR UPDATE`, validates exact `Decimal` amount against `Order.total`, and ignores late failures or repeated successes on already-paid orders.
- **Payment Gate:** `transition_order_status()` blocks `pending -> confirmed` with `HTTP 409` unless a `successful` payment exists.
- **Local Sandbox Helper:** `POST /api/payments/{payment_id}/sandbox-simulate` (disabled in `production`) signs a webhook server-side and executes the identical verifier and transaction flow.

---

## Redis/Memurai Integration

| Key Pattern | Type | Purpose |
| --- | --- | --- |
| `riders:geo` | Sorted Set (GEO) | Latest `(lng, lat)` indexed by `rider_profile.id` |
| `riders:last_seen` | Hash | `rider_profile.id` to UTC Unix timestamp of last valid GPS ping |
| `rider:location:<rider_id>` | Hash (TTL 3600s) | Latest GPS telemetry (`lat`, `lng`, `accuracy`, `heading`, `speed`, `recorded_at`) |
| `dispatch:jobs` | Stream | Durable dispatch job queue consumed by `dispatch_workers` group |
| `dispatch:jobs:dlq` | Stream | Dead-letter stream for jobs exceeding `DISPATCH_JOB_MAX_RETRIES` |
| `dispatch:processed_events:<event_id>` | String (TTL 86400s) | Consumer idempotency marker |
| `order:tracking:stream:<order_id>` | Stream (`MAXLEN ~`) | Bounded replay history for SSE `Last-Event-ID` |
| `order:tracking:channel:<order_id>` | Pub/Sub | Low-latency push fan-out to connected SSE streams |
| `order:tracking:pub_dedup:<event_id>` | String (TTL 300s) | Deduplicates outbox retries and immediate post-commit publishes |
| `order:tracking:last_loc:<rider_id>` | String | Suppresses redundant location broadcasts rounded to 5 decimals |
| `dispatch:surge:zones` | String (TTL 30s) | Cached surge zone calculations |
| `ratelimit:<policy>:<sha256>:<window>` | String (TTL) | Atomic Lua fixed-window counters |

---

## Rider Location Management & Presence Sweeper

- **Presence vs. Availability Separation:**
  - `presence_status` (`online`/`offline`) is derived strictly from GPS last-seen freshness (`<= RIDER_STALE_AFTER_SECONDS`, default `60` s).
  - `availability_status` (`available`/`busy`/`offline`) is managed separately so a GPS ping never flips an explicitly `offline` or `busy` rider back to `available`.
- **Failure Handling & Compensation:** `POST /api/riders/{rider_id}/location` snapshots prior Redis state (including metadata TTL), writes Redis first, then inserts into PostgreSQL. If Redis fails, the API returns `503` without writing PostgreSQL. If PostgreSQL fails after Redis succeeds, the DB rolls back and Redis is restored optimistically only if no newer ping superseded it.
- **Cross-System Trade-off:** Without distributed 2PC across Redis and PostgreSQL, a narrow race exists between the timestamp check and Redis rollback during simultaneous failure and concurrent GPS pings. Failures are logged explicitly with compensation status.
- **Periodic Sweeper (`app/workers/rider_presence_sweeper.py`):** Invokes `detect_and_mark_stale_riders()` every `RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS` (default `15` s) via `asyncio.to_thread`, removing stale/orphan `riders:geo` members and marking `AVAILABLE` riders with `current_active_order_count == 0` as `OFFLINE` (never downgrading active/busy riders).

---

## Dispatch Queue, Transactional Outbox & Worker

```mermaid
sequenceDiagram
    participant R as Restaurant API
    participant PG as PostgreSQL
    participant W as Dispatch Worker
    participant RS as Redis Streams
    participant GEO as Redis GEO
    participant D as Rider App

    R->>PG: UPDATE order=ready_for_pickup + INSERT outbox(order_ready)
    PG-->>R: COMMIT (no Redis I/O inside HTTP request)
    loop Worker Cycle
        W->>PG: Expire overdue 30s offers + INSERT outbox(offer_expired)
        W->>PG: Claim pending outbox (FOR UPDATE SKIP LOCKED)
        W->>RS: XADD dispatch:jobs (stable event_id)
        W->>PG: Mark outbox event published
        W->>RS: XAUTOCLAIM pending + XREADGROUP new
        W->>GEO: GEOSEARCH nearest fresh riders (no DB locks)
        W->>PG: Lock Order -> Offer -> RiderProfile, INSERT DispatchOffer (30s)
    end
    D->>PG: POST accept/reject (row-locked transaction)
```

- **At-Least-Once Outbox (`dispatch_outbox_events`):** Used for both dispatch triggers (`aggregate_type="order"`) and critical tracking lifecycle events (`aggregate_type="order_tracking"`). Outbox inserts commit or roll back atomically with the domain state change. Transient Redis failures keep rows `pending` with bounded exponential backoff.
- **Idempotent Consumer:** `process_dispatch_job()` checks `dispatch:processed_events:<event_id>` and verifies PostgreSQL state (order still `ready_for_pickup`, unassigned, no pending offer) so duplicate deliveries never create duplicate offers.
- **Retries & DLQ:** Transient job errors retry up to `DISPATCH_JOB_MAX_RETRIES`, then move to `dispatch:jobs:dlq` and `XACK` cleanly.
- **Worker Shutdown:** Handles `SIGINT`/`SIGTERM`, finishes the current cycle, closes Redis, and disposes the SQLAlchemy pool.

---

## Concurrency Control

Every critical state-mutating transaction acquires PostgreSQL `SELECT ... FOR UPDATE` locks (with `populate_existing=True`) in a strict canonical total order to prevent deadlocks:

1. `Order`
2. `DispatchOffer` (ordered by `id ASC` when locking multiple)
3. `RiderProfile`

| Operation | Locking Strategy |
| --- | --- |
| `process_dispatch_job()` | Phase 1: `Order -> DispatchOffer`; Phase 2: unlocked Redis GEO lookup; Phase 3: `Order -> DispatchOffer -> RiderProfile` |
| `accept_rider_offer()` | `Order -> DispatchOffer -> RiderProfile`, plus conditional `UPDATE`s verifying status, expiry, account active, availability, and capacity |
| `reject_rider_offer()` | `Order -> DispatchOffer`; inserts `offer_rejected` outbox row atomically |
| `expire_overdue_offers()` | `Order -> DispatchOffer` sorted by `(order_id, id)`; cannot overwrite an accepted offer |
| `transition_order_status()` | `Order -> DispatchOffer` (on cancel) / `Order -> RiderProfile` (on deliver); synchronizes active batches and tracking outbox |
| `try_create_and_assign_batch()` | Phase 1: unlocked candidate + GEO lookup; Phase 2: `Order (sorted) -> DispatchOffer (sorted) -> RiderProfile` |

Zero Redis or external network calls execute while holding PostgreSQL row locks. Deadlocks (`40P01`) and serialization failures (`40001`) are retried safely by `run_with_tx_retry()`.

---

## Real-Time Tracking (SSE) & Approximate ETA

```mermaid
flowchart LR
    Commit["PostgreSQL Commit\n(Outbox Row Committed)"] --> Pub["publish_committed_tracking_event()"]
    Pub --> Dedup["Redis SET NX EX 300\n(pub_dedup)"]
    Pub --> Stream["Redis Stream XADD\n(replay history)"]
    Pub --> PubSub["Redis Pub/Sub PUBLISH\n(live push)"]
    Stream -->|"Last-Event-ID XRANGE"| SSE["GET /api/orders/{order_id}/track"]
    PubSub -->|"live events"| SSE
    SSE -->|"fetch ReadableStream"| UI["OrderTrackingView.jsx\n(Leaflet + OpenStreetMap)"]
```

- **Durability Split:** Critical lifecycle events (`order_status_updated`, `order_delivered`, `order_cancelled`) use the PostgreSQL transactional outbox (`aggregate_type="order_tracking"`) so process crashes after commit cannot lose them. High-frequency GPS and derived ETA events remain best-effort because the latest location is persisted in `rider_locations` and Redis GEO.
- **Connection Discipline:** The PostgreSQL session is closed **before** returning `StreamingResponse`.
- **Subscribe-Before-Replay:** The handler subscribes to Redis Pub/Sub before reading replay history or emitting `tracking_snapshot`, preventing events arriving during connection setup from being missed. An in-memory FIFO `OrderedDict` (max 500 IDs) deduplicates overlap by stable `event_id`.
- **Mid-Stream Recovery:** If Pub/Sub drops, the stream emits `retry: 3000`, re-subscribes, and replays missed events from `last_stream_id`. Pub/Sub resources are always closed in `finally:`.
- **ETA Calculation (`eta_service.py`):** Great-circle Haversine distance divided by `ETA_AVERAGE_SPEED_KMH` (default `25.0` km/h), rounded up (`max(1, ceil(minutes))`). Returns `null` when coordinates are missing or stale. Marked `is_approximate: true`, `method: "haversine_straight_line_estimate"` (does not claim road routing or traffic data).

---

## AI Customer Support Architecture

```mermaid
flowchart LR
    UI["SupportChat.jsx"] -->|"POST /api/support/ask\n(JWT Bearer)"| API["support.py"]
    API --> Svc["support_service.py\n(Order Resolution + History)"]
    Svc --> DB[("PostgreSQL\nsupport_conversations\nsupport_messages")]
    Svc --> Tools["support_tool_service.py\n(5-Tool Allowlist + Auth)"]
    Tools --> Track["tracking_event_service\n& eta_service"]
    Tools --> Delay["delay_classification_service.py"]
    Svc --> AI["ai_provider_service.py\n(OpenAI-compat httpx / Fallback)"]
```

- **Allowlisted Tools:** `get_order_status`, `get_order_tracking`, `get_payment_status`, `get_dispatch_status`, and `classify_delivery_delay`. Extra arguments are rejected (`extra="forbid"`), and `authorize_order_tracking()` runs inside every tool execution.
- **Delay Classification:** Uses verifiable timestamps and state to classify `PAYMENT_PENDING`, `RESTAURANT_ACCEPTANCE_DELAY`, `PREPARATION_DELAY`, `WAITING_FOR_RIDER`, `RIDER_ASSIGNMENT_DELAY`, `RIDER_PICKUP_DELAY`, `IN_TRANSIT_DELAY`, `LOCATION_UNAVAILABLE`, `NO_DELAY_DETECTED`, or `UNKNOWN`, returning evidence, confidence score, and `is_approximate=True`.
- **Provider & Fallback:** Uses an OpenAI-compatible `{AI_BASE_URL}/chat/completions` endpoint with bounded tool-call rounds (max 3) when `AI_API_KEY` is configured. On missing key, timeout, HTTP error, or malformed response, falls back cleanly to a deterministic database-grounded engine and reports `provider="deterministic_fallback"`.
- **Clarification Handling:** When `order_id` is omitted and multiple active orders exist, returns a clarification question with `candidate_order_ids` instead of guessing.

---

## Rate Limiting

- Implemented via an atomic Redis Lua script (`rate_limit_service.py`) executing `INCR`, conditional `EXPIRE`, and `TTL` repair inside a single `EVAL`.
- Privacy-safe key format: `ratelimit:<policy>:<sha256(identity)[:24]>:<window_bucket>`.
- Authenticated requests key by `user:<id>:<role>`; login, registration, and anonymous traffic key by client IP. `X-Forwarded-For` / `X-Real-IP` are ignored unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true` and validated with `ipaddress.ip_address`.
- Redis outage handling is configurable via `RATE_LIMIT_REDIS_FAIL_OPEN` (`true` allows traffic with throttled warnings; `false` returns HTTP `503`). Automatically recovers when Redis returns.

---

## Optional Dispatch Optimizations

All three optimization engines default to `false`, preserve existing dispatch behavior when disabled, and never modify customer pricing or payment amounts.

### Smart Order Batching (`BATCHING_ENABLED`)
- Pairs compatible paid, unassigned `ready_for_pickup` orders using Haversine pickup and delivery distance bounds (`BATCH_MAX_PICKUP_DISTANCE_KM`, `BATCH_MAX_DELIVERY_DISTANCE_KM`).
- Uses a bounded greedy nearest-feasible-stop heuristic ensuring every pickup precedes its delivery and total route distance stays within `BATCH_MAX_ROUTE_DISTANCE_KM`.
- Rejects batches whose projected route duration would breach an order's SLA deadline when SLA priority is active.
- Preserves privacy across batched orders: `tracking_snapshot.batch_info` never reveals another customer's PII or order ID.

### Surge-Aware Dispatch (`SURGE_DISPATCH_ENABLED`)
- Groups eligible order pickups into dynamic grid cells scaled by `SURGE_ZONE_RADIUS_KM`.
- Compares unique ready/unassigned demand against distinct active fresh riders with remaining capacity. Handles zero supply safely without dividing by zero.
- Classifies zones as `INSUFFICIENT_DATA`, `NORMAL`, `MEDIUM`, `HIGH`, or `CRITICAL` and caches results in `dispatch:surge:zones` with PostgreSQL fallback.
- Adds waiting-time aging (`min(2.0, wait_seconds / SURGE_MAX_WAIT_SECONDS)`) so low-demand orders do not starve indefinitely.

### SLA-Aware Priority Dispatch (`SLA_PRIORITY_ENABLED`)
- Computes UTC deadline fallback: `Order.created_at + SLA_DEFAULT_PREPARATION_MINUTES + SLA_DEFAULT_DELIVERY_MINUTES` (`UNKNOWN` if missing; `NOT_APPLICABLE` for terminal orders).
- Classifies remaining time into `BREACHED`, `CRITICAL`, `HIGH`, `MEDIUM`, or `NORMAL`.
- Combines Surge multiplier, SLA urgency boost, and waiting-time aging into a finite bounded score clamped to `[0.0, 25.0]`:
  - `surge_component = clamp(1.0, SURGE_MAX_PRIORITY_MULTIPLIER, mult)` if surge enabled else `1.0`
  - `sla_component = min(max_boost, max_boost * risk_fraction + prep_boost)` if SLA enabled else `0.0`
  - `aging_boost = min(2.0, wait_seconds / SURGE_MAX_WAIT_SECONDS)`
  - `score = clamp(0.0, 25.0, surge_component + sla_component + aging_boost)`
- Executes outside PostgreSQL locks inside `prioritize_dispatch_jobs()`.
