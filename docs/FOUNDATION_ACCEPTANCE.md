# YTM-002H — Fresh-copy foundation acceptance
2026-12-22 | Limited hardware-independent development qualification

## Scope and evidence
Acceptance target: YTM-002 crash/restart persistence and prevention of duplicate
local work, as implemented in an OFF-mode ordinary database and an isolated
synthetic execution harness. This is a fresh-copy engineering verification by
the same development assistant, not independent human review or production
approval. No real recordings, accounts, credentials, inference, payments or
external publishing were involved.

Baseline main bbda68037e33fc63090322ca87bf3abb23d4ab8c fetched from GitHub;
all 44 tracked text files matched Git blob SHA-1 independently. The full
local gate passed with 87 tests (Python 3.12.16 / SQLite 3.55.0).
Hosted run 51169894741 was confirmed completed/success for the baseline
documentation revision; earlier implementation run 51169616495 had four
successful lanes and reports matching the same source fingerprint.

## Critical-for-production audit finding and remediation
Original v5 behavior reproduced in a disposable DB: drop job_event_insert,
call enqueue, observe a persisted QUEUED job and zero audit events. This is
a major local reliability flaw and would be critical in production. A version
number and table-presence check alone did not enforce the required audit
schema.

Remediation: every state load verifies connection foreign-key / recursive
trigger settings and required schema objects (type, name, target table and
stored SQL definition) against a reference generated from the shipped
migrations in memory. The reference is cached per schema version. Missing
or replaced required objects block reads/writes and migration; existing
databases are never silently repaired. This stays schema v5 because the
on-disk structure is unchanged. Additional objects are not rejected (fault
injection and trusted local administration are allowed); this is not protection
against arbitrary malicious SQL, a modified application, or hidden prior
audit deletion. Exact SQLite stored definitions are intentionally checked
fail-closed; future engine migration or manual schema changes may require
explicit qualification. No live production data was involved.

## Acceptance matrix
| Criterion | Evidence | Result |
|---|---|---|
| Fresh default OFF and invalid/missing DB denies capability | baseline/regression CLI and corruption test | Pass locally |
| Transactional migration / rollback | v1–v5 regression; incomplete v4 denied | Pass locally |
| Durable registration, idempotency and restart | same-key replay, 12 concurrent subprocess registrations, one job and one event | Pass locally |
| Dependency ordering, failure propagation and cancellation | synthetic graph success/failure/quarantine, final event reconciliation | Pass locally |
| Crash after committed claim | real process kill, natural expiry, bounded retry, restart | Pass locally |
| Stale and cross-instance claims | expired/token mismatch and distinct harness tests | Pass locally |
| Emergency stop | persisted latch, blocked new work and renewal; synthetic completion quarantined | Pass locally |
| Audit atomicity and required schema | prior insert-failure rollback plus missing/replaced trigger/index denial | Pass locally after remediation |
| Local backup/restore smoke | stopped ordinary DB copied via SQLite backup API; jobs, audit, stop, integrity and foreign keys verified | Pass locally (not active-worker restore) |
| Full package and CLI smoke | clean Python 3.12 install, no runtime deps, pip check | Pass locally |
| Python 3.13 source compatibility | 95 tests and static gate; no pip/ensurepip for local package check | Pass, partial locally |
| Python/SQLite cross-version open | fresh schema 5 created on 3.12/SQLite 3.55 opened on 3.13/SQLite 3.46 and vice versa | Pass locally |
| Hosted full matrix on remediation | run 51170763850; all four lanes and matching logs | Pass |
| Owner target-host, hardware, production qualification | not available | Not run |

Evidence: [baseline](evidence/YTM-002H-baseline-python312.json),
[remediated full local report](evidence/YTM-002H-remediated-python312.json),
[remediated partial local report](evidence/YTM-002H-remediated-python313.json).
Remediated local suite: 95 passing tests (8 additional acceptance tests);
minimum regression count increased to 95. Local source fingerprint in both
reports matches; no actual commit identity assigned to the scratch copy.

## Decision boundary
Development-stage acceptance: PASS. Hosted full matrix on the remediation
completed successfully; the scoped YTM-002 foundation is accepted. YTM-000/001 remain open under the owner's previously recorded
hardware-independent development exception. YTM-003 may proceed only as
offline implementation/tests after foundation acceptance; no rights grant is
assumed and no actual source intake is authorized by this result. Production
is NO-GO. Outstanding: owner scope/hardware/rights/timezone/budget/notification
configuration, original reference archive, authenticated owner controls,
tamper-evident audit, branch protection, full static type/lint/CVE audit,
storage limits, actual target host, active-worker backup/recovery, power/disk
failure, clock anomalies, service/worker resource control and future remote
reconciliation. No G0–G5 gate is closed.

## Hosted remediation evidence and closure
[Run #3](https://github.com/nujoka1/youtube-manager/actions/runs/51170763850) completed successfully for a59745333aed381a9161220e362f5482895b5d36. Python 3.11.18, 3.12.16, 3.13.18 and 3.14.10 all passed 95 tests, static checks, offline wheel build, clean install, pip check and CLI smoke. The four logs were read and parsed; each CI revision matches the implementation commit and each source digest matches the remediated local reports. [Extracted hosted reports](evidence/YTM-002H-hosted-run-3.json). Closure applies only to offline orchestration development; not production or G0–G5. Evidence-only documentation changes leave the validated source digest unchanged.
