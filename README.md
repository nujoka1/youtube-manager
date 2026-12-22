# YouTube Manager

Autonomous AI-powered YouTube content production and channel management. Initial workflow: authorized sermons to captioned, context-preserving clips and eventual policy-governed public publication.

**Status:** offline Python/SQLite foundation under development; no YouTube account integration yet. Public publishing must remain disabled until qualification.

## Engineering documentation
- [Master engineering plan](docs/MASTER_ENGINEERING_PLAN.md)
- [Architecture decisions](docs/DECISION_REGISTER.md)
- [Engineering tickets](docs/ENGINEERING_TICKETS.md)
- [Engineering log](docs/ENGINEERING_LOG.md)
- [Security](docs/SECURITY.md)
- [Claude design summary](docs/references/CLAUDE_DESIGN_SUMMARY.md)

## Local development
See [database foundation](docs/FOUNDATION_DATABASE.md) for offline initialization, status and tests. See [persistent queue](docs/PERSISTENT_QUEUE.md) for the inert queue API; see [synthetic worker](docs/SYNTHETIC_WORKER.md) for isolated development tests and [lease recovery](docs/LEASE_RECOVERY.md) for recovery evidence. See [audit and observability](docs/AUDIT_OBSERVABILITY.md) for schema v5, redacted logs and read-only CLI diagnostics.

## Validation
See [offline validation and CI](docs/CI_VALIDATION.md) for package checks and CI evidence; see [foundation acceptance](docs/FOUNDATION_ACCEPTANCE.md) for the current 95-test gate and acceptance boundary.

## Development policy
Implement one dependency-ordered ticket at a time with acceptance evidence. Never commit credentials, private media or permission records. AI suggestions cannot override rights, quality or publication policy.
