# YTM-003F — Independent acceptance and hosted blocker
2026-12-23 | Local offline acceptance PASS after remediation | Full ticket OPEN

## Provenance and evidence
Fresh directory assembled exclusively from GitHub blobs at
8ab796c6ca64a1a84900fde35ce2d34fd59340c7; all 72 tracked blob hashes matched.
No cached bytecode, prior local modifications or real media used. Baseline
Python 3.12.16 / SQLite 3.55.0 full offline validation gate reproduced 160
passing tests, static policy, wheel build, isolated install, pip check and
installed CLI smoke. See [baseline report](evidence/YTM-003F-baseline-python312.json).

Independent checks added four test methods: expiry with failed admission audit,
expiry with failed recheck audit, abrupt subprocess termination before and
after admission commit, and backup/restore of stopped bound fixture DB.
The first two reproduced failures on the original code: observed expiry at
2100 ms followed by a failed decision/audit write rolled back the high-water
mark, permitting new admission or recheck with clock 1500 ms. Original
subprocess and stopped-restore tests passed. Critical fixture safety defect,
not evidence of any real publication or account impact.

## Remediation and retest
Keep the rights evaluation/clock observation in the outer serialized
transaction. Isolate subsequent job/binding/audit writes in a savepoint;
on recoverable statement failure roll those back, try a fixed-code denial
inside a second savepoint, and commit the clock observation when possible.
Failed success writes never leave a successful admission or partial job;
audit failure returns denial without falsely claiming audit persistence.
A whole-transaction failure, lost database, power failure or pre-commit
process death still cannot certify a persisted clock observation. Production
needs a qualified clock, durable recovery and independent execution fence.

Actual subprocess exit 81 before admission commit left no job, binding,
dependency or job audit; integrity_check returned ok. Exit 82 after commit
but before the caller received a result left exactly one job/binding/audit;
retry replayed it, and worker did not claim it. Stopped database backup and
restore retained emergency stop, bound admission and refusal to execute.
Minimum regression count raised from 95 to 164 to prevent accidental suite
shrinkage. No CI workflow YAML or runtime dependencies changed.

Remediated local gates:
- Python 3.12.16 / SQLite 3.55.0 full offline gate: 164 tests, static policy,
  wheel build, isolated install, pip check and installed CLI smoke all passed.
- Python 3.13.5 / SQLite 3.46.1 source-only gate: 164 tests and static policy
  passed; packaging not run on this lane.
- [3.12 report](evidence/YTM-003F-remediated-python312.json),
  [3.13 report](evidence/YTM-003F-remediated-python313.json).

## Hosted qualification blocker
Run 51291715246 on original 003E commit: all four jobs failed in 2–3 seconds,
zero job steps, empty runner names, no artifacts. Job log retrieval returned
HTTP 404 BlobNotFound; check-run detail endpoint was not accessible through
connector. Connected browser timed out; cloud browser opened the run URL
and returned HTTP 404 with signed-out UI. The preceding 003B/003C/003D runs
(51287761989, 51288443885, 51289301858) show the same pre-step pattern.
Workflow state verified active; identical YAML blob 042e14c503321850f4e8de901e57ff32974a2aa0
as successful 002H run 51170763850 at a59745333aed381a9161220e362f5482895b5d36.
This suggests a job provisioning or account/service-level blocker, not a
verified source test failure. Root cause is unverified; do not assume billing,
quota, settings or service outage, and do not change paid settings. See
[hosted metadata](evidence/YTM-003F-hosted-blocker.json).

Owner action: open the failed run summary while signed in and provide the
annotation/message explaining why jobs did not start. Inspect any linked
Actions account/runner/billing notice only; no spending or settings change
without explicit approval. Then rerun the current exact source revision and
retrieve evidence for all four Python lanes. Hosted acceptance remains blocked.

## Mechanical disposition
YTM-003 local fixture development and fault-injection checks PASS after
remediation. YTM-003F full acceptance OPEN: four-lane hosted CI qualification
unmet, independent target-host/live-content qualification still future. No
advance to YTM-004 under the normal gate until CI is restored or owner explicitly
approves a documented limited offline development exception; never mark hosted
pass without evidence. All real-media processing, real copyright verification,
OAuth, account access, paid calls and publishing disabled. Production NO-GO.


## 2026-12-23 — Account-side diagnosis and repeat local gate

