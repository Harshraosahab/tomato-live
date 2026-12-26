# AI Usage Disclosure — Tomato Live

This document factually discloses both how AI tooling assisted development and how the application's built-in AI customer support feature operates.

---

## AI-Assisted Development

- **Tooling:** Antigravity (AI coding assistant).
- **How AI assistance was used:**
  - Repository inspection and runtime/service verification (Python, Node.js, PostgreSQL, Memurai).
  - Scaffolding backend FastAPI layers, SQLAlchemy models, Alembic migrations, Pydantic schemas, middleware, workers, and React 19 + Vite components.
  - Drafting implementation code for order management, idempotency, HMAC-SHA256 webhooks, Redis GEO tracking, Redis Streams dispatch, PostgreSQL transactional outbox, concurrency locking, SSE streaming, optional batching/surge/SLA prioritization, Redis Lua rate limiting, AI support tools, and automated tests.
  - Writing and auditing technical documentation (`README.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, `TESTING.md`, `docs/WINDOWS_SERVICES.md`, and this file).
- **Review and verification process:**
  - All generated changes were checked against actual PostgreSQL and Memurai/Redis instances, not solely mocks.
  - Test failures, race conditions, and configuration issues found during audits (including missing evaluator endpoints, outbox recovery gaps, SSE replay races, hardcoded secret fallbacks, and outdated UI copy) were corrected and re-verified.
  - Final verification executes the full Pytest suite (`scripts/run-tests.ps1`), frontend production build (`vite build`), OpenAPI route inspection, Alembic revision check, and the live dispatch load simulator (`backend/scripts/dispatch_simulator.py`).
- **Developer ownership:**
  - Git repository operations (staging, commits, pushes), secret management (`backend/.env`), and any future cloud deployment remain strictly under manual developer control.
  - No real user data, real payment credentials, or production secrets were committed to source or documentation.

---

## In-Application AI Customer Support

Tomato Live includes a data-grounded order support assistant exposed at `POST /api/support/ask`.

- **Tool-calling design:** The support layer exposes five allowlisted backend tools (`get_order_status`, `get_order_tracking`, `get_payment_status`, `get_dispatch_status`, `classify_delivery_delay`). Every tool validates arguments strictly and enforces role-based order authorization before reading data. The model cannot run arbitrary SQL, Python, or shell commands.
- **Optional external LLM:** When `AI_API_KEY` is configured in `backend/.env` and `AI_PROVIDER != "fallback"`, the service calls the configured OpenAI-compatible chat completions endpoint with structured tool definitions (bounded to 3 tool-call rounds).
- **Deterministic fallback:** When no API key is configured, or if the external provider times out, fails, or returns malformed output, the backend switches to a deterministic, database-grounded response engine and explicitly labels responses with `provider="deterministic_fallback"`.
- **Privacy and grounding:** Responses do not invent order states or claim unverified causes of delay. Personal contact details, payment secrets, and internal queue details are excluded from tool outputs.
