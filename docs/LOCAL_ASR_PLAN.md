# YTM-004D local ASR integration
Owner authorization: 2026-12-26, commit 64732a0. No paid APIs, account operations or publication.
Baseline: main merge 60e9a2a, run 51865761640, 242 tests per lane.
## Sequence
- D.1: isolated architecture and dependency qualification.
- D.2: bounded adapter contract and deterministic fake-engine tests.
- D.3: pinned optional faster-whisper/CTranslate2/PyAV environment and model manifest, offline inference only; downloads separate from inference.
- D.4: controlled decode and inference in isolated process; resource limits, timeout, cancellation, output bounds and failure quarantine.
- D.5: authorized audio pilot on target Ubuntu host; measure real-time factor, peak RSS, disk and quality against human references.
- D.6: independent integration acceptance; no publishing authority.
## Boundaries
Keep existing synthetic worker and fixture transcript schema inert. Do not relabel real audio as synthetic or allow real results through fixture APIs. Separate real-media admission and artifact contract must be reviewed before processing authorized recordings. Bind source hash, size, rights and policy revisions, engine/model/config identity, and source-relative timestamps. Recheck rights and emergency stop before artifact promotion; no stale approval reuse. Clock continuity and stale-backup recovery remain operational blockers.
## Initial engineering defaults (provisional)
CPU-first, int8 candidate, small English model candidate; compare quality and resource use before selection. One worker; no implicit downloads, remote model code, network inference, or automatic fallback. Model files verified against a pinned manifest and license reviewed. Exact package versions and host limits require evidence. Reject unsupported/mixed language and unresolved timing as uncertain rather than inventing coverage or confidence.
## Acceptance
Existing offline suite remains mandatory. Add deterministic adapter tests for malformed results, timeout, missing/corrupt model, resource exhaustion, cancellation and source mutation. Separate optional real-engine tests from dependency-free CI. Human reference evaluation includes WER, missed/hallucinated speech, timing errors and condition-specific failures; thresholds agreed before qualification. No real model or audio tested at this checkpoint.
