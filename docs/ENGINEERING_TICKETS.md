# Engineering ticket register
2026-12-22
Master plan is the authoritative dependency and acceptance-gate specification.
| ID | Scope | Status |
|---|---|---|
| YTM-000 | Repository governance | In progress |
| YTM-001 | Requirements and architecture | In progress — design review; owner confirmation pending |
| YTM-002 | Persistent orchestration | Accepted — offline development only (002A–002H); production NO-GO |
| YTM-003 | Rights and intake | Accepted — 003A–003F local and hosted offline qualification PASS; fixture-only development; production NO-GO |
| YTM-004 | Transcription | In progress — 004A design complete; 004B fixture contract accepted and merged; post-merge hosted PASS; 004C fixture persistence accepted and merged; 004D owner-authorized; design in progress |
| YTM-005 | Clip intelligence | Pending |
| YTM-006 | Media production | Pending |
| YTM-007 | Metadata and branding | Pending |
| YTM-008 | Independent quality gate | Pending |
| YTM-009 | OAuth and private upload | Pending |
| YTM-010 | Scheduling and supervised publication | Pending |
| YTM-011 | Analytics | Pending |
| YTM-012 | Pilot and autonomy qualification | Pending |
| YTM-013 | Autonomous publishing | Pending |
| YTM-014 | Adaptive optimization | Pending |
| YTM-015 | Dashboard and integrations | Pending |
| YTM-016 | Production operations | Pending |

Each ticket requires scope, dependencies, acceptance tests, evidence, known limitations and a commit or PR reference. No ticket closes on implementation claims alone. Critical defects block release.

## YTM-002 implementation sequence
- 002A: offline Python foundation; 2 baseline unit tests passed.
- 002B: transactional SQLite state/configuration; local tests passed; see [evidence](FOUNDATION_DATABASE.md).
- 002C: persistent job queue; local tests passed; see [evidence](PERSISTENT_QUEUE.md).
- 002D: dependency-aware dedicated synthetic worker; local tests passed; see [evidence](SYNTHETIC_WORKER.md).
- 002E: synthetic lease recovery, retries, fencing and dependency propagation; local tests passed; see [evidence](LEASE_RECOVERY.md).
- 002F: transactional lifecycle audit and redacted diagnostics; local tests passed; see [evidence](AUDIT_OBSERVABILITY.md).
- 002G: automated offline validation and CI workflow; local and four-lane hosted CI passed; see [evidence](CI_VALIDATION.md).
- 002H: fresh-copy acceptance and audit schema remediation; 95 local tests passed and four hosted lanes passed; see [evidence](FOUNDATION_ACCEPTANCE.md).

## YTM-003 implementation sequence
- 003A: [rights and intake architecture](RIGHTS_INTAKE_ARCHITECTURE.md) recorded; design only.
- 003B: [immutable schema and migration](RIGHTS_SCHEMA.md); offline local gates passed; hosted run failed with unavailable diagnostics (see 003C).
- 003C: [deterministic fixture rights lifecycle](RIGHTS_ENGINE.md); local gates passed, hosted pending.
- 003D: [bounded fixture intake and verified storage](MEDIA_INTAKE.md); local gates passed, hosted qualification pending.
- 003E: [offline admission integration and audit](FIXTURE_ADMISSION.md); local gates passed, hosted qualification pending.
- 003F: [independent fresh-copy acceptance](RIGHTS_INTAKE_ACCEPTANCE.md); local and four-lane hosted offline PASS after remediation; run 51298197653, hosted logs and artifact metadata verified; independent ZIP digest/content inspection not established.

## YTM-004 implementation sequence
- 004A: [transcription architecture and contract](TRANSCRIPTION_ARCHITECTURE.md); design baseline only; owner-authorized fixture-only exception.
- 004B: fixture contract accepted for integration preparation; run 51848053520 passed 194 tests per lane including 28 mandatory transcription tests on Python 3.11–3.14. See TRANSCRIPTION_ACCEPTANCE.md and ENGINEERING_LOG.md. Merged at a6e3ec1; post-merge run 51848484138 passed all four lanes. No operational authorization.
- 004C: accepted fixture persistence, schema 10, audit and clock guard; PR #2 merged at 60e9a2a; post-merge run 51865761640 passed 242 tests per lane, 74 mandatory, four lanes. Operational recovery, stale backup and physical durability remain release blockers.
- 004D: owner authorized 2026-12-26: local faster-whisper development, model downloads and authorized test audio; no paid API calls, YouTube account operations or publishing. Target-host evaluation and independent validation required.
- 004E: independent acceptance including full hosted matrix and quality evidence; dependent on remaining real-world and release gates.
