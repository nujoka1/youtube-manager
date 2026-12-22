# YTM-002B — Configuration and SQLite foundation
2026-12-22. Hardware-independent development only.

Historical YTM-002B evidence: current schema advances to version 2 in [YTM-002C](PERSISTENT_QUEUE.md).

## Local development
From the repository root, use a private, owner-controlled directory:
```bash
umask 077
mkdir -p data
PYTHONPATH=src python -m youtube_manager.cli init-db --db data/manager.sqlite
PYTHONPATH=src python -m youtube_manager.cli status --db data/manager.sqlite
# This permanently latches stop for this version; use a disposable test database.
PYTHONPATH=src python -m youtube_manager.cli emergency-stop --db data/manager.sqlite
PYTHONPATH=src python -m unittest discover -s tests -v
```
No parent directory is generated automatically. Only explicit init creates the database.
A missing or unsupported database returns a nonzero status with all capabilities disabled.
The original status command without a database remains an offline diagnostic, not a health check.

## Schema and guarantees
- SQLite application ID and schema version identify the database.
- Migration 1 creates policy revisions, singleton runtime state and minimal governance events in one transaction. Reopening never resets existing state.
- Foreign keys are enabled per connection; write transactions use BEGIN IMMEDIATE with a bounded busy timeout and FULL synchronous setting.
- Policy revision 1 records English, provisional ceilings 5 Shorts/day and 2 long videos/week, and explicitly unset timezone and budget. It conveys no publishing permission.
- The five documented modes are represented, but only OFF is accepted at runtime. No mode elevation, policy edits, stop reset, paid calls, processing or publishing are implemented.
- Stop latching and its event are atomic and repeat requests are idempotent. If persistence fails the command fails; a successful stop is never claimed without a commit. Every capability remains disabled in this version.
- Database access assumes a trusted local OS account/private directory. SQL triggers guard normal revision updates/deletions, not malicious database writers; no authenticated owner identity, tamper-resistant audit log or external execution fence exists yet. Full audit and authentication remain subsequent work.
- Future migrations, database backups, corruption recovery, disk failure, and target-host tests are not yet qualified. No production gate closes.

## Development evidence
Python 3.12.16, SQLite 3.55.0, scratch Linux execution:
`PYTHONPATH=src python -m unittest discover -s tests -v`: 17 tests passed (2 existing, 15 new).
`PYTHONPATH=src python -m compileall -q src tests`: passed.
Tests exercise initialization, repeat and concurrent initialization/stop, persistence,
migration rollback, journal failure rollback, unknown schema, foreign DB, invalid
configuration, missing state, immutable revision checks and CLI denial.
These are local synthetic tests, not CI, production host or remote API evidence.
