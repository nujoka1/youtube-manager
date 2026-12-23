# YTM-003B — Immutable rights and intake schema
2026-12-23 | Offline development only

Migration 6 adds source_blob, recording, rights_revision, intake_event and
rights_event with immutable rows, foreign keys and registration/revision event
triggers. No rights or intake application API is enabled. Existing OFF-only
governance and synthetic worker allowlist remain unchanged.

## Physical design decisions
- SHA-256 storage key is lowercase hex; positive integer byte count and
  digest-derived relative storage reference sha256/<digest> are mandatory.
  Database metadata is not evidence that bytes exist or match.
- Distinct recording identities can reference the same digest; registration
  keys are unique. Provenance, actor, correlation, evidence and reviewer
  references are bounded ASCII identifiers, not authenticated identities.
- Rights use a six-bit independent action mask (retain=1, transcribe=2,
  derive=4, private upload=8, public distribution=16, monetize=32).
  Unknown bits, zero-action grants and malformed channel bindings reject.
  Destination is required for channel-bound actions and absent otherwise.
  Channel syntax validation is not OAuth identity verification.
- Validity is bounded UTC Unix integer milliseconds, half-open by the
  proposed evaluator; schema enforces start < expiry but does not evaluate
  current time or evidence. Revocations carry zero actions and no validity
  or destination. Evidence references and hashes are mandatory.
- Monotonic per-recording revision and lineage sequence. First revision must
  grant; revoke terminates its lineage; subsequent grant must use next
  lineage. The evaluator must use latest revision only, require fresh review
  evidence for renewed authorization, and deny stale policy/revision.
- Successful recording/revision insert creates its event in the same SQL
  statement/transaction. Events are append-only and unique per subject
  revision. Denial events, evidence verification, loss recovery and
  authorization bindings are future work, not provided by schema.
- All required tables, indexes and triggers are validated by the existing
  shipped-schema reference check. v5->v6 checks existing foreign keys,
  aborts transaction on failure, and preserves policy, stop and jobs.
  Trusted local OS account and database writes remain assumptions; SQL
  triggers are not protection from an adversarial database owner.

## Executed evidence
Baseline at 491dcfc: 95 tests passed; all 51 repository blobs matched before
changes (five updated docs refreshed first). Local scratch Linux:
- Python 3.12.16 / SQLite 3.55.0: full offline gate passed, 106 tests,
  static policy, wheel build, isolated install, pip check, CLI smoke.
- Python 3.13.5 / SQLite 3.46.1: source-only gate passed, 106 tests;
  packaging was not run on this lane.
- 11 new test methods exercise fresh/repeated initialization, v5 preservation,
  failed migration rollback, required-trigger tampering, digest/ref and FK
  checks, shared bytes/distinct recording, grant shape and channel syntax,
  sequencing/revocation, immutable UPDATE/DELETE/REPLACE, atomic audit rollback,
  and rejection of preexisting foreign-key violations.

Reports: [3.12](evidence/YTM-003B-python312.json),
[3.13](evidence/YTM-003B-python313.json). Hosted verification pending.
One initial new test failed because its snapshot query incorrectly assumed the
policy table has an id column; corrected ordering and reran both local gates.
No real media/filesystem intake, evidence authenticity, authorization decisions,
OAuth, target host, remote mutations or production gates qualified.
Next: YTM-003C, offline deterministic rights lifecycle and behavior tests.
