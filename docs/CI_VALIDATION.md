# YTM-002G — Automated offline validation
2026-12-22 | Foundation checks only; no real content or remote execution.

Historical 002G evidence (87 tests); the 002H remediation increases the current gate to 95 tests. See [foundation acceptance](FOUNDATION_ACCEPTANCE.md).

## Local gate
Provision the pinned build-only dependencies in an owner-controlled environment:
```bash
python -m pip install --only-binary=:all: --no-deps -r requirements-ci.txt
python scripts/validate.py --output output/validation-report.json
```

The full gate runs a narrow static policy check of the eight runtime modules,
an 87-test minimum regression gate (including six new validation-gate tests),
and a package check. Static policy currently checks syntax/compilation,
source whitespace, standard-library import boundaries, selected direct/aliased
network/process/dynamic-execution primitives, common credential markers
(without emitting values), the expected console entry point and absence of
third-party runtime dependencies. This is not comprehensive security scanning,
linting, static typing, a sandbox, or CVE validation. AST checks can be
circumvented by dynamic behavior and do not prove no network access.

Package validation builds a wheel into a temporary directory without an
index or build isolation, checks package contents, installs only that wheel
into a clean virtual environment without an index or dependencies, runs
pip check and exercises the installed CLI outside the source tree. CLI smoke
checks OFF defaults, disabled publishing/paid calls, diagnostic output and
persistent emergency stop/governance history. Build dependencies are version
pinned but not hash-locked; wheel hashes identify actual output, not a claim of
byte-identical reproducible builds. The report records Python, SQLite, platform,
source-input fingerprint, stage status, test count and actual wheel hash.

A source-only option is explicitly partial and never accepted as the full
hosted CI gate:
```bash
python scripts/validate.py --source-only --output output/source-only.json
```
Any failed stage yields a nonzero status; the full gate only passes after all
required checks. Regression count/skip validation prevents a silent empty or
skipped suite. Tests cover direct and aliased forbidden calls, network/third-party
imports, ordinary local source, hygiene/syntax, redacted credential marker
and failed/short/skipped regression summaries.

## GitHub Actions
.github/workflows/validate.yml runs on main pushes, pull requests targeting
main, and manual dispatch using Ubuntu 24.04 and Python 3.11, 3.12, 3.13, 3.14.
Matrix lanes are independent with bounded timeout and full gates. It requests
contents: read, disables persisted checkout credentials, uses commit-pinned
official checkout/setup-python/upload-artifact actions (tag mappings verified),
and uploads only the JSON report when available. No deployment, owner credential,
media, live AI or remote YouTube operations. Installing build tooling on hosted
CI requires ordinary package-index connectivity.
Workflow YAML and structural checks passed locally. Hosted run 1 completed successfully; see evidence below. Branch protection/required status checks not configured.
No CI success is inferred from a successful push.

## Verified local evidence
| Interpreter | Source gate | Regression | Package |
|---|---|---|---|
| Python 3.12.16 / SQLite 3.55.0 | Passed | 87 passed | Passed |
| Python 3.13.5 / SQLite 3.46.1 | Passed | 87 passed | Not run (pip/ensurepip unavailable) |
| Python 3.11 / 3.14 | Not available locally | Not run | Not run |

[Full report — Python 3.12](evidence/YTM-002G-python312.json)
[Partial report — Python 3.13](evidence/YTM-002G-python313.json)

Source fingerprint is over the build config, workflow, scripts, tests and
runtime Python sources (not docs or generated reports). Both local reports
were generated in scratch Linux from the same source fingerprint. No checkout
commit identity is falsely assigned to the scratch tree. Hosted report uses
the actual source digest plus reported GITHUB_SHA when set.

YTM-002H must independently verify the committed revision and acceptance
evidence. Target-host, disk/power loss, production auth, actual media and API
qualification remain open. Application stays OFF.

## Verified hosted CI evidence
[GitHub Actions run 1](https://github.com/nujoka1/youtube-manager/actions/runs/51169616495) completed successfully for commit fbfc45b4656843e6db8bb265cbaf82863eafe35e. All four jobs and their logs were independently read via GitHub: Python 3.11.18, 3.12.16, 3.13.18, 3.14.10, each with 87 tests passed, static policy passed, clean wheel install, pip check and offline CLI smoke passed. All reports share the local source fingerprint. [Exact reports extracted from job logs](evidence/YTM-002G-hosted-run-1.json). Evidence-only documentation changes do not alter the validated source digest. No target-host or production qualification implied.
