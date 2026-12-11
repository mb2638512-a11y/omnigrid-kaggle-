---
type: qa-findings
agent: qa
status: active
createdAt: 2026-12-11T00:43:19.180Z
updatedAt: 2026-12-11T00:57:33.340Z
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

## Run d8f848be-c9f9-4db1-9c8c-8887174534bf — 2026-12-11T00:54:29.048Z

- [INFO/api] All requested same-origin APIs return HTTP 200 application/json (route: /)
- [INFO/flow] Dashboard reaches API CONNECTED and renders returned backend state (route: /)
- [INFO/visual] Icon and manifest metadata are valid and load successfully (route: /)
- [LOW/visual] 390px navigation still initially crops the end of Settings despite corrected flex sizing (route: /)
  - Suggested fix: Add right-side padding and a subtle horizontal-scroll affordance, or reduce mobile gaps/padding enough for all five links to fit at 390px.
- [MEDIUM/visual] Development overlay still overlaps mobile dashboard content (route: /)
  - Suggested fix: Serve the preview with a production Next.js build to remove development-only overlays and messages.
- [INFO/console] No uncaught JavaScript errors or failed application requests were observed (route: /)

## Run 3ec25982-7b26-47eb-a405-9f01f8c3c68c — 2026-12-11T00:57:33.340Z

- [INFO/visual] 390px mobile navigation now wraps without clipping or horizontal overflow (route: /)
- [INFO/flow] Dashboard still renders connected backend state after the navigation change (route: /)
- [INFO/api] Same-origin provider, jobs, workers, quota, and capacity routes remain healthy (route: /)
- [INFO/console] Icon and manifest metadata load without favicon failures (route: /)
- [MEDIUM/visual] Development overlay continues to overlap mobile dashboard content (route: /)
  - Suggested fix: Serve the preview with a production Next.js build to remove the development overlay and development-only console message.
- [INFO/console] No uncaught JavaScript errors or failed application requests were observed (route: /)
