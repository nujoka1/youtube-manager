# YouTube Manager — Master Engineering Plan
Version 0.1 | 2026-12-22 | Living specification

## Mission
Build an autonomous AI content operations platform. The owner supplies authorized source recordings; the system discovers, produces, verifies, schedules and ultimately publishes derivative content without routine human intervention. Sermons are the first supported workflow. Autonomous public publishing is a target, not an enabled capability.

## Source design and decisions
Claude's 22 December 2026 design proposes a local Python/SQLite/faster-whisper/FFmpeg/Streamlit pipeline, ministry permissions, contextual review, manual publishing and a four-week pilot. Retain these foundations while replacing permanent per-clip approval with policy-governed autonomy after validation. Preserve the original document separately.
Use a modular monolith, persistent job state and provider adapters; defer distributed services, PostgreSQL, React, MCP and browser extensions until justified. AI proposes content; deterministic software enforces permissions, state transitions and publication limits. No AI component may override compliance or change its own safety policy.

## Operating policy
Provisional owner settings: maximum five Shorts/day and two long-form videos/week (37 total/week), preferred Shorts duration 30–90 seconds, captions and thumbnails enabled, analytics optimization enabled, automatic comment responses disabled. Initial mode supervised; target autonomous. Limits are ceilings, never quotas. No suitable clip means no publication.
Rights must cover the recording, derivative works, distribution and monetization where applicable, including third-party audio. Preserve source attribution and links. No generated preacher voice, face or words. Context review must detect omitted qualifications, irony and quotations. Approval binds to immutable content revision; edits invalidate it. Recheck rights before export and publication. Withdrawn rights block new work and flag existing publications for owner action.
Treat transcripts and comments as untrusted data. Keep secrets and source media out of Git. Provide emergency stop, audit trail, bounded retries, quarantine and manual recovery.

## Architecture and workflow
Authorized source intake -> hash and rights verification -> persistent job -> timestamped ASR -> semantic segmentation -> candidate discovery -> context and caption validation -> FFmpeg render/reframe -> metadata and branding -> independent quality gate -> schedule -> authorized YouTube API publication -> analytics feedback.
Use local watched folder first; support Drive/object storage later. Private YouTube upload detection is a desired workflow, but the Data API does not provide general source-video download. Retain original media separately and associate YouTube IDs. Validate API scopes, quota, audit and public-upload eligibility before enabling publication.
SQLite stores permissions, recordings, transcript revisions, candidates, render artifacts, jobs, approvals, publication intents, remote IDs, metrics and events. Store source hashes, model/prompt versions and artifact hashes. Jobs use leases, checkpoints, bounded retry and idempotency; ambiguous upload outcomes require reconciliation rather than blind retry. Separate publishing credentials and enforce fail-closed policy.

## Roadmap and acceptance gates
| Ticket | Deliverable | Depends on | Acceptance |
|---|---|---|---|
| YTM-000 | Repository and governance | — | Plan, original reference, ignore rules and ticket register committed |
| YTM-001 | Requirements and architecture | 000 | Owner confirms scope, hardware, languages, rights and operating limits |
| YTM-002 | Persistent orchestration | 001 | Crash/restart tests preserve state and prevent duplicate work |
| YTM-003 | Rights and intake | 002 | Missing/expired/revoked rights rejected; source hashes verified |
| YTM-004 | Transcription | 003 | Timestamp and language-specific quality evaluated on authorized recordings |
| YTM-005 | Clip intelligence | 004 | Candidates grounded in source; misleading clips rejected; zero output allowed |
| YTM-006 | Media production | 005 | Rendered clips pass audio/video/caption checks and manual crop review |
| YTM-007 | Metadata and branding | 006 | Accurate attribution, titles and scripture references validated |
| YTM-008 | Independent quality gate | 007 | Invalid rights, stale approval, misleading context and corrupt output blocked |
| YTM-009 | OAuth and private upload | 008 | Least privilege, token recovery, quota handling and duplicate prevention tested |
| YTM-010 | Scheduling and supervised publication | 009 | Limits, time zones, approval and emergency stop tested; public API eligibility verified |
| YTM-011 | Analytics | 010 | Metrics reconciled against YouTube Studio; unavailable metrics identified |
| YTM-012 | Pilot and autonomy qualification | 011 | Three authorized sermons and at least ten suitable reviewed clips where available; four-week supervised pilot; thresholds agreed and met |
| YTM-013 | Autonomous publishing | 012 | Explicit owner enablement, compliance clearance, fail-closed and recovery tests pass |
| YTM-014 | Adaptive optimization | 013 | Controlled experiments; no autonomous safety-policy changes |
| YTM-015 | Dashboard and integrations | 012 | Add only validated workflow improvements; MCP/extension optional |
| YTM-016 | Production operations | 013 | Backup/restore, security, monitoring, incident response and rollback validated |

