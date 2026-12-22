# YTM-002C — Durable offline job queue
2026-12-22 | Development only; no execution authority.

Historical 002C evidence: schema v3 and a dedicated synthetic worker are documented in [002D](SYNTHETIC_WORKER.md).

## Design
Schema version 2 adds job identity, lifecycle state, attempts, lease/fencing
fields, next-run and creation/update UTC timestamps, and the policy revision at
registration. A unique idempotency key and SQLite BEGIN IMMEDIATE serialize
registration. Version 1 upgrades transactionally without resetting governance
state; an invalid version 1 governance state or failed migration blocks the
upgrade. Both migrations run atomically on a fresh database.

The queue exposes a Python API in youtube_manager.jobs:
- enqueue(path, kind=..., subject_id=..., idempotency_key=...) stages an inert
  intention. Exact replay returns the existing job; changing kind or subject
  for an existing key raises IdempotencyConflict. A caller must use a stable
  key for the same logical operation. Different keys are not deduplicated.
- get_job(path, job_id) and list_jobs(path, after_id=0, limit=100) read without
  creating databases; paging is ID-ordered and bounded, not a cross-page snapshot.
- cancel(path, job_id) changes queued to cancelled atomically and is idempotent.
  Cancelled identities are retained to block accidental recreation by replay.
- Emergency stop blocks new registration, but permits reads, identical replay
  and cancellation. OFF still prohibits processing: inert local registration is
  distinct from execution. No worker, dispatcher, network or AI call exists.
- Only queued and cancelled jobs are accepted at runtime. Other documented
  states and execution fields are reserved for subsequent worker/recovery tickets.
  Lease, fencing, retry and dependency semantics are not implemented here.

Identifiers are bounded ASCII tokens; no arbitrary executable payload or media
location is accepted. Job kinds are opaque labels, not executable commands; a
strict handler registry is required before execution. The policy revision is
provenance, not authorization. Future workers must check the current policy
and rights independently. All writes assume a trusted local database owner.
Triggers protect normal update/delete paths, not adversarial SQL or file edits.
Full audit events, retention policy, storage limits, auth, backups and recovery
qualification remain open. No publishing or paid services are enabled.

## Minimal local example
Use a disposable database under an owner-controlled directory. From the root:
```bash
umask 077
mkdir -p data
PYTHONPATH=src python -m youtube_manager.cli init-db --db data/queue-test.sqlite
PYTHONPATH=src python - <<'PY'
from pathlib import Path
from youtube_manager.jobs import enqueue, cancel, list_jobs

db = Path("data/queue-test.sqlite")
job = enqueue(db, kind="intake", subject_id="recording:demo", idempotency_key="intake:demo:v1")
assert enqueue(db, kind="intake", subject_id="recording:demo", idempotency_key="intake:demo:v1") == job
print(list_jobs(db))
print(cancel(db, job.id))
PY
```

## Evidence
Linux scratch environment, Python 3.12.16, SQLite 3.55.0.
- Baseline 17 existing tests passed.
- Combined: 35 tests passed (18 new queue tests), via
  `PYTHONPATH=src python -m unittest discover -s tests -v`.
- `PYTHONPATH=src python -m compileall -q src tests` passed.
- Synthetic tests cover migration preservation/rollback, invalid v1 state, duplicate
  and conflicting concurrent registration, cancellation retention, failed
  writes rollback, fail-closed missing DB/version, bounded pagination,
  unsupported execution states and subprocess replay after cancellation.
- No worker crash injection, real media, remote API, CI or target host tests.
  YTM-002 remains open pending subsequent implementation and acceptance.
