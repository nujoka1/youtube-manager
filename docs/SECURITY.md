# Security and publication governance
Status: design requirements, not implemented.
- Default deny public publication. Require explicit owner enablement after acceptance gates.
- Use least privilege OAuth, encrypted token storage, revocation and rotation; never log secrets.
- Treat source media, transcripts, metadata, comments and model output as untrusted.
- Validate structured AI output; no arbitrary command execution or policy overrides.
- Validate paths, file types, sizes and media processing resource limits; isolate FFmpeg jobs.
- Bind approvals to artifact hashes and policy revisions; recheck rights at publication.
- Enforce independent publication gate, rate limits, emergency stop and duplicate prevention.
- Reconcile ambiguous remote outcomes before retry; preserve audit events and quarantine failures.
- Back up local database and media securely; test restoration and incident recovery.
- Ignore rules are not security boundaries; add secret scanning and review before release.
- Report suspected incidents to owner; disable publishing, revoke affected credentials, preserve evidence and reconcile remote state.
