# AI Usage Disclosure — Tomato Live

This file documents how AI assistance was used during **Part 1 (Full-Stack Project Initialization and Architecture)** of Tomato Live.

## Tooling Used
- **Assistant:** Antigravity (AI coding agent)

## Scope of AI Assistance in Part 1
1. **Workspace Inspection:** Checked existing workspace directory, installed runtimes (Python, Node.js, npm), and availability of local PostgreSQL and Redis binaries.
2. **Project Scaffolding:** Generated the modular `frontend/` and `backend/` directory layout, `.gitignore`, `.env.example` templates, and PowerShell helper scripts.
3. **Backend Implementation:** Authored the FastAPI application factory, Pydantic v2 settings, structured JSON logging, centralized error envelope handlers, SQLAlchemy 2.0 engine/session management, Alembic configuration, Redis connection lifecycle, `/`, `/health`, `/health/ready`, `/api/v1/*` endpoints, and Pytest tests.
4. **Frontend Implementation:** Built the React 19 + Vite application with CSS Modules, landing page, login/registration form UIs with client-side validation, four responsive dashboard shells with honest empty states, Axios client, and real backend health status polling.
5. **Documentation:** Drafted `README.md`, `ARCHITECTURE.md`, `docs/WINDOWS_SERVICES.md`, and this `AI_USAGE.md`.
6. **Verification:** Executed backend Pytest suite, frontend Vite production build, and live endpoint probes against the running FastAPI server, reporting mocked vs. real infrastructure results honestly.
7. **Parts 2–10 Extensions:** Added SQLAlchemy 2.0 domain models and Alembic migration `0001_initial_schema` (Part 2), Argon2id/JWT auth and RBAC across backend and frontend (Part 3), order management/state machine/idempotency (Part 4), payment initiation, HMAC-SHA256 webhook verification, PostgreSQL concurrency test, and sandbox UI integration (Part 5), Redis GEO rider location management, stale-rider detection, live Memurai GEO tests, and browser Geolocation UI (Part 6), Redis Streams background dispatch queue, PostgreSQL transactional outbox (`0002_dispatch_outbox_events`), external challenge status mapping (`PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED`) with assigned-rider pickup/delivery endpoints, standalone dispatch worker with pending recovery, `event_id` deduplication, 30s offer expiry, offer APIs, live PostgreSQL + Memurai E2E tests (Scenarios A–F), and rider offers UI (Part 7), PostgreSQL row-level locking (`Order -> DispatchOffer -> RiderProfile`), partial unique indexes (`0003_part8_concurrency_indexes`), deadlock/serialization retries, capacity=2 support, cancellation/fulfillment locking, and real PostgreSQL multi-session concurrency integration tests (Scenarios A–J) (Part 8), real-time order tracking via authenticated SSE (`GET /api/orders/{order_id}/track`), JSON snapshot (`GET /api/orders/{order_id}/tracking`), Redis Pub/Sub + Stream `Last-Event-ID` replay, atomic `order_tracking` transactional outbox durability, approximate Haversine ETA service, `fetch` + `ReadableStream` SSE client, Leaflet/OpenStreetMap `OrderTrackingView.jsx`, and live PostgreSQL + Memurai tracking integration tests (Part 9), and AI-powered order support (`POST /api/support/ask`, conversation endpoints, `support_messages` migration `0004_support_messages`, allowlisted authorized tool-calling layer, evidence-based delay classification, provider-independent OpenAI-compatible LLM client with deterministic grounded fallback, React chat UI, and Part 10 unit + live PostgreSQL tests) (Part 10).

## Manual Review & Ownership
- Git repository management, commits, pushes, and deployments are performed strictly manually by the developer.
- No secrets, real credentials, or fake production data were inserted into the codebase.
