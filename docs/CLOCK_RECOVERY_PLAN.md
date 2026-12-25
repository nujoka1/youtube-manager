# Clock continuity recovery — issue #3

Status: proposed fixture-only design; operational authorization remains prohibited.

## Failure model
The SQLite high-water update shares the decision transaction. Savepoints protect it from recoverable statement failures but not outer rollback, ambiguous commit or process death. A second write attempted only after failure is insufficient: the process may die first. A database restored from backup can also lose committed history. No purely local mechanism can prove continuity against arbitrary rollback of all persistent state or an untrusted clock.

## Proposed protocol
Use a separate durable pre-observation intent, serialized across all clock-consuming entry points (rights.evaluate, admission.admit_fixture, admission.recheck_fixture_admission, transcript registration and retrieval). Prefer a committed SQLite intent row over an additional filesystem journal: it avoids a second storage format and makes pending-state inspection transactional. Acquire a stable per-database cooperative lock before any intent or decision transaction; preserve existing intake-root-before-database lock order. All cooperating clock consumers must participate. Never sample the clock before the intent commit is confirmed. Validate database identity and schema on each connection; no automatic creation or clearing of a missing guard.

1. Under the lock, commit a unique pending intent. Existing pending intent denies all new clock-consuming operations.
2. In a new BEGIN IMMEDIATE transaction, verify exact pending identity, sample the injected fixture clock once, and evaluate current rights, source, policy and stop. Persist high-water and decision/audit together, retaining existing savepoint semantics. Clear pending only in that same successful transaction, including ordinary denials. An invalid or rolled-back clock must not reduce high-water.
3. Return eligible results or transcript bytes only after confirmed commit. Failure or ambiguous outcome returns denial without payload. A pending intent after crash blocks future requests, including those with earlier timestamps.
4. No automatic stale-intent timeout or retry clearance. Recovery is a separately authorized, audited operation with independently established trusted time and database lineage. For fixture scope, leave pending intents blocked; use a fresh isolated fixture database for further experiments. Do not introduce a production recovery command yet.

## Limits and assumptions
SQLite durable commit (FULL synchronous), reliable local filesystem and cooperating processes; no hostile privileged writer, arbitrary database replacement, rollback of all storage, or untrusted time guarantee. An ambiguous first intent commit must deny before clock sampling. A crash after successful final commit but before response permits safe replay subject to fresh rights checks. A persistent lock file must not be replaced while held; validate path/inode and use bounded lock acquisition. Backup/restore requires explicit continuity requalification; a restored clean snapshot is not evidence of continuity. Operational trusted time and storage lineage remain separate gates.

## Implementation sequence
- Review database lifecycle and locking; choose exact guard schema and migration semantics, including legacy databases and restored snapshots.
- Implement shared intent wrapper; route all five clock-consuming APIs through it without widening execution authority.
- Replace the current limitation-demonstration regression with denial-after-failure acceptance tests.
- Inject failure before intent commit, after intent commit, after sampling, during audit, before final commit and after commit before return. Test real process termination, restart, concurrent callers across API types, pending intent persistence, rollback, malformed guard, migration and stopped backup restore. Verify no payload or eligibility on ambiguous outcome.
- Require named tests in all four Python CI lanes and inspect actual logs. Real power-loss and target-host storage qualification remain open.

No real media, provider calls, paid services, account access or publication in this scope.
