# OMNIGRID Kaggle

A responsive, installable web control plane for authorized Kaggle compute workloads. Phase 1 is Kaggle-only.

## Product
A single web app for Android, iOS, tablets, laptops, and desktops. The browser talks to the OMNIGRID API; Kaggle credentials remain server-side.

## Reality and safety
Kaggle is temporary, quota-limited compute—not a guaranteed 24/7 production host. The platform will use documented APIs and permitted account operations only. It will not bypass quotas, session limits, account controls, or provider terms. No paid resource may be enabled without explicit approval.

## Architecture
- `apps/web`: Next.js App Router + TypeScript responsive PWA.
- `apps/api`: FastAPI control-plane API.
- `packages/contracts`: shared API contracts (planned).
- `docs`: architecture, security, and Kaggle integration notes.
- Docker Compose for local development.

## Phase 1 milestones
1. Responsive dashboard shell and installable PWA.
2. Server-side Kaggle credential setup and health diagnostics.
3. Read-only capability/quota discovery where supported.
4. Notebook/job operations only after verifying the current supported Kaggle API surface.
5. Persistent job state, audit events, monitoring, and tests.

## Development
See [architecture](docs/architecture.md), [Kaggle integration](docs/kaggle-integration.md), and [security](docs/security.md).
