# YTM-004D.2: inert local ASR candidate contract

The new module is separate from the fixture contract and has no engine invocation,
I/O, account access, database promotion or execution authority. Its result is an
untrusted candidate, never evidence of provenance or qualification. Deterministic
fake responses exercise the boundary; failure tags do not implement timeout,
cancellation, resource enforcement or actual source rehashing.

The request binds recording, source digest and byte size, duration, rights and
policy revisions, engine/adapter identity, model manifest digest, configuration
digest, English-only policy and source-relative timing. The current maximum
request duration is ten minutes and maximum source size is 128 MiB. These are
provisional pilot limits, not target-host capacity findings. Bounded segments
may have gaps; uncovered time is unknown, not silence. Empty results are
classified uncertain. Failure responses carry no transcript. No confidence or
complete coverage is asserted. The receiver must independently verify source
bytes, trusted rights/policy state, engine/model provenance and emergency stop
before any future promotion. No fixture API is modified.

## Evidence and limits

Local Python 3.12.16 source-only validation: 259 tests passed; static policy
passed; 16 mandatory local ASR tests plus a gate self-test. Packaging, hosted
matrix, independent review and real-engine evaluation remain pending. The
operational clock/stale-backup and physical durability blockers remain open.
No model downloaded, recording processed, paid API called or account modified.
