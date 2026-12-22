# Product requirements — draft v0.1
2026-12-22. Owner confirmation pending.

## Objective
Owner supplies authorized original video; system processes, produces, checks, schedules and ultimately publishes public content without routine intervention. Initial use case sermons; general creator workflows later.

## Functional requirements
FR-01 Detect completed source uploads in watched folder; later support remote storage and private YouTube video association. Do not assume YouTube API can download original video.
FR-02 Verify recording-level rights, expiry, permitted edits and distribution before processing and again before publication.
FR-03 Preserve original hash and immutable source; generate timestamped transcript and language identification.
FR-04 Discover zero or more standalone clips with source-grounded boundaries, context and configurable duration.
FR-05 Produce vertical Shorts and selected long-form outputs with accurate captions, framing, attribution and metadata.
FR-06 Independently validate context, rights, technical integrity, duplicate content and metadata. Uncertain content enters quarantine.
FR-07 Persist job state, retry safely, resume after restart, and reconcile ambiguous upload outcomes.
FR-08 Upload privately first; supervised publishing until qualification and explicit owner enablement. Public API eligibility must be verified.
FR-09 Enforce configurable publishing ceilings (provisional five Shorts/day, two long videos/week), time zone and emergency stop.
FR-10 Collect authorized analytics and evaluate controlled improvements without modifying safety policies.
FR-11 Provide owner status, exception review, audit history and pause/resume controls.

## Nonfunctional requirements
NFR-01 Fail closed on missing rights, invalid approval, unknown remote outcome or disabled publishing.
NFR-02 No secrets or private media in Git; least privilege credentials and secure storage.
NFR-03 Reproducible artifact lineage, model versions, configuration and audit records.
NFR-04 Bounded CPU/GPU/storage usage, recoverable jobs and tested backup/restore.
NFR-05 Provider-neutral AI interfaces; measure cost, latency and quality before selection.
NFR-06 No fabricated preacher words, voice or face; no misleading excerpts or metadata.
NFR-07 Untrusted transcript and comments cannot execute commands or alter policy.

## Validation
Use three authorized sermons and at least ten suitable reviewed clips where available; four-week supervised pilot. Define language-specific ASR and caption thresholds, context review rubric, render checks, maximum processing cost and recovery objectives before pilot. Zero unauthorized or duplicate publications in acceptance tests. No unattended public publishing until gates pass.

## Owner decisions required
- Initial source intake: local folder, cloud upload, or private YouTube upload with retained original.
- Languages and representative recordings.
- Processing computer, GPU availability and operating budget.
- Channel ownership, ministry rights and monetization intent.
- Confirm provisional publishing ceilings and operating time zone.
- Define exception notification channel and emergency stop operator.
