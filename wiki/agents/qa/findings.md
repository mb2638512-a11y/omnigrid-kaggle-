---
type: qa-findings
agent: qa
status: active
createdAt: 2026-12-11T00:43:19.180Z
updatedAt: 2026-12-11T00:47:16.998Z
tags: []
---

# QA Findings

Append-only log of findings across QA runs. Most-recent appended at bottom.

## Run 55a0d90d-6a0e-414a-a9ec-498b15dd574f — 2026-12-11T00:43:19.180Z

- [CRITICAL/api] Dashboard is hard-wired to localhost, leaving all live OMNIGRID data unreachable (route: /)
  - Suggested fix: Set NEXT_PUBLIC_API_BASE_URL to the deployed API origin or add a same-origin reverse proxy for /api/v1/*, then verify CORS and authentication from the public preview.
- [MEDIUM/visual] Development tooling is exposed and overlaps content in the mobile viewport (route: /)
  - Suggested fix: Serve the preview with a production Next.js build so development overlays and development-only console output are absent.
- [LOW/visual] Mobile navigation clips the Settings label at 390px without an overflow affordance (route: /)
  - Suggested fix: Add end padding plus a fade/scroll indicator, or switch the narrow navigation to a menu so every destination is visibly discoverable.
- [LOW/console] Preview requests a missing favicon on initial load (route: /)
  - Suggested fix: Reference /icon.svg as the favicon in metadata or provide /public/favicon.ico.
- [INFO/a11y] Primary page structure and controls expose usable accessible names (route: /)

## Run afe1ac5e-2746-406c-a7ca-51bc05db42ce — 2026-12-11T00:47:16.998Z

- [INFO/api] Same-origin API proxy now returns valid JSON for provider, jobs, and scheduler workers (route: /)
- [INFO/flow] Dashboard loads connected API state and manual refresh completes successfully (route: /)
- [MEDIUM/visual] Development tooling remains exposed and overlaps the mobile dashboard (route: /)
  - Suggested fix: Serve the preview with a production Next.js build so development overlays and development-only console output are absent.
- [LOW/visual] Mobile navigation still clips the Settings label at 390px (route: /)
  - Suggested fix: Add end padding and a horizontal overflow affordance, or collapse narrow navigation into a menu.
- [INFO/console] No uncaught browser errors or failed application requests were observed (route: /)
