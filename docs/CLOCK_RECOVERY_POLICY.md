# Clock continuity recovery policy

Status: proposed operational design; fixture runtime remains fail-closed. No recovery command or production authority is introduced.

## Failure boundary

A committed pending intent means the previous decision may have observed a later time without durably recording it. Restart, timeout, PID disappearance, or an apparently valid database integrity check cannot establish clock continuity. An older backup may omit both intent and high-water state.

## Current fixture policy

- Never automatically clear an orphan intent.
- Deny all five clock-consuming decision paths before invoking the clock.
- Preserve emergency-stop capability and evidence.
- Do not manually delete the intent to resume processing.
- Treat the affected fixture database as quarantined; a new isolated synthetic database may be used for unrelated tests, not as continuation of the affected rights history.

## Future operational recovery prerequisites

1. Stop all workers and isolate the database and associated storage.
2. Preserve a consistent database snapshot, intent token, high-water value, audit history and source lineage.
3. Establish trusted time and an independently durable monotonic checkpoint outside the restored database. If continuity cannot be established, remain stopped.
4. Reconcile rights and policy against current authoritative records; invalidate stale approvals and outstanding execution leases.
5. Require explicit authorized recovery approval and append a durable recovery audit linked to the incident.
6. Atomically advance the high-water checkpoint and resolve the exact intent under exclusive recovery control. Never lower the checkpoint.
7. Requalify before resuming; recovery itself grants no execution authority.

## Acceptance before operational implementation

Test orphan intent, competing recovery, wrong token, stale backup, missing external checkpoint, rollback of time, interrupted recovery, revocation during recovery, audit failure and unauthorized recovery. Establish target-host power-loss and storage durability evidence. Recovery design requires separate review and authorization.

## Limitations

SQLite integrity checks cannot establish freshness or trusted time. The current fixture guard protects cooperative application paths, not arbitrary privileged SQL writers or malicious filesystem replacement. Availability is intentionally sacrificed when continuity is uncertain.
