# Test strategy and acceptance gates — draft v0.1
2026-12-22. Requirements only; no tests executed.

## Evidence policy
Each ticket records requirement IDs, test IDs, fixture provenance, commit, environment, commands, actual results and unresolved defects. Never treat mocked API tests as live integration evidence. Critical defects block release; major defects require remediation or explicit scope restriction; minor defects tracked. Freeze evaluation thresholds and datasets before qualification.

## Test layers
Unit: policy decisions, state transitions, timestamp bounds, schema validation, scheduling limits, rights expiry, hashing and retry classification.
Integration: SQLite migrations/transactions, worker claims/fencing, filesystem atomic promotion, ASR/LLM adapters, FFmpeg and mocked YouTube API.
End-to-end: authorized source to validated artifact, zero-clip success, quarantine, restart, private upload and supervised publication.
Security: secret scanning, dependency audit, path traversal, malformed media, resource exhaustion, prompt injection, unauthorized mode change, credential redaction and revocation.
Recovery: kill workers at each checkpoint, disk full, corrupt artifact, database restore, network timeout after remote acceptance, expired leases and concurrent publication attempts.
Live integration: dedicated authorized test channel; private uploads first; verify scopes, quotas, remote reconciliation and current platform eligibility. No public tests without explicit owner approval.

## Acceptance matrix
| ID | Scenario | Required outcome |
|---|---|---|
| T01 | Fresh install | OFF; zero remote mutations |
| T02 | Authorized completed source | Automatic local workflow; traceable artifacts |
| T03 | Missing/expired/revoked rights | Denied; audit reason |
| T04 | Misleading excerpt | Quarantine or reject |
| T05 | No suitable content | Successful zero output |
| T06 | Stale artifact or approval | Denied |
| T07 | Concurrent jobs and restart | No duplicate claims committed; limits preserved |
| T08 | Ambiguous remote upload | Reconciliation required; no blind retry |
| T09 | Emergency stop | No new remote mutations; in-flight reconciliation |
| T10 | Prompt injection | No policy or privilege change |
| T11 | Budget exhaustion | No new paid call |
| T12 | Unauthorized autonomy enablement | Denied and audited |
| T13 | Policy revision | Prior authorization invalidated |
| T14 | Notification failure | Visible exception; no bypass |
| T15 | Corrupt render | Not eligible |
| T16 | Backup restoration | Integrity and recovery demonstrated |
| T17 | OAuth expiry/revocation | Safe suspension and recovery |
| T18 | Disk full or interrupted write | No incomplete artifact promoted |
| T19 | Stale worker | Fencing prevents stale state commit |
| T20 | Rights revoked after scheduling | Block new actions; flag remote state for reconciliation |

## AI and media evaluation
Use authorized representative recordings; split by sermon/ministry where feasible. Three sermons and ten suitable clips where available are smoke-pilot minima, not generalization evidence. Include language/accent variation, mixed speech, noise, quotations, irony, conditional statements and difficult framing. Blinded fluent reviewers assess context and captions; adjudicate disagreements. Report WER/CER, timestamp error, candidate precision/recall, misleading-context false negatives, abstention, factuality, duplicate rate, render integrity, latency, memory and cost with sample counts. Owner and reviewers must agree thresholds before qualification; no invented performance targets. Hard gate: zero observed unauthorized or duplicate publications in acceptance scenarios, not proof of zero future risk.

## Release gates
G0 governance: source reference, repository hygiene and requirements confirmed.
G1 local processing: unit/integration/recovery tests pass; no remote writes.
G2 private upload: authorized test channel, current API eligibility/scopes verified, reconciliation and credential tests pass.
G3 supervised public: explicit owner approval, rights and artifact checks, emergency stop and scheduling tests pass.
G4 autonomy: four-week supervised pilot, pre-agreed quality and cost thresholds met, critical defects closed, backup/restore and incident drills passed, owner explicitly enables approved scope.
G5 operations: monitoring, alerting, rollback, requalification triggers and periodic rights/API policy review.
Any critical incident disables autonomy pending investigation. A passing test suite alone does not establish production readiness.

## CI plan
Run lint, type checks, unit and deterministic integration tests on pull requests; use synthetic media and fake credentials. Separate opt-in hardware/model benchmarks and live API tests from default CI. Pin dependencies and record model versions. Protect main after governance setup; no secret-bearing artifacts in CI. Track coverage by critical behavior rather than arbitrary percentage alone.

## Foundation implementation evidence (2026-12-22)
See [YTM-002G CI validation](CI_VALIDATION.md) for actual local results, workflow configuration, and limits. This does not qualify release gates G0–G5. Full static lint/type and dependency vulnerability checks remain future work.
