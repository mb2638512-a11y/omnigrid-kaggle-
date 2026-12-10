# Backend foundation (Phase 1)

## Current implementation

- FastAPI application with a SQLAlchemy database layer supporting PostgreSQL and SQLite.
- Docker Compose starts PostgreSQL 16 and waits for its health check before starting the API.
- Alembic versioned schema migration is included; the API container runs `alembic upgrade head` before Uvicorn starts.
- CI smoke-tests the migration on SQLite and exercises the migration plus persistence against a PostgreSQL service.
- Server-side Kaggle CLI adapter using subprocess argument arrays (never shell interpolation).
- Credential detection for current `KAGGLE_API_TOKEN`, legacy username/key, and local CLI credential files.
- Read-only diagnostics, own-kernel listing, kernel status, kernel logs, and audit history.
- Command timeouts and bounded output capture.
- CORS allow-list configured by `CORS_ORIGINS`.

## Database and migrations

Set `DATABASE_URL` to a SQLAlchemy URL. Docker Compose configures PostgreSQL using the `POSTGRES_*` variables. The API uses the `postgresql+psycopg` driver. If `DATABASE_URL` is omitted, the API uses the SQLite `DATABASE_PATH` for local development and tests.

The initial Alembic revision creates the audit and workload tables and their indexes. Docker startup applies migrations before serving API traffic. The existing `init_db` bootstrap remains idempotent for direct local/test startup. Do not point Alembic at a database with pre-existing unmanaged tables without first checking its schema; this initial migration is intended for a new database, and no automatic SQLite-to-PostgreSQL data migration is provided.

The job intake uses a unique idempotency-key constraint and an atomic conflict-safe insert, so concurrent identical submissions converge on one stored job record. This prevents duplicate intake, not duplicate provider execution.

Still required before a multi-instance production rollout: transactional outbox, distributed scheduler leases, connection-pool tuning, backup/restore procedures, operational migration runbooks, and controlled migration of any existing SQLite records.

## Verified Kaggle interface

The integration uses the official Kaggle CLI. Current documented kernel commands include list, push/update, pull, output, status, logs, and delete. This milestone deliberately enables only read operations. Kernel push requires a metadata-backed project directory and will be implemented with validation and explicit confirmation. Delete is intentionally not exposed.

The CLI's current authentication methods include OAuth, `KAGGLE_API_TOKEN`, the access-token file, and legacy API key credentials. Configure secrets on the API host, never in the web client or repository.

## Known limitations

- Quota is reported as unknown until a stable machine-readable interface is confirmed and tested.
- The CLI documents notebook/kernel operations, not a generic always-on interactive session start/stop API. OMNIGRID does not claim to control interactive browser sessions.
- Kaggle sessions are temporary and quota-limited; no 24/7 availability promise is made.
- PostgreSQL and initial schema migrations are implemented, but backups, pool sizing, outbox, scheduler leases, and production operations are not complete.
- The current API is a development foundation. Do not expose it publicly until user authentication, CSRF policy (if cookie auth is added), rate limits, and deployment secrets are configured.

## Local setup

1. Copy `.env.example` to `.env`.
2. For local Docker Compose, change `POSTGRES_PASSWORD` from its development fallback to a strong local secret.
3. Add `KAGGLE_API_TOKEN` on the API host, or configure Kaggle OAuth/access-token file.
4. Run `docker compose up --build`; the API container migrates PostgreSQL before starting.
5. Open `http://localhost:3000` and API docs at `http://localhost:8000/docs`.
6. Verify `GET /health`, then `GET /api/v1/kaggle/status`, then explicitly run `POST /api/v1/kaggle/diagnostics`.

For tests outside Docker, leave `DATABASE_URL` unset to use temporary SQLite databases. To run migrations manually from `apps/api`, set `DATABASE_URL` and run `alembic upgrade head`.

Never paste a token into chat or a browser form.
