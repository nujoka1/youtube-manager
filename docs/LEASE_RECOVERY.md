# YTM-002E — Synthetic leases, retries and recovery
2026-12-22 | Dedicated offline fixture only; real processing remains OFF.

Historical 002E evidence: schema v5 audit/diagnostics extend this foundation; see [002F](AUDIT_OBSERVABILITY.md).

## Schema and lifecycle
Schema 4 adds failure_reason, a lease expiry index, and a randomly generated
synthetic harness instance ID. An upgrade of a v3 marked synthetic database
quarantines unresolved legacy unleased claims without automatically replaying
them; ordinary databases are still not executable. Migration is transactional.

The isolated worker can claim queued or due retry_wait synthetic jobs with
satisfied prerequisites. A committed RUNNING claim increments attempt and
fencing_token and has a UTC lease deadline. A claim is bound to the harness
instance ID, job identity and attempt/token. Heartbeat explicitly renews a
current, unexpired claim and never shortens its deadline. Completion checks
current ownership, state and expiry in the same write transaction; expired,
superseded or different-instance claims cannot renew or finish. Claiming and
recovery serialize via BEGIN IMMEDIATE. No automatic heartbeat thread exists;
these instant fixtures expose explicit renewal for subsequent worker design.

Default lease 30 seconds; explicit durations 1–300 seconds. At most three
attempts, with 1 and 2 second exponential retry delays (development settings
only). Fixed fixtures: synthetic.pass succeeds; synthetic.fail quarantines;
synthetic.flaky fails transiently once then succeeds; synthetic.retry fails
transiently every time, quarantining on exhaustion. No arbitrary handler,
media IO, subprocess execution by the worker, paid or network actions.
Actual process tests spawn the worker externally, not through job payloads.

recover(path) or the next run_one(path) handles up to 100 expired claims and
100 blocked descendants per call. Expired claims transition to retry_wait or
quarantined (on exhaustion or stop); retries obey the due time. Failed,
cancelled and unsupported prerequisites quarantine dependent synthetic jobs,
including transitive descendants over repeated maintenance calls. Ordinary
jobs are never mutated by the synthetic worker. Retry-wait jobs can be
cancelled without releasing their identity. A stop prevents new claims and
renewal; completion under stop is quarantined, and expired active work is
quarantined rather than retried. Stop does not terminate a running process.

## Boundaries and residual risks
This is a cooperative, local, trusted-OS SQLite experiment. The harness ID
is not authentication; copying an active DB also copies its identity and is
unsupported. Host UTC wall clock is assumed stable (clock rollback/suspend
not qualified). Real-world external calls cannot be made exactly-once by a
local fencing token; they need independent policy gates, idempotency and
remote reconciliation. Production worker credentials and handlers,
automatic maintenance/heartbeats, resource budgets, backup/restore, durable
job event history, power-loss/disk-full tests, target host and CI remain open.
No production gate closes.

## Evidence
Scratch Linux, Python 3.12.16, SQLite 3.55.0.
- Baseline 51 tests passed; combined 66 tests passed (15 new recovery tests).
- Python compilation checks passed.
- Real OS process termination test: a subprocess commits a one-second lease,
  emits its job ID, and is killed. Recovery waits for natural expiration, then
  a different subprocess waits for the real retry delay and completes attempt
  2 with fencing token 2. Other expiry/backoff tests use synthetic timestamp
  adjustment to stay deterministic. No real media or external services.
- Tests also cover stale/expired completion and renewal denial, cross-harness
  claims, retry exhaustion for transient outcomes and expired leases, renewal
  without shortening, migration rollback, concurrent recovery, dependency
  propagation, cancellation and bounded maintenance.
- Commands: PYTHONPATH=src python -m unittest discover -s tests -q;
  PYTHONPATH=src python -m compileall -q src tests.
