# Project Memory

One durable fact per bullet — decisions, preferences, constraints, gotchas.
Newest at the bottom. Curate in place: update what changed, delete what is
wrong, merge duplicates, flag contradictions with ⚠️. Use ⛔ for hard
"never do this" rules. When this file passes ~200 lines, consolidate detail
into topic files in this folder and keep a one-line pointer here.
Detail pages: `<topic>.md` next to this file. Journal: `log.md` (append-only).
Never store secrets, API keys, or tokens here.

## Facts
- Task: Test the OMNIGRID web interface on the current sandbox preview: load the home page, inspect responsive layout and console/network errors, and report any obvious UI/API issues. Do not change code or deploy. Preview URL to test: https://7e88… — Outcome: I’m beginning the QA run by loading the agreed product context and route scope, then I’ll exercise the preview in Chromium and finish with the required run report. The project wiki has no accepted PRD or flows yet, so I’m treating the home interface itself as the primary scope. I’ll validate its rendered controls, visible content, page behavior, and the browser’s console/network state without inferring unapproved requirements. The desktop render is visually stable, but the browser confirms the live build is calling `http://localhost:8000` for every dashboard API request. I’m checking whether the interface degrades cleanly after refresh and then exercising the narrow-screen breakpoint to cat… #run-summary (qa-agent, 2026-12-11) <!-- productos-run:wknb1a017d98d9n3petfnnty -->
