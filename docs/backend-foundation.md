# Backend foundation (Phase 1)

## Current implementation

- FastAPI application with SQLAlchemy persistence for PostgreSQL and SQLite.
- Docker Compose starts PostgreSQL 16 and waits for its health check before starting the API.
- Alembic schema migrations run before the API container starts.
- Migration 0001 creates audit and jobs; migration 0002 creates the transactional outbox and scheduler leases.
- CI smoke-tests migrations on SQLite and runs PostgreSQL migration/persistence tests before API/scheduler tests.
- Server-side Kaggle CLI adapter with bounded subprocess execution, credential detection, and read-only diagnostics/kernel listing/status/logs.
- Durable job intake with idempotency keys and atomic job + outbox-event insertion.
- Outbox claim/ack/retry primitives with bounded leases and attempt tracking.
- Exclusive named scheduler leases with expiry, renewal by current holder, and owner-only release.
- Responsive dashboard showing provider diagnostics and queue state.

## Database and migrations

Set `DATABASE_URL` to a SQLAlchemy URL. Docker Compose configures PostgreSQL using `POSTGRES_*`. If omitted, local development and tests use `DATABASE_PATH` SQLite.

The job row and `job.accepted` outbox event commit in one transaction. PostgreSQL workers claim events using `FOR UPDATE SKIP LOCKED`; claims are owner-scoped and expire so abandoned events can be retried. Scheduler leases are acquired atomically using dialect-native upserts.

Alembic revisions are the authoritative deployment schema path. Do not point Alembic at an existing database with unmanaged tables without first checking its schema. No automatic SQLite-to-PostgreSQL data migration is provided.

These are coordination primitives, not an active scheduler. There is no background dispatcher or provider execution enabled yet. Exactly-once provider execution is not promised; consumers and provider adapters must be idempotent.

## Verified Kaggle interface

The integration uses the official Kaggle CLI. This milestone enables only read operations: diagnostics, own-kernel listing, status, and logs. Kernel push requires metadata-backed project validation and remains disabled. Delete is not exposed.

Quota remains unknown until a stable machine-readable account quota interface is verified. No generic interactive session start/stop control is claimed.

## Remaining production work

- Active scheduler loop, event consumer, durable execution attempts and provider idempotency.\n- Read-only fail-closed placement preview is implemented; it requires matching capacity, verified quota, finite runtime, and an explicit cost quote before a candidate can be marked eligible for review.
- Worker registration, heartbeat, fencing tokens, checkpoint/restore and graceful rotation.
- Connection-pool tuning, backup/restore, monitoring, operational migration runbooks.
- Full user authentication, tenant isolation, rate limiting, and production BFF.
- Verified Kaggle execution lifecycle and quota-aware admission control.

## Local setup

1. Copy `.env.example` to `.env`.
2. Change `POSTGRES_PASSWORD` from the development fallback.
3. Add Kaggle credentials only to the API host environment.
4. Run `docker compose up --build`; Alembic applies migrations before Uvicorn.
5. Open `http://localhost:3000`; API docs are at `http://localhost:8000/docs`.
6. Verify `GET /health` and inspect `GET /api/v1/kaggle/status`.

Never paste a token into chat or a browser form. Do not expose the current API publicly.
