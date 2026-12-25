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

## Current Implementation Status (Part 1)

Implemented:
- Complete modular frontend & backend folder structure.
- FastAPI app factory, lifespan management, structured JSON logging, correlation ID middleware, CORS, centralized error handlers, API v1 routing.
- SQLAlchemy 2.0 pooled engine, session dependency injection, `Base` metadata naming conventions, Alembic configuration.
- Redis client lifecycle and real `PING` readiness check.
- React 19 + Vite landing page, login UI, registration UI with role selector and client-side validation, 4 responsive dashboard shells with honest empty states, reusable UI kit, live backend health badge powered by Axios.
- Pytest test suite and Vite production build.

Not yet implemented (planned for future parts):
- JWT authentication, RBAC authorization, and registration backend.
- Database domain models and Alembic migrations.
- Order creation and order state machine.
- Payment processing and webhook signature verification.
- Rider location updates, Redis GEO, background dispatch queues, concurrency-safe rider assignment.
- WebSocket/SSE live tracking and ETA calculation.
- AI support assistant, smart order batching, surge-aware dispatch, rate limiting, SLA priority dispatch, and full admin analytics.
