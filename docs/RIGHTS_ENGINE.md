# YTM-003C — Deterministic synthetic rights lifecycle
2026-12-23 | Local offline evidence only | OFF

## Implementation
rights.py exposes FixtureClaim, fixture_evidence, append_fixture_revision
and evaluate. Every operation is restricted to a dedicated synthetic harness
and a recording registration key prefixed synthetic:. No real-account or
real-media operations. Fixture evidence is bounded canonical bytes supplied
through a mapping; it binds the exact recording, source digest, revision,
lineage, action bits, destination, reviewer/actor references, validity and
policy. The evaluation compares both canonical content and persisted digest.
Missing, altered, incorrectly scoped or unavailable fixture evidence denies.
The fixture attestation is generated for tests and cannot authenticate a
human, establish copyright coverage or prove real-world permission. Protected
real evidence adapter and authenticated reviewer remain unimplemented.

Revision append is serialized using BEGIN IMMEDIATE with expected-revision
compare-and-swap; stale writes and reused evidence references deny. Successful
insert and audit event remain atomic. New grant after revoke requires a new
lineage and new evidence reference; future real review must prove independently
that renewed permission is genuine. Stop blocks grants but permits explicit
revocation. Evaluation always uses newest revision; no fallback. Rights scope
bits are independent, and channel-bound operations need the exact grant's
channel. Invalid input, missing harness/recording, malformed evidence, stale
policy/revision, wrong actions/channel, expired or future bounds, revoked grant,
database/schema failure and emergency stop return fixed-code denial.

Migration 7 adds a singleton rights_clock high-water mark and guards against
deletion or backward updates. Each valid time observation in evaluation is
persisted in the same serialized snapshot, even on a denial. A backward time
relative to the last observed timestamp denies; expiration is exclusive.
Injected milliseconds are fixture-only. This is not a trusted system clock:
forward jumps can cause temporary denial, and a restored old DB can restore
old observations. Host clock/backup qualification and protected production
clock source remain future gates. Resolver/clock callbacks are trusted local
fixture dependencies; no remote resolution, evidence filesystem access or
untrusted callback execution boundary is implemented.

RightsVerdict.eligible is fixture eligibility only; execution_authorized is
always False, not a reusable authorization. No worker dispatch, media read,
OAuth, remote mutation or paid call is performed. No actual admission integration
or persistent denied-attempt audit is yet provided; those remain 003E. Existing
synthetic worker and OFF-only runtime remain unchanged.

## Evidence
All 56 repository blobs at fd8ac356 matched before change; existing 106 tests
passed. Added 15 test methods: valid/missing/unknown fixture, half-open expiry,
persisted rollback after expiry, invalid clock, action/channel scope, invalid
inputs, missing/corrupt/unavailable evidence, no fallback, revoke/new lineage,
stop, current-policy binding, concurrent CAS/evidence reuse, ordinary database
denial, missing/schema-drift database denial, and v6->v7 upgrade/rollback.
Initial new test failed due to an unqualified exception class name; corrected
and reran both gates.

- Python 3.12.16 / SQLite 3.55.0 full offline gate: 121 tests, static policy,
  wheel build, isolated install, pip check and CLI smoke passed.
- Python 3.13.5 / SQLite 3.46.1 source-only gate: 121 tests and static policy
  passed; package not run.
- [3.12 report](evidence/YTM-003C-python312.json)
- [3.13 report](evidence/YTM-003C-python313.json)

Hosted 003B run 51287761989 reported all four jobs failed with empty step
lists; a 3.12 job log retrieval returned 404 BlobNotFound. Cause unverified;
cannot claim hosted qualification or attribute failure to source code. Hosted
verification of this revision is pending. No production release gates closed.

Next: 003D bounded completed-file intake and verified content-addressed
storage in isolated test roots.
