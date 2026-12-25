# Engineering ticket register
2026-12-22
Master plan is the authoritative dependency and acceptance-gate specification.
| ID | Scope | Status |
|---|---|---|
| YTM-000 | Repository governance | In progress |
| YTM-001 | Requirements and architecture | In progress — design review; owner confirmation pending |
| YTM-002 | Persistent orchestration | Accepted — offline development only (002A–002H); production NO-GO |
| YTM-003 | Rights and intake | Accepted — 003A–003F local and hosted offline qualification PASS; fixture-only development; production NO-GO |
| YTM-004 | Transcription | In progress — 004A design complete; 004B fixture implementation hosted PASS; final acceptance and merge pending |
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
- 003F: [independent fresh-copy acceptance](RIGHTS_INTAKE_ACCEPTANCE.md); local and four-lane hosted offline PASS after remediation; run 51298197653, artifact digests and reports verified.

## YTM-004 implementation sequence
- 004A: [transcription architecture and contract](TRANSCRIPTION_ARCHITECTURE.md); design baseline only; owner-authorized fixture-only exception.
- 004B: fixture request/result contract implemented on draft PR #1. Hosted run 51847546028 passed 192 tests per lane, including 26 mandatory transcription tests, on Python 3.11–3.14. Source provenance and artifact metadata verified; independent ZIP bytes and final contract acceptance pending. See ENGINEERING_LOG.md. No merge or operational authorization.
- 004C: proposed fixture persistence/integration and recovery qualification; separate scope review before implementation.
- 004D: future separately authorized real ASR adapter and target-host evaluation.
- 004E: independent acceptance including full hosted matrix and quality evidence; dependent on remaining real-world and release gates.
