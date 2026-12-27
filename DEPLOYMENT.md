# Deployment Guide — Tomato Live

> **Deployment Status:** Prepared for manual deployment. No live cloud deployment has been executed.

Tomato Live runs without Docker as **two independent Python processes** plus a **static React single-page application**, backed by managed **PostgreSQL 15+** and managed **Redis 6+/7+**.

---

## 1. Production Components

| Component | Runtime Type | Build / Start Command |
| --- | --- | --- |
| **Web API** | Python 3.12+ web service | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 2` |
| **Dispatch Worker** | Independent background worker process | `python -m app.workers.dispatch_worker` |
| **Frontend** | Static host / CDN | `npm run build` (serve `frontend/dist` with SPA fallback to `index.html`) |
| **Database** | Managed PostgreSQL 15+ (TLS recommended) | Run Alembic once per release (not inside worker startup) |
| **Redis** | Managed Redis 6+/7+ (TLS `rediss://` recommended) | Shared by Web API and Dispatch Worker |

---

## 2. Production Prerequisites

- Managed PostgreSQL 15+ database with automated daily snapshots enabled.
- Managed Redis 6+/7+ instance supporting Streams, consumer groups, GEO, Pub/Sub, and Lua `EVAL`.
- TLS termination at the hosting platform or reverse proxy.
- Secret manager or platform environment variables configured separately for API, worker, and frontend builds.

---

## 3. Environment Configuration & Secret Management

### Backend Environment Variables

Configure via your platform's secret manager (never commit `.env` files):

- **Core:** `APP_NAME`, `APP_VERSION`, `ENVIRONMENT=production`, `DEBUG=false`
- **Database:** `DATABASE_URL` (`postgresql+psycopg://...`), `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE`, `DB_CONNECT_TIMEOUT`
- **Redis:** `REDIS_URL`, `REDIS_SOCKET_TIMEOUT`
- **Auth:** `JWT_SECRET_KEY` (generate a random secret of at least 32 characters), `JWT_ALGORITHM=HS256`, `ACCESS_TOKEN_EXPIRE_MINUTES=30`
- **CORS:** `CORS_ORIGINS` (comma-separated explicit origins without trailing slashes; never use `*` with `allow_credentials=True`). For Render production with Vercel: `CORS_ORIGINS=https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app` (or `http://localhost:5173,https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app` when also allowing local frontend development against the API). Allowed methods are restricted to `GET`, `POST`, `PATCH`, `OPTIONS`; allowed headers are `Authorization`, `Content-Type`, `Accept`, `X-Request-ID`, `Idempotency-Key`, `Last-Event-ID`.
- **Payments:** `PAYMENT_WEBHOOK_SECRET`, `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS=300`
- **Rider Presence:** `RIDER_STALE_AFTER_SECONDS=60`, `RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS=15`, `RIDER_PRESENCE_SWEEPER_ENABLED=true`
- **Dispatch Worker & Outbox:** `DISPATCH_STREAM_KEY`, `DISPATCH_CONSUMER_GROUP`, `DISPATCH_CONSUMER_NAME`, `DISPATCH_SEARCH_RADIUS_KM`, `DISPATCH_MAX_CANDIDATES`, `DISPATCH_OFFER_EXPIRY_SECONDS=30`, `DISPATCH_JOB_MAX_RETRIES=3`, `DISPATCH_PENDING_IDLE_MS=5000`, `DISPATCH_WORKER_BLOCK_MS=1000`, `DISPATCH_WORKER_POLL_INTERVAL_SECONDS=1.0`, `DISPATCH_OUTBOX_BATCH_SIZE=20`, `DISPATCH_OUTBOX_BASE_BACKOFF_SECONDS=2.0`, `DISPATCH_OUTBOX_MAX_BACKOFF_SECONDS=60.0`, `DISPATCH_EVENT_DEDUP_TTL_SECONDS=86400`
- **Tracking & ETA:** `ETA_AVERAGE_SPEED_KMH=25.0`, `TRACKING_SSE_HEARTBEAT_SECONDS=15.0`, `TRACKING_EVENT_HISTORY_MAXLEN=200`, `TRACKING_EVENT_HISTORY_TTL_SECONDS=86400`, `TRACKING_CHANNEL_PREFIX=order:tracking:`
- **AI Support (optional):** `AI_API_KEY` (leave empty to use deterministic fallback), `AI_PROVIDER=auto`, `AI_MODEL=gpt-4o-mini`, `AI_BASE_URL=https://api.openai.com/v1`, `AI_TIMEOUT_SECONDS=10.0`, `SUPPORT_MAX_QUESTION_LENGTH=1000`, `SUPPORT_MAX_HISTORY_MESSAGES=20`, `DELAY_ACCEPTANCE_MINUTES=5`, `DELAY_PREPARATION_MINUTES=25`, `DELAY_RIDER_WAIT_MINUTES=5`, `DELAY_RIDER_PICKUP_MINUTES=15`, `DELAY_IN_TRANSIT_MINUTES=30`
- **Smart Batching (optional):** `BATCHING_ENABLED=false`, `BATCH_MAX_ORDERS=2`, `BATCH_MAX_PICKUP_DISTANCE_KM=2.0`, `BATCH_MAX_DELIVERY_DISTANCE_KM=3.0`, `BATCH_MAX_ROUTE_DISTANCE_KM=12.0`, `BATCH_MAX_WAIT_SECONDS=120`
- **Surge Dispatch (optional):** `SURGE_DISPATCH_ENABLED=false`, `SURGE_ZONE_RADIUS_KM=3.0`, `SURGE_LOOKBACK_MINUTES=15`, `SURGE_MIN_ORDERS=3`, `SURGE_HIGH_THRESHOLD=2.0`, `SURGE_MEDIUM_THRESHOLD=1.3`, `SURGE_MAX_PRIORITY_MULTIPLIER=2.0`, `SURGE_REFRESH_INTERVAL_SECONDS=30`, `SURGE_MAX_WAIT_SECONDS=180`
- **Rate Limiting:** `RATE_LIMIT_ENABLED=true`, `RATE_LIMIT_REDIS_FAIL_OPEN=true`, `RATE_LIMIT_TRUST_PROXY_HEADERS=false` (set `true` only behind a reverse proxy that overwrites forwarding headers), `RATE_LIMIT_LOGIN_PER_MIN`, `RATE_LIMIT_REGISTER_PER_HOUR`, `RATE_LIMIT_PAYMENT_INIT_PER_MIN`, `RATE_LIMIT_PAYMENT_WEBHOOK_PER_MIN`, `RATE_LIMIT_SUPPORT_PER_MIN`, `RATE_LIMIT_ORDER_CREATE_PER_MIN`, `RATE_LIMIT_RIDER_LOCATION_PER_MIN`, `RATE_LIMIT_GENERAL_AUTH_PER_MIN`, `RATE_LIMIT_GENERAL_ANON_PER_MIN`
- **SLA Priority (optional):** `SLA_PRIORITY_ENABLED=false`, `SLA_DEFAULT_PREPARATION_MINUTES=20`, `SLA_DEFAULT_DELIVERY_MINUTES=30`, `SLA_CRITICAL_THRESHOLD_MINUTES=5`, `SLA_HIGH_THRESHOLD_MINUTES=10`, `SLA_MEDIUM_THRESHOLD_MINUTES=20`, `SLA_MAX_PRIORITY_BOOST=5.0`, `SLA_PRIORITY_REFRESH_SECONDS=30`
- **Evaluation Hook:** `EVAL_ACTORS_ENABLED=false` (enable only during controlled automated evaluation; leave `false` in production)

