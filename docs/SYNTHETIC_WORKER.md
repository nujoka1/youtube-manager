# YTM-002D — Dependency-aware synthetic worker
2026-12-22 | Offline development fixture only.

Historical 002D evidence: schema v4 and lease/retry/recovery behavior supersede the limitations described below; see [002E](LEASE_RECOVERY.md).

## Implementation
Schema 3 preserves existing queue/governance state and adds job_dependency
and a dedicated synthetic_harness marker. A dependency is a pre-existing job
with a lower ID; edges are immutable under normal API operations, and the
strictly decreasing prerequisite IDs exclude cycles. Each intent supports up
to 64 prerequisites. Dependency order is normalized for idempotency replay;
a changed dependency set conflicts with the original key. Existing jobs
upgrade with no prerequisites.

The synthetic worker is intentionally separate from the application runtime.
initialize_synthetic(path) exclusively creates a new file, initializes it and
marks it as a synthetic database. Existing files are not converted. Use an
owner-private directory. The marker is a development guard, not a security
boundary against someone with write access to the SQLite file.
run_one(path) requires the marker and a non-latched stop; it accepts only
synthetic.pass and synthetic.fail with a synthetic: subject. No callable
injection, media access, subprocess, AI inference, network or publishing
operations are implemented. Each result is a deterministic fixture outcome.

Claiming runs in a serialized BEGIN IMMEDIATE transaction: eligible queued
jobs have all prerequisites succeeded, are due, and are unattempted. The
leased transition and running transition occur in the same commit; RUNNING
is the durable claim. Attempt and fencing token are initialized to 1; this
is not a renewable lease or a general fencing protocol. Completion is
conditional on RUNNING/attempt 1/token 1. If stop is latched before completion
the synthetic job is quarantined instead of marked succeeded. Stop before
claim prevents claiming; already running synthetic work is not interrupted.
Prerequisites that fail, are cancelled, have unsupported kinds or remain
incomplete keep descendants queued (no automatic propagation yet).

Interruption or a completion write failure leaves RUNNING and no automatic
replay occurs. Lease expiry, real crash recovery, bounded retries, stale
worker fencing, error classification, and blocked-job resolution belong to
002E. No production worker, scheduling service or authenticated owner
interface is enabled. The main application remains OFF.

## Reproduce with an isolated temporary database
From the repository root:
```bash
PYTHONPATH=src python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from youtube_manager.jobs import enqueue
from youtube_manager.synthetic_worker import initialize_synthetic, run_one

with TemporaryDirectory() as tmp:
    db = Path(tmp) / "fixture.sqlite"
    initialize_synthetic(db)
    first = enqueue(db, kind="synthetic.pass", subject_id="synthetic:first", idempotency_key="fixture:1")
    second = enqueue(db, kind="synthetic.pass", subject_id="synthetic:second", idempotency_key="fixture:2", depends_on=(first.id,))
    assert run_one(db).id == first.id
    assert run_one(db).id == second.id
    assert run_one(db) is None
PY
```

## Verified evidence
Linux scratch environment, Python 3.12.16 / SQLite 3.55.0:
- 35 prior tests passed before implementation.
- 51 combined tests passed (16 added); compileall passed.
- Tests include schema v2 preservation/rollback, dependency ordering,
  normalized replay, cycle rejection, failed/cancelled/unsupported parents,
  transactional registration rollback, normal database denial, unsupported
  handler denial, concurrent synthetic claims (16 jobs, 24 calls, 8 threads),
  persisted outcomes, stop during execution, interruption and completion-write
  failure without replay. Interruptions were simulated with exceptions, not
  process kills. No actual media, remote service, production host or CI tested.
- Commands: PYTHONPATH=src python -m unittest discover -s tests -v;
  PYTHONPATH=src python -m compileall -q src tests.
