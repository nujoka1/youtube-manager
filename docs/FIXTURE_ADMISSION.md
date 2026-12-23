# YTM-003E — Atomic fixture admission integration
2026-12-23 | Offline integration only | OFF

## Implementation
Migration 8 introduces immutable fixture_store and admission_binding plus
append-only admission_event with fixed reason codes. Prior migrations,
policy, job audit, stop latch and synthetic handler registry are preserved.
No real handler is installed. Generic enqueue reserves fixture.admission
kind and key prefix; dedicated admission inserts only inert queued jobs,
which synthetic_worker will not claim. execution_authorized is always False.

register_fixture_recording independently rehashes the object under the
fixture root lock, then registers source_blob and recording in a serialized
SQLite transaction. The first registration binds the synthetic database to
the private SHA-256 directory device/inode (no absolute path in database).
Same registration key with identical immutable metadata replays; a changed
identity conflicts. Distinct recording provenance can share verified bytes.
Successful intake event and decision audit are atomic with recording
registration. This does not grant rights. Only local synthetic originals
can be registered. The actual bytes must already be published to fixture
storage by 003D; registration never copies them or deletes orphans.

admit_fixture uses root lock then BEGIN IMMEDIATE. Reuses the same internal
rights evaluator as 003C, so policy, latest revision, destination, actions,
time high-water and evidence checks share the admission transaction.
Rehashes the registered bytes before binding. Admission key is deterministic
from recording, exact source digest and size, rights revision, policy
revision, action mask, destination, and sorted prerequisite IDs. Queue row,
dependencies, binding, job event and decision event commit together or none.
All reachable prerequisite jobs must be valid, queued fixture bindings with
same source/recording/revision/policy; maximum 64 direct dependencies per job,
256 reachable jobs and 16384 pending edges. No dependency implies execution
or operational ordering for a real handler.

Exact repeated admission re-evaluates rights, storage, dependencies and
state before returning a previous queued job. Changed logical scope forms a
distinct key. Revocation does not retroactively delete an inert queue row;
recheck_fixture_admission uses its stored binding and current policy/evidence,
revalidates source and dependency graph, and denies stale, revoked, missing,
corrupt or inactive intents. No reusable authorization token is produced.
Revocation and admission writers serialize on SQLite. A grant valid at
commit can be revoked immediately afterward; any future handler needs an
independent pre-execution fence/check, not a cached eligible verdict.

Known fixture denials persist bounded reason codes, not filenames, evidence
bytes, filesystem paths or exception text. If an operation rolls back, a
separate best-effort denial event is attempted; if DB/schema/harness or audit
is unavailable the result denies and audit_persisted is false. Rolled-back
transactions do not persist clock observations; a production clock and
recovery policy must address this. Registration errors are fixed codes,
without claiming a persisted denial. Readiness and admission are distinct
from execution, and no real-media worker or OAuth capability is enabled.

## Boundaries
Single-host private roots, cooperative filesystem lock, trusted local
OS/SQLite writer and synthetic clock/evidence mapping are assumptions.
Device/inode binding guards accidental root substitution, not filesystem
identity across restore or hostile same-UID manipulation. There is no
atomic filesystem+SQLite transaction: orphaned verified objects are retained,
and missing registered bytes block admission. No automatic orphan deletion,
real source rights review, real queue dispatch, publication or processing.
No actual-account access or host/production qualification.

## Executed evidence
All 66 repository blobs at f5bbfa5 matched before implementation, with
140 baseline tests passing. Added 20 test methods covering registration
replay/conflicts, shared bytes with independent recording rights, missing
rights, atomic admission/replay/recheck, action/channel/time/evidence denial,
OFF and worker isolation, reserved namespace/unbound checks, revoke/replay,
concurrent revoke ordering, stale/corrupt/missing media, alternate root,
registration and admission rollback, audit unavailability, dependency and
transitive cancellation, five concurrent identical admissions, emergency
stop, ordinary/schema-tampered DB, immutable bindings/events, and v7->v8
migration/rollback preserving stop.
- Python 3.12.16 / SQLite 3.55.0: full offline gate passed, 160 tests, static
  policy, wheel, isolated install, pip check, installed CLI smoke.
- Python 3.13.5 / SQLite 3.46.1: source-only gate passed, 160 tests; package
  not run.
- [Python 3.12 evidence](evidence/YTM-003E-python312.json)
- [Python 3.13 evidence](evidence/YTM-003E-python313.json)

Previous hosted run 51289301858 (003D) again reported all four jobs failed,
zero steps and empty runner names. Cause remains unverified. Hosted 003E
not yet verified. Independent acceptance YTM-003F must explicitly investigate
the repeated hosted blocker rather than accept local results as CI.
Production NO-GO.

## 003F remediation
Recoverable admission/recheck audit failures no longer roll back the clock observation when the outer transaction can commit; see [independent acceptance](RIGHTS_INTAKE_ACCEPTANCE.md). The prior rollback-clock limitation above remains applicable to whole-transaction failures or crash before commit.