## Testing and risks
Unit, integration and acceptance tests; mocked API failures; synthetic media fixtures; crash injection; permission revocation; stale approval; prompt injection; duplicate publication; quota exhaustion; token expiry; backup restore. No production release without evidence. Track transcription error, caption timing, context review outcomes, render failure, time per clip, manual effort and duplicate uploads. Define thresholds before pilot. Copyright authorization is distinct from monetization eligibility; reused-content policy and current API restrictions require verification. Hardware throughput and language support remain unverified.

## Progress log
2026-12-22: Owner created private nujoka1/youtube-manager, cloned main and confirmed clean working tree. GitHub metadata independently confirms private visibility and push access. Product objective revised from assisted sermon production to autonomous content operations. This plan records proposed architecture; no implementation or YouTube connection verified. YTM-000 in progress. Next: preserve original reference and establish repository hygiene, then YTM-001.

2026-12-22: Owner's limited hardware-independent development exception recorded in OWNER_CONFIGURATION.md. YTM-002A/002B implemented and tested locally (17 combined unit/integration tests; Python 3.12.16, SQLite 3.55.0). The SQLite foundation only accepts OFF mode, retains policy revision and emergency-stop state across reopen, and exposes no processing, paid calls or publishing. See FOUNDATION_DATABASE.md for evidence and limits. YTM-000/001 remain open; YTM-002 acceptance remains pending. Next: 002C durable job queue.

2026-12-22: YTM-002C implemented SQLite schema v2 and inert durable job registration, bounded reads, duplicate-key conflict rejection and cancellation. All 35 combined tests passed locally; governance remains OFF. See PERSISTENT_QUEUE.md. Worker execution, leases, dependencies, recovery, CI and independent acceptance remain pending. Next: 002D.

2026-12-22: YTM-002D implemented schema v3, acyclic dependency registration and a dedicated synthetic-only worker. 51 combined tests passed locally. Real processing remains OFF; no actual lease/retry/recovery qualification. See SYNTHETIC_WORKER.md. Next: 002E.

2026-12-22: YTM-002E implemented schema v4, isolated synthetic lease expiry, explicit heartbeat, retries, claim fencing and dependency failure propagation. 66 combined tests passed locally, including actual subprocess termination and recovery. No real worker or external side effects. See LEASE_RECOVERY.md. Next: 002F logging and audit.

2026-12-22: YTM-002F implemented schema v5 transactional job audit, structured redacted diagnostics and read-only operational summaries. 81 combined tests passed locally. See AUDIT_OBSERVABILITY.md. No real processing or publication enabled; next 002G automated testing and CI.

2026-12-22: YTM-002G added an automated offline gate and Python 3.11–3.14 CI matrix. Local Python 3.12 full gate passed, Python 3.13 source-only gate passed (87 tests each). Hosted CI run 51169616495 verified successful on all four supported matrix lanes (87 tests per lane and full package gates); see CI_VALIDATION.md. Next: 002H.

2026-12-22: YTM-002H fresh-copy acceptance (bbda680, 44 git blob hashes matched) reproduced an audit schema deficiency and implemented fail-closed required schema verification. 95 tests passed locally; hosted remediation verification pending. See FOUNDATION_ACCEPTANCE.md. No production gate closed.

2026-12-22: Hosted run 51170763850 confirmed the YTM-002H remediation at a597453 (95 tests and full package gates per lane, four successful lanes). YTM-002 accepted for hardware-independent offline development only. YTM-000/001 and all production gates remain open; next YTM-003 rights and intake offline development under the recorded exception.

2026-12-22: Owner prefers testing with an actual YouTube account/channel rather than a simulated account. The exact channel and authorization are not yet confirmed. Keep deterministic synthetic regression/CI tests; stage live account testing as owner-authorized, least-privilege read-only checks first, then explicitly approved private uploads of rights-cleared test media only after applicable gates. No public publishing, edits/deletions of existing content, paid API calls or credentials sharing are authorized by this preference. Application remains OFF until the relevant controls and explicit authorizations are in place.

2026-12-23: Owner supplied the intended live-test channel URL: https://www.youtube.com/channel/UCyEKDvEUls7yhgG8sJnLJUQ (channel ID `UCyEKDvEUls7yhgG8sJnLJUQ`). This identifies the intended destination only; public display name, ownership, authenticated access and content rights have not been verified. Proposed acceptance requirement: the read-only OAuth verification must return this exact channel ID before any channel-bound operation can be considered; mismatch, missing identity or ambiguous identity must deny progression. No OAuth session, upload, remote account change, or publishing performed; application remains OFF.

2026-12-23: YTM-003A rights and intake architecture recorded in RIGHTS_INTAKE_ARCHITECTURE.md; defines explicit recording-level, evidence-bound permissions; immutable rights revisions; fail-closed local intake, content-addressed storage and recovery; OFF mode and no real-account actions preserved. Design only, no code or tests executed. Next: 003B schema and migration.

