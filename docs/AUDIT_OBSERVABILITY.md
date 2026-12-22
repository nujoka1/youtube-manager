# YTM-002F — Logging, audit and operational diagnostics
2026-12-22 | Offline foundation; synthetic execution only.

## Durable audit model
Schema 5 creates job_event. Each row records an event ID, UTC timestamp,
internal job ID, event type, prior/new state, attempt, fencing token, policy
revision and allowlisted reason code. Database triggers record job registration
and changes to state/lease/execution metadata in the same transaction as the
mutation. Failed audit inserts cause the related job transaction to fail and
roll back. Duplicate registrations, repeated cancellation and no-op changes
do not fabricate new lifecycle transitions. Migration captures one explicitly
labelled baseline_snapshot per existing job, not invented pre-migration history.

Job and attempt correlation labels are derived from internal numeric IDs and
are scoped to a database; job event IDs provide ordered pagination. Governance
events already capture initialization and emergency-stop changes. Both audit
tables have normal UPDATE/DELETE guards; recursive triggers are enabled on
application connections to guard REPLACE as well. These are cooperative
append-only protections, not tamper-evident or authentication controls.
Raw kind, subject, idempotency key, media, credentials, free-form exception
messages and paths are excluded from job audit records. Unknown failure reasons
are stored as the literal code redacted in job_event; underlying job data is
not a log redaction boundary.

## Structured diagnostics
The youtube_manager.operations Python logger emits JSON for enqueue, cancel,
synthetic initialization, run_one, recover and heartbeat when the caller
configures logging. Every invocation receives a random operation correlation
ID; successful job operations may include the internal job ID, attempt, state
and allowlisted reason. Operation completion is distinct from job success.
Failed operations record a fixed classification rather than raw exceptions
or arguments. Diagnostic emission is best effort and cannot revoke an already
committed write; the SQLite event is the atomic lifecycle evidence. Diagnostic
records are not automatically persisted, shipped or linked to a durable
authenticated actor. Denied operations are not yet durably journaled.

For a local development script, configure Python logging with:
```python
import logging
logging.basicConfig(level=logging.INFO, format="%(message)s")
```

## Read-only CLI
Use an existing owner-controlled database; initialize/migrate explicitly first:
```bash
PYTHONPATH=src python -m youtube_manager.cli init-db --db data/manager.sqlite
PYTHONPATH=src python -m youtube_manager.cli diagnostics --db data/manager.sqlite
PYTHONPATH=src python -m youtube_manager.cli audit-events --db data/manager.sqlite --limit 100
PYTHONPATH=src python -m youtube_manager.cli audit-events --db data/manager.sqlite --job-id 1 --after-id 0
PYTHONPATH=src python -m youtube_manager.cli governance-events --db data/manager.sqlite
```
Audit reads are bounded (1–1000 events per page), order by event ID and do not
create or migrate databases. Diagnostics returns current governance status,
schema, synthetic marker presence, job state counts, overdue claims, due retries
and audit counts in one read snapshot. These counters are not proof of an
operational production worker. No monitoring agent, external log sink,
alerting, retention/rotation, audit export verification, clock qualification,
authenticated operator, tamper-evident storage or production deployment exists.
The application remains OFF.

## Evidence
Scratch Linux, Python 3.12.16 / SQLite 3.55.0.
- 66 baseline tests passed; 81 combined tests passed (15 added).
- Compileall passed; init-db, diagnostics and governance-events exercised as
  separate CLI processes with valid JSON output.
- Tests verified lifecycle and lease events, correlation, retry/recovery reason
  codes, concurrent replay, audit insertion failure rollback for registration
  and completion, migration snapshot/rollback, normal append-only protections,
  redaction (including unknown reason and exception arguments), diagnostic
  logger failure not altering committed state, read-only paginated queries,
  CLI JSON and worker operation vs job outcome.
- Commands: PYTHONPATH=src python -m unittest discover -s tests -q;
  PYTHONPATH=src python -m compileall -q src tests.
- No CI, target machine, real media, external service or production readiness
  claimed. Next: YTM-002G automated tests and CI.
