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

`backend/alembic/env.py` reads `DATABASE_URL` directly from `app.config.settings.get_settings()` (escaping `%` for `ConfigParser` safety) and binds `target_metadata = Base.metadata` from `app.models`. Future parts only need to define ORM models under `app/models/` and import them in `app/models/__init__.py` before running `alembic revision --autogenerate`.
