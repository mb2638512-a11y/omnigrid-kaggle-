---
type: qa-report
agent: qa
status: fail
createdAt: 2026-12-11T00:43:26.345Z
updatedAt: 2026-12-11T00:43:26.345Z
runId: 55a0d90d-6a0e-414a-a9ec-498b15dd574f
---

# QA Report — FAIL

## Summary

The OMNIGRID home interface renders coherently at desktop and 390px mobile widths, its in-page navigation works, and its principal controls have accessible names. The run fails because the deployed browser bundle targets http://localhost:8000 for every API call, leaving provider status, quotas, jobs, capacity, and worker data unavailable; same-origin API probes return HTML 404 responses. The preview also exposes a development-tools overlay that overlaps mobile content, clips the final mobile navigation item, and requests a missing favicon.

## Severity Counts

- Critical: 1
- High: 0
- Medium: 1
- Low: 2
- Info: 1

## Routes Tested

- `/`

See `findings.md` for the per-issue log.