The authenticated GitHub run summary for [run 51298197653](https://github.com/nujoka1/youtube-manager/actions/runs/51298197653) on remediation commit `6c78376bc793d6a0d48cc93390c8796a76fb83d1` displayed the following annotation on all four jobs:

> The job was not started because recent account payments have failed or your spending limit needs to be increased. Please check the 'Billing & plans' section in your settings.

The authenticated account billing view showed 3,000 Linux runner minutes ($18.00 of $18.00 included compute) consumed in December, $0.00 billed, and the Actions budget configured to block additional paid usage ($0 limit). Storage was not exhausted. The next allowance reset was expected on 2027-01-01. These observations establish an account-side compute/budget blocker; they do not establish a failed payment, source test failure, or successful hosted validation. No budget, billing, runner or workflow settings were changed. Do not retry hosted runs while this blocker remains.

Revalidated the local remediation snapshot. All 30 local source-fingerprint input paths matched their GitHub blob IDs at the exact remediation commit; the source fingerprint also matches the prior committed local reports: `e3e5244769a7c77b587a1b797f4a72c7630edf9879f5a4dab0cbc6544de4a133`.

| Lane | Regression | Static policy | Package | Result |
|---|---:|---|---|---|
| 3.12.16 / SQLite 3.55.0 | 164 passed | PASS | Wheel build, isolated install, pip check, installed offline CLI smoke PASS | Full offline PASS |
| 3.13.5 / SQLite 3.46.1 | 164 passed | PASS | Not run | Partial PASS |
| 3.11 / 3.14 | Not run | Not run | Not run | Unqualified locally |

Repeat report timestamps (UTC): 2026-12-23T09:57:40.980119 and 2026-12-23T09:57:47.485691. Local 3.12 wheel SHA-256: `7f77bebaa1003f63264c1f96f5167de81bf7460e2681c023f450fa57eb3659cf` (not a reproducible-build claim). This is repeat validation of the known input set, not an independently enumerated full repository tree or new target-host qualification.

Disposition: YTM-003F local PASS; hosted qualification BLOCKED; YTM-003 full acceptance OPEN; production NO-GO. A proposed limited offline development exception would permit only YTM-004 fixture-only transcription architecture and deterministic local contract/validation tests while hosted acceptance is deferred. No real recordings, ASR provider/model downloads, remote account operations, paid calls, or publishing. Obtain explicit owner approval for this scope before advancing; retain all unresolved gates and run the complete matrix once compute is restored. No hosted PASS is inferred.

Owner approved the proposed limited YTM-004 architecture and deterministic fixture contract/validation exception on 2026-12-23 by replying continue to the explicit authorization request. See OWNER_CONFIGURATION.md and TRANSCRIPTION_ARCHITECTURE.md. Hosted and production acceptance remain OPEN; no real media processing, provider/model download, paid call or account operation authorized.


## 2026-12-25 — Hosted qualification restored
Owner changed repository visibility to public temporarily to restore standard hosted runner access; independently verified public. Full history security audit incomplete; no billing changes. [Run 51298197653](https://github.com/nujoka1/youtube-manager/actions/runs/51298197653) rerun completed all four lanes at `6c78376bc793d6a0d48cc93390c8796a76fb83d1`. Downloaded ZIPs independently hashed against GitHub metadata and JSON reports inspected. All report full_offline PASS, 164 tests each, static policy, credential marker check, wheel build, isolated install, pip check and CLI smoke PASS. Source fingerprint `e3e5244769a7c77b587a1b797f4a72c7630edf9879f5a4dab0cbc6544de4a133` matches prior local evidence.

| Python | Artifact ID | ZIP SHA-256 |
|---|---|---|
| 3.11.18 | 17872200842 | 07e78f423469dde0fa27f3038e0aabfac1373a82ac5f17853640a3765327db3c |
| 3.12.16 | 17872395273 | 7d2797607921c04072c2575fe758a79dea0ac259dd8cf0d3478f49b8358083aa |
| 3.13.18 | 17871852167 | abdb9636ce67b44932771e2cff8ed68eec53c0fb0639c691bf05512c14d717a7 |
| 3.14.10 | 17871569350 | 00565e4e42d8a5d37edfe33b7d3618603110f66ec3f231bebcf06ed96ed8923f |

YTM-003F hosted offline qualification PASS for this exact revision; YTM-003 accepted for fixture-only offline development, not real rights or target-host qualification. Next verify YTM-004B implementation state. Production NO-GO; no real ASR, paid calls, account operations or publishing authorized. Return repository to private on owner direction after allowance reset; public copies cannot be recalled.
