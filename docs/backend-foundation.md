# Backend foundation (Phase 1)

## Current implementation

- FastAPI application with a lifespan-managed SQLite audit database.
- Server-side Kaggle CLI adapter using subprocess argument arrays (never shell interpolation).
- Credential detection for current `KAGGLE_API_TOKEN`, legacy username/key, and local CLI credential files.
- Read-only diagnostics, own-kernel listing, kernel status, kernel logs, and audit history.
- Command timeouts and bounded output capture.
- CORS allow-list configured by `CORS_ORIGINS`.

## Verified Kaggle interface

The integration uses the official Kaggle CLI. Current documented kernel commands include list, push/update, pull, output, status, logs, and delete. This milestone deliberately enables only read operations. Kernel push requires a metadata-backed project directory and will be implemented with validation and explicit confirmation. Delete is intentionally not exposed.

The CLI's current authentication methods include OAuth, `KAGGLE_API_TOKEN`, the access-token file, and legacy API key credentials. Configure secrets on the API host, never in the web client or repository.

## Known limitations

- Quota is reported as unknown until a stable machine-readable interface is confirmed and tested.
- The CLI documents notebook/kernel operations, not a generic always-on interactive session start/stop API. OMNIGRID does not claim to control interactive browser sessions.
- Kaggle sessions are temporary and quota-limited; no 24/7 availability promise is made.
- SQLite is suitable for local single-instance development. Multi-instance production requires PostgreSQL and a durable queue.
- The current API is a development foundation. Do not expose it publicly until user authentication, CSRF policy (if cookie auth is added), rate limits, and deployment secrets are configured.

## Local setup

1. Copy `.env.example` to `.env`.
2. Add `KAGGLE_API_TOKEN` on the API host, or configure Kaggle OAuth/access-token file.
3. Run `docker compose up --build`.
4. Open `http://localhost:3000` and API docs at `http://localhost:8000/docs`.
5. Verify `GET /health`, then `GET /api/v1/kaggle/status`, then explicitly run `POST /api/v1/kaggle/diagnostics`.

Never paste a token into chat or a browser form.
