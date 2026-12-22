# Consolidated design review — 2026-12-22
Seven core documents retrieved from main, including test strategy. Design review only; no runtime tests.

## Findings
- Critical before publication: logical schema omits explicit owner approval, policy/mode, emergency stop and quota reservation entities. Add transactional representations and authorization consumption rules before implementing publisher.
- Major: master plan says initial supervised mode while autonomy spec says fresh install OFF. Interpret supervised as pilot target, OFF as installation default; reconcile master plan.
- Major: orchestration needs explicit job dependency records, attempt history, lease renewal and atomic completion semantics. Define in YTM-002.
- Major: long-form production scope and criteria remain undefined; avoid assuming Shorts pipeline covers it.
- Major: source intake from YouTube depends on retaining accessible original; local intake proposed first, owner confirmation needed.
- Major: independent quality evidence needs human-reviewed benchmark and language-specific thresholds; model agreement alone insufficient.
- Minor: README links and ticket register need updating as design evolves.
- Governance: original binary reference not archived; textual transcription exists but exact fidelity to original has not been independently checked.

## Readiness
YTM-000 remains open for original archive and closure. YTM-001 remains open for owner decisions. YTM-002 implementation is gated. Proposed defaults for owner confirmation: local folder, Ubuntu single host, English first, no paid API calls until budget approved, Africa/Lagos timezone, Monday week boundary, existing five Shorts/day and two long videos/week ceilings. These are not confirmed. No channel credentials needed for local development.

## Next action
Collect read-only host diagnostics and owner decisions; archive original source if available; update master plan, schema and ticket register; then implement persistent orchestration with synthetic fixtures and no network writes.
