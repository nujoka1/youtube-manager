# YTM-004C — Fixture transcript persistence

2026-12-25. Owner replied continue to explicit fixture-only scope authorization after 004B closure. Baseline schema 8; qualified runtime a6e3ec1ea9fa7cda519ba7b72e90746f2a0d323a. No real media, ASR, model downloads, paid APIs, account operations or publication.

## Proposed design
Prefer bounded inline canonical payload in SQLite for this fixture stage (2 MiB contract cap), with SHA-256 content identity and immutable revision metadata. This avoids cross-filesystem transaction ambiguity during fixture qualification; external content-addressed storage remains a future design decision. Do not store payloads in the job table. Revalidate canonical bytes and trusted admission binding inside the existing transaction boundary; do not treat a validated dataclass as authorization. Reuse existing rights, clock, policy, stop and audit logic. Admission rows remain inert; do not broaden worker allowlists or invent leases. Actual worker lease fencing must be designed before operational promotion. Same request and bytes replay idempotently; differing bytes conflict, never overwrite. Read integrity checks fail closed. Bound aggregate storage before real deployment.

## Sequence and acceptance
1. Review complete schema migration and admission transaction internals; specify immutable schema and trusted binding invariants.
2. Implement schema migration with drift and rollback tests.
3. Implement fixture-only registration and replay with atomic audit and current rights/source/policy checks; no execution authority.
4. Test invalid bindings, stop/revocation, clock rollback, corrupt payload, concurrent replay/conflict, transaction failure and restart. Explicitly distinguish fixture admission from future lease-bound promotion.
5. Run full offline matrix and record exact evidence, review and merge.

No production authorization. Design proposal only; no runtime changes in this checkpoint.
