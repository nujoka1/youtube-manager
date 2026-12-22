# Autonomy specification — draft v0.1
2026-12-22. Proposed requirements; no runtime capability enabled.

## Objective
After an authorized original is supplied, routine intake, transcription, selection, production, quality checks, scheduling and analytics proceed without human initiation. Public publication becomes autonomous only after qualification and explicit owner authorization. Exceptions do not require the owner to approve every successful routine job.

## Modes
OFF: no new processing or remote mutations; status and reconciliation reads allowed.
PROCESS_ONLY: local processing and quarantine; no remote writes.
PRIVATE_TEST: qualified private uploads only; no public transition or remote scheduling.
SUPERVISED: public transition only with owner approval bound to exact artifact, metadata, channel and policy revision.
AUTONOMOUS: routine public transition permitted within approved scope after all qualification gates; no routine per-video approval.
Mode changes require authenticated owner action, audit event and policy revision. Restart must not silently elevate mode. Default OFF for fresh installation. Emergency stop overrides every mode and blocks new remote mutations; reconcile in-flight and already scheduled actions.

## Decision authority
AI may propose clips, framing, captions, titles, thumbnails, timing and experiments. It may abstain. It cannot grant rights, elevate mode, change budgets, modify safety policy, select unauthorized channels, execute arbitrary commands or override deterministic gates.
Owner establishes rights, channels, operating budgets, publishing limits, acceptable languages, qualification thresholds and incident response. Only owner can enable autonomous publication.
Independent policy service denies by default; validates current rights, artifact hash, metadata hash, quality evidence, policy revision, destination, mode, quota and stop state before each remote mutation.

## Decision outcomes
ALLOW: all required evidence valid and within scope.
DEFER: transient dependency failure, capacity or quota limitation; bounded retry with backoff.
QUARANTINE: missing or ambiguous rights, misleading context, unsupported language, inadequate caption quality, corrupt media, unsafe metadata, suspicious model output or unknown publication state. No automatic override.
REJECT: confirmed prohibited use or invalid candidate; retain reason and audit evidence.
Zero suitable clips is a successful abstention, not a failed job.

## Scheduling and cost
Provisional ceilings: five Shorts per local calendar day and two long videos per configured week; no minimum output. Count pending reservations and confirmed publications; ambiguous outcomes retain reservations until reconciled. Owner confirms timezone and week boundary. Use local due-time queue initially; avoid remote future-publication scheduling until cancellation/revocation behavior is qualified. Set explicit per-job and daily AI cost, storage and retry budgets before enabling paid services. Unknown cost or exhausted budget blocks new paid calls.

## Exception and recovery
Record reason, affected item, evidence, retry eligibility and suggested remediation. Notify owner through configured channel; deduplicate repeated alerts. Owner correction creates new revision and reruns affected checks; no bypass button. Uncertain remote result requires reconciliation before another mutation. Rights revocation blocks new actions and flags previously scheduled or public content for owner-directed remediation. Emergency stop cannot undo an already accepted remote request.

## Qualification
Before autonomous mode: verify current platform policies and API eligibility; demonstrate authorized representative sources, language-specific quality thresholds, four-week supervised pilot, independent editorial review, zero unauthorized or duplicate publication in acceptance tests, fault injection, emergency stop, credential revocation and backup restore. Owner signs off scope and thresholds. Any critical incident suspends autonomy pending investigation and requalification. No self-modification of production safety policy.

## Acceptance scenarios
A01 fresh install cannot publish; A02 valid local source completes without manual initiation; A03 expired rights block work; A04 misleading clip quarantined; A05 no suitable clips succeeds with zero output; A06 stale approval denied; A07 daily/weekly limits survive restart and concurrency; A08 ambiguous upload never blindly retried; A09 stop blocks new remote actions; A10 untrusted transcript cannot elevate privileges; A11 cost exhaustion defers work; A12 autonomous mode cannot enable itself; A13 policy change invalidates old authorizations; A14 notification failure remains visible and does not bypass gate.
