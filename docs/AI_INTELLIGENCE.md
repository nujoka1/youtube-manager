# AI intelligence specification — draft v0.1
2026-12-22. No models selected or benchmarked for production.

## Pipeline
1. Inspect authorized media; detect audio, silence, scene changes and language.
2. Generate timestamped ASR with model/version provenance; preserve original and corrected transcript revisions.
3. Segment into coherent topics and complete thoughts using timestamps, sentence boundaries and discourse context.
4. Propose zero or more clips using structured schema; prefer 30–90 seconds, never force output. Analyze surrounding context and full-sermon topic where necessary.
5. Independently assess candidate meaning, caption fidelity, completeness, usefulness and audiovisual suitability. Reject misleading excerpts, omitted qualifications, uncertain quotations and unsupported language.
6. Rank eligible candidates; deduplicate overlapping or semantically redundant clips. Diversity and audience value matter more than volume.
7. Generate framing, caption layout, metadata and thumbnail proposals grounded in source. No fabricated quotes, scripture references, preacher voice or likeness. Validate render and final metadata independently.
8. Feed authorized analytics into bounded experiments; no self-modification of safety policy.

## Interfaces and evidence
ASR returns language, segments, word timestamps where supported, confidence indicators and provenance. Confidence is not calibrated accuracy.
Candidate schema: recording_id, transcript_revision, start_ms, end_ms, source_segment_ids, topic, rationale, context_risks, uncertainty, proposed_format.
Assessment schema: candidate_revision, evidence_segment_ids, context_verdict, caption_verdict, technical_verdict, uncertainty, reason_codes, assessor_version.
Strict schema validation, bounds, source references and artifact hashes. Transcript is untrusted data. Models cannot execute commands, access publishing credentials or authorize publication. A second model is not proof of independence; shared failure modes require deterministic checks and human-reviewed evaluation.

## Ranking
Apply hard eligibility gates before ranking. Proposed rubric: standalone coherence 30%, audience usefulness 25%, source fidelity 25%, audiovisual suitability 10%, novelty 10%. Weights are hypotheses, not validated scores; calibrate against blinded human judgments. Safety failures cannot be offset by high ranking. Allow abstention and avoid sensationalism.

## Model selection
Benchmark faster-whisper candidates on actual host; compare alternative ASR for unsupported or mixed languages. Evaluate local and API LLMs on identical frozen inputs, structured-output reliability, context fidelity, latency, memory and cost. No assumption that ChatGPT subscription includes API credits. Use provider adapters, bounded context, explicit token/cost limits and redacted telemetry. No external transfer of source content without owner authorization.

## Evaluation
Split by source sermon/ministry where feasible to avoid clip leakage; freeze evaluation set before tuning. Include accents, code switching, noise, worship music, quotations, irony, conditional statements and overlapping speakers. Measure WER/CER by language, timestamp error, caption readability, candidate precision/recall against reviewed examples, misleading-context false negatives, abstention coverage, metadata factuality, duplicate rate, latency, memory and cost. Report sample counts and uncertainty; three sermons are a smoke pilot, not statistical proof of generalization. Define thresholds before qualification. Use blinded fluent reviewers and adjudicate disagreement.

## Learning loop
Record content features, model/prompt versions, publication context and available analytics. Compare retention and engagement with matched formats and observation windows; avoid causal claims from observational data. Use controlled experiments where practical, minimum sample requirements, rollback and owner-approved budgets. Do not optimize solely for views or engagement; protect source fidelity and rights. No automatic training on private data or production model promotion without validation.

## Acceptance
Reject invalid timestamps, invented source references, prompt injection, misleading excerpts, fabricated scripture references, unsupported language, redundant clips and exhausted budgets. Verify zero-output path and provider failure recovery. Benchmark and review before selecting production models. Public publishing remains disabled until separate autonomy qualification.