### Frontend Build Variable

- `VITE_API_BASE_URL=https://<your-api-domain>/api/v1`

---

## 4. Production Pre-Flight Validation

Run the secret-safe configuration checker before starting production services:

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\python.exe -m app.config.production_check
```

This checks (without printing secret values):
- `JWT_SECRET_KEY` is not a placeholder and is at least 32 characters long.
- `DEBUG=false` when `ENVIRONMENT=production`.
- `CORS_ORIGINS` does not contain wildcard `*`.
- `PAYMENT_WEBHOOK_SECRET` is configured.
- `DATABASE_URL` uses PostgreSQL rather than SQLite.
- `EVAL_ACTORS_ENABLED` is `false` in production.

*Last local verification (2026-12-26):* Against the untouched local `ENVIRONMENT=development` config, `production_check` exited `1` with 1 expected local warning (`JWT_SECRET_KEY` placeholder length/value). Production secrets must be generated and set in the target environment.

---

## 5. Database Migrations

Execute once per release before starting new API or worker instances:

```powershell
cd D:\downloads\tomato\backend
.\venv\Scripts\alembic.exe upgrade head
.\venv\Scripts\alembic.exe current
```

Confirm output reports: `0005_dispatch_batches (head)`.

---

## 6. Frontend Build and Hosting

```powershell
cd D:\downloads\tomato\frontend
npm ci
npm run build
```

Deploy the generated `frontend/dist` directory to any static host configured to rewrite unknown SPA routes (such as `/dashboard/customer/orders/...`) to `index.html`.

---

## 7. Health Checks, Shutdown & Monitoring

- **Liveness:** `GET /health` returns `200 OK` while the FastAPI process is alive.
- **Readiness:** `GET /health/ready` returns `200 OK` only when both PostgreSQL (`SELECT 1`) and Redis (`PING`) succeed, and `503 Service Unavailable` otherwise.
- **Worker Shutdown:** Send `SIGTERM` (Linux) or `Ctrl+C` / `SIGBREAK` (Windows). The worker finishes its current cycle, closes Redis, and disposes its SQLAlchemy connection pool.
- **Logging:** Structured JSON logs write to `stdout` with `X-Request-ID` correlation headers. Passwords, JWTs, webhook secrets, and API keys are never logged.
- **Backups:** PostgreSQL holds all authoritative data and transactional outbox events; enable automated snapshots and point-in-time recovery. Redis holds ephemeral GEO state, cache entries, Pub/Sub channels, and bounded replay streams.

---

## 8. Local vs. Production Differences

| Area | Local Development | Production |
| --- | --- | --- |
| `ENVIRONMENT` / `DEBUG` | `development` / `true` | `production` / `false` |
| `CORS_ORIGINS` | `http://localhost:5173,https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app` | `https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app` (add `http://localhost:5173` only if testing local frontend against Render) |
| Sandbox payment helper | Enabled (`POST /api/payments/{id}/sandbox-simulate`) | Disabled |
| `EVAL_ACTORS_ENABLED` | `false` (enable only for local evaluation tests) | `false` |
| Redis & PostgreSQL | Local services (no Docker required) | Managed TLS instances |
| Deployment status | Verified locally | Not yet deployed |
