# System architecture — draft v0.1
2026-12-22. Design only; implementation gated on YTM-000/001 acceptance.

## Architecture
A local-first modular Python monolith with SQLite, immutable media artifacts, FFmpeg workers and provider-neutral ASR/LLM adapters. Separate process for publishing with restricted credentials; independent deterministic policy gate. Streamlit or CLI for initial owner controls; API/dashboard/MCP later. No distributed infrastructure until measured need.

## Module boundaries
- intake: completed-file detection, source hash, immutable copy, rights association; no download from arbitrary YouTube URLs.
- rights: recording-level authorization, expiry, revocation and permitted operations.
- orchestration: durable jobs, leases, fencing tokens, bounded retries, dependencies and recovery.
- transcription: timestamped ASR, language, confidence signals and revisioned transcript.
- intelligence: semantic segmentation and structured candidate proposals; no credentials or publication authority.
- editorial: source-grounded context, caption corrections, independent assessment and quarantine.
- media: sandboxed FFmpeg execution, crop, captions, audio, artifact hashes and technical validation.
- metadata: source-grounded title, description, attribution and branding.
- policy: deterministic rights, artifact revision, limits, quality evidence, owner mode and emergency-stop checks.
- publishing: private upload, remote reconciliation, scheduling and public transition only with valid policy authorization.
- analytics: read-only authorized metrics, controlled experiment reports.
- operations: audit, configuration, monitoring, backup and exception review.

## Data model (logical)
rights_grant(id, recording_scope, allowed_uses, valid_from, expires_at, revoked_at, evidence_ref, revision)
recording(id, sha256, storage_ref, rights_id, source_url, language, status)
transcript(id, recording_id, revision, model_version, artifact_hash)
segment(id, transcript_id, start_ms, end_ms, text, confidence)
candidate(id, transcript_id, start_ms, end_ms, revision, rationale, status)
artifact(id, candidate_id, revision, sha256, storage_ref, render_config)
assessment(id, artifact_id, policy_revision, verdict, evidence_ref)
job(id, kind, subject_id, idempotency_key, state, attempt, lease_until, fencing_token, next_run_at)
publication_intent(id, channel_id, artifact_id, metadata_hash, policy_revision, state, remote_video_id, scheduled_at)
metric(publication_id, metric_name, period, value, fetched_at)
event(id, timestamp_utc, actor, action, subject_id, outcome, correlation_id)
Use foreign keys, unique idempotency constraints, transactional migrations, UTC timestamps and revisioned policy. Secrets outside SQLite unless encrypted using separately managed keys.

## State machines
Job: queued -> leased -> running -> succeeded; transient failure -> retry_wait -> queued; terminal failure -> quarantined; cancellation -> cancelled. Expired leases may be reclaimed only with fencing. Stale workers cannot commit state.
Content: registered -> rights_verified -> transcribed -> proposed -> assessed -> rendered -> validated -> eligible. Any invalid or uncertain evidence -> quarantined. Edits invalidate dependent assessments and publication eligibility.
Publication: planned -> authorized -> uploading_private -> private_confirmed -> scheduled/public_confirmed. Ambiguous remote outcome -> reconciliation_required; no blind retry. Rights withdrawal or emergency stop blocks new actions and flags remote scheduled/public content for reconciliation. Never claim remote cancellation until confirmed.

## Interfaces
ASR.transcribe(source_ref, config) -> timestamped transcript artifact
LLM.propose(transcript_ref, schema, config) -> candidate proposals
Renderer.render(candidate_revision, config) -> immutable artifact
Quality.assess(artifact, source_context) -> evidence and verdict
Policy.authorize(intent, current_state) -> deny or short-lived authorization bound to channel, artifact, metadata, policy revision and action
Publisher.execute(intent, authorization) -> confirmed remote state or ambiguous result
Analytics.fetch(channel, period) -> available metrics with provenance
Validate schemas, bounds and hashes at every boundary. Model output cannot issue commands or authorize publication.

## Recovery and security
Atomic local artifact promotion; verify hashes before consumption. SQLite transactions protect job claims and state transitions; external side effects are not transactional with SQLite. Persist intent before remote call, reconcile after crash, and stop on uncertainty. Serialize publication per channel initially. Recheck policy immediately before each remote mutation; external API races cannot be eliminated, so monitor and reconcile. Emergency stop blocks new actions but cannot guarantee cancellation of already in-flight remote requests.
Use least privilege, isolated media processing, resource limits, redacted logs, explicit owner enablement, secure token storage and backup restore tests.

## Deployment and validation
Start with one host, one channel, bounded worker concurrency and local storage. Measure ASR/render throughput, memory, disk, cost and recovery behavior before scaling. Validate API quota, OAuth scopes, public upload eligibility and policy requirements against current official documentation before integration.
Acceptance: state-transition tests, crash injection, stale worker rejection, duplicate prevention, revoked rights, stale approval, prompt injection, corrupt media, ambiguous upload and emergency-stop tests. No production publishing until qualification.