2026-12-23: YTM-003B implemented immutable SQLite schema v6 for source, recording, rights revisions and transactional success audit; 106 tests passed on Python 3.12 (full offline gate) and 3.13 (source-only). See RIGHTS_SCHEMA.md. Hosted verification pending; no rights evaluator, actual media, OAuth or real execution. Next: 003C.

2026-12-23: YTM-003C implemented fixture-only deterministic rights lifecycle and evaluator, schema v7 persisted clock guard, canonical synthetic evidence binding, latest-revision CAS and fail-closed scope/time/policy/stop decisions. 121 tests passed (3.12 full gate, 3.13 source-only). Hosted 003B run 51287761989 failed all four jobs with empty steps and unavailable 3.12 log; cause unverified; hosted qualification remains open. See RIGHTS_ENGINE.md. No real evidence, account or media operation. Next: 003D.

2026-12-23: YTM-003D implemented isolated completed-file intake, protected descriptor-based file handling, bounded SHA-256 streaming, atomic no-clobber storage and recovery inventory; 140 tests passed (3.12 full gate, 3.13 source-only), including actual subprocess crash/replay. Previous hosted run 51288443885 again failed four jobs with empty runner/step metadata and missing logs; cause unverified. See MEDIA_INTAKE.md. No DB admission, real media or account operations. Next: 003E.

2026-12-23: YTM-003E integrated verified fixture storage, current rights evaluation and atomic inert admission (schema v8), immutable bindings, deterministic replay, dependency rechecks and fixed-code audit. 160 tests passed (3.12 full gate, 3.13 source-only), including rollback, concurrent CAS/revocation and worker isolation. Previous hosted 003D run 51289301858 again failed four jobs with empty steps and runners; cause unverified. See FIXTURE_ADMISSION.md. No execution or account operations. Next: 003F independent acceptance/hosted CI blocker.

2026-12-23: YTM-003F fresh snapshot (72 matched blobs) reproduced 160-test baseline and found a critical fixture clock rollback gap when decision audit failed. Remediated using savepoints; 164 tests passed (3.12 full gate, 3.13 source-only), including actual subprocess death and stopped backup restore. Minimum gate raised to 164. Hosted run 51291715246 failed all four jobs before steps, no runners/artifacts; active workflow byte-identical to last passing run, annotation inaccessible, cause unverified. Local acceptance PASS; full YTM-003 remains OPEN pending owner CI diagnostic and four hosted lanes. See RIGHTS_INTAKE_ACCEPTANCE.md. Production NO-GO.

2026-12-23: Authenticated GitHub account diagnostic confirmed YTM-003F compute/budget blocker; repeat local 164-test gates passed (3.12 full, 3.13 partial). Full YTM-003 remains OPEN. Owner subsequently explicitly authorized limited YTM-004 fixture-only architecture and deterministic contract/validation tests; see OWNER_CONFIGURATION.md. YTM-004A documented [transcription architecture and evidence contract](TRANSCRIPTION_ARCHITECTURE.md). Design only, no runtime or test execution in 004A. Next: 004B fixture-only contract; no real ASR/model download or account actions, and no waiver of hosted or target-host qualification. Production NO-GO.

2026-12-25: YTM-003F hosted offline qualification restored after owner temporarily made repository public. Run 51298197653 completed all four Python lanes at 6c78376bc793d6a0d48cc93390c8796a76fb83d1; 164 tests per lane and full offline gates passed. See RIGHTS_INTAKE_ACCEPTANCE.md and ENGINEERING_TICKETS.md. YTM-003 accepted for fixture-only development; real-world qualification remains open. Full history security audit incomplete. YTM-004B expected transcription.py and test_transcription.py paths absent on main; implementation not accepted. Next implement deterministic fixture contract and tests, then full hosted validation. No real ASR, paid calls, account operations or publishing. Production NO-GO.

2026-12-25: YTM-004B fixture contract accepted on PR #1, pending merge. Qualified runtime e78f215493c928ff8f1b91234456030ad9999cea; hosted run 51848053520 passed 194 tests per lane, 28 mandatory transcription tests. See TRANSCRIPTION_ACCEPTANCE.md and ENGINEERING_LOG.md. YTM-004C persistence requires separate scope approval. No real ASR, media access, paid calls, account operations or publishing. Production NO-GO.

2026-12-25 — YTM-004B closure: PR #1 merged at a6e3ec1ea9fa7cda519ba7b72e90746f2a0d323a. Comparison with accepted PR head 50f828d569ee596d49a6cc11b53f8e11f96ff000 returned zero file differences. Main push run 51848484138 passed 194 tests including 28 mandatory transcription tests per lane on Python 3.11–3.14; logs confirm common source SHA-256 2617282fa5c5dc69dc997620861506ba8f59f39bce204ecae8efcbd15d283ef4 and exact merge revision. Post-merge ZIP bytes not independently inspected. Fixture contract accepted and integrated; 004C separate scope approval pending. Production NO-GO.
