# PostgreSQL storage foundation

The API uses SQLAlchemy 2 with PostgreSQL for deployment and SQLite for local
development/tests. Configure `DATABASE_URL` with a SQLAlchemy URL, for example:

```text
postgresql+psycopg://USER:PASSWORD@HOST:5432/omnigrid
```

Docker Compose now starts PostgreSQL 17 and waits for its health check before
starting the API. Set a strong `POSTGRES_PASSWORD` in the deployment environment.
The Compose fallback is only for local development and must not be used publicly.

## Atomic job acceptance

A job and its `job.accepted` outbox event are committed in the same database
transaction. The unique idempotency-key constraint prevents duplicate jobs even
when retries race. The outbox is not yet consumed: provider dispatch remains
disabled until the scheduler, capacity checks, leases, and worker adapter exist.

## Existing data

The new schema is created for fresh databases. This change does not copy existing
SQLite records into PostgreSQL. Back up any existing SQLite database and perform
an explicit migration before switching a live installation; no existing data is
silently copied or deleted.

## Remaining production work

- Alembic schema migrations and tested SQLite-to-PostgreSQL data migration.
- Outbox publisher with retry/backoff and idempotent consumers.
- Scheduler leases and row-level locking for multi-instance dispatch.
- Tenant authentication and per-tenant data isolation.
- Backups, restore drills, monitoring, and secret rotation.
