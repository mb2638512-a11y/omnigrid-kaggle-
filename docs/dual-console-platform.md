# OMNIGRID dual-console platform foundation

## Product shape

OMNIGRID is a provider-neutral control plane with two separately authorized surfaces backed by one API and one durable control-plane database.

- **Public Console** (`/`): customer workspace for projects, workloads, provider connections owned by that customer, usage, artifacts, and support.
- **Owner Console** (`/owner`): private operator surface for platform-wide health, provider fleet, quota policies, tenant administration, secret metadata, audit events, billing controls, and emergency actions.
- **API**: tenant-scoped application API. Public requests must resolve a verified identity and tenant before any resource lookup.
- **Operator API**: separate owner-only authorization dependency. It must not inherit trust from a hidden route, browser state, a shared public token, or a client-supplied role.
- **Workers**: asynchronous, idempotent job execution with leases, bounded retries, cancellation, checkpoints, and provider-specific adapters.

## Non-negotiable security boundaries

1. Authenticate every public API request. Resolve `user_id` and `tenant_id` from a verified server-side session/token; never accept either as trusted request data.
2. Authorize every database read/write by tenant. Add tenant ownership to projects, jobs, artifacts, provider connections, API credentials, and usage records. Use PostgreSQL row-level security as defense in depth where practical.
3. Owner access requires a distinct owner identity/role, MFA, short-lived sessions, server-side authorization, and immutable audit events for privileged actions.
4. Secrets are write-only from the UI. Encrypt at rest using a managed key/KMS envelope; redact values from logs, traces, errors, exports, and analytics. Rotate and revoke credentials.
5. Public and owner frontends may share design primitives, not authorization assumptions. The owner API must reject customer sessions even if a user manually opens `/owner`.
6. Rate-limit by identity, tenant, IP, and sensitive operation. Add CSRF protection for cookie sessions, secure cookies, origin checks, request size limits, and strict CORS.
7. Provider execution is opt-in and policy-bounded: enforce account quotas, finite wall-clock limits, explicit budgets, approved templates, and provider terms. Never advertise unlimited compute.
8. All destructive or spend-affecting actions require explicit confirmation and an auditable actor/reason. Support kill switch and provider-level dispatch disable.
9. Keep control-plane services independent from burst/temporary compute workers. Kaggle is a best-effort batch provider, not a guaranteed 24/7 host.
10. No production launch until auth, tenant isolation, owner MFA, secrets, backup/restore, abuse controls, and provider integration tests pass.

## Main product domains

- Identity & organizations: users, tenants, invitations, membership, roles, sessions, MFA.
- Projects & deployments: project registry, source connections, build/deploy lifecycle, environment config, domains.
- Workloads: job templates, queues, scheduling, idempotency, attempts, logs, checkpoints, artifacts.
- Providers: provider registry, capability discovery, credentials, quota snapshots, health, placement, circuit breakers.
- AI/model gateway: customer-owned keys, model routing, budgets, provider health, request metering.
- Data services: managed database lifecycle, object storage, backups, retention, restore drills.
- Automation: visual workflow definitions, triggers, schedules, retries, approvals, run history.
- Billing & usage: metering, budgets, invoices/credits, usage alerts, hard/soft limits.
- Governance: audit log, policy engine, access reviews, incident controls, export/delete workflows.

## Delivery phases

### Phase A — dual-console shell (this branch)
- Keep the current compute dashboard as the first public-console surface.
- Add a visually distinct owner-console route that is intentionally locked until server-side owner auth exists.
- Document the authorization and tenant-isolation contract.

### Phase B — identity and tenancy
- Add database migrations for users, tenants, memberships, sessions, MFA enrollment, and audit events.
- Implement OIDC/email auth, secure session rotation, owner MFA, tenant context resolution, and authorization tests.
- Add tenant ownership and tenant-scoped query helpers to every customer resource.

### Phase C — owner operations API
- Add owner-only endpoints for provider fleet, quota policy, tenant suspension, secret metadata, dispatch kill switch, and audit search.
- Enforce owner policy in the API layer; frontend visibility is not security.
- Add confirmation/reason requirements for destructive and spend-affecting actions.

### Phase D — public self-service
- Projects, workload templates, model connections, storage/database requests, usage and workflow builder.
- Customer secrets use write-only forms and are scoped to a tenant/project.
- Add quotas, budget ceilings, concurrency controls, fair scheduling, and abuse prevention.

### Phase E — provider expansion and release
- Verify Kaggle end-to-end using a rotated token entered only into the server secret store.
- Add additional providers behind the same capability contract.
- Test retries, provider outages, quota exhaustion, cancellation, checkpoint restore, backups, isolation, and disaster recovery.
- Release only after security review and operator sign-off.

## Current implementation facts

- Existing API has a temporary single-token production gate. This is not multi-user authentication and must not be treated as sufficient for public SaaS.
- Existing compute queue and provider foundation remain useful and should be preserved.
- Kaggle Docker daemon, persistent hosting, public ingress, and multi-tenant container hosting remain unverified.
- The owner route is a locked UI shell only. It does not grant access or claim authentication is implemented.
- Production deployment is deliberately not triggered by this work.
