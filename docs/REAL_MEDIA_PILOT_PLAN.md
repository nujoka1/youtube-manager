# YTM-004D.5: single-source real-media pilot (proposed)

Owner supplied a local video path and explicitly stated ownership.
This is an owner attestation for local testing only; no proof of copyright,
speaker/recording permissions, derivative distribution rights or monetization
eligibility has been independently established. Do not publish or upload.

## Admission and scope

- Obtain the exact local file byte count and SHA-256 before any decode.
- Bind the owner attestation to that file identity and an explicit excerpt
  window, English-only transcription, local CPU inference and no publication.
- Require explicit one-shot operator approval of the reviewed pilot design.
- Use at most 60 seconds for the first pilot, and at most 128 MiB source
  input. If the file exceeds the source bound, stop and request an authorized
  shorter source; do not silently relax the bound.
- Read only a regular non-symlink file; check source metadata around hashing
  and copying, rehash the isolated snapshot before decode, refuse mismatch.
- Require the previously verified exact dependency lock and model manifest.
  No network, paid APIs, fallback, external URL input, accounts or credentials.
- Only an MP4 container and a single selected audio stream may be admitted
  in the first implementation; reject ambiguity or missing audio.
- Bind actual decoded PCM digest, sample count, exact model/config identity,
  source hash and window to the untrusted transcript candidate. Use source-
  relative timing; never invent coverage or silence.
- Keep output in private local quarantine, not the fixture schema, job
  queue, production rights store or public destination.

## Execution controls

The separate pilot may not grant application execution authority. Use the
owner-tested non-root temporary network namespace and no-new-privileges,
strict decoder input constraints, bounded output, an absolute deadline,
process group cleanup and resource limits. No inputs from remote links.
Review native codec attack surface and enforce a private read-only staged
source before running. Report errors without leaking transcript contents
into GitHub or logs. No real media processed before review.

## Acceptance

Validate source mutation, wrong checksum, oversize, malformed container,
missing/ambiguous audio, decoder timeout, output overflow, inference failure,
interruption and timestamps. Preserve full existing regression suite.
Measure transcription error against a human reference, including missed or
hallucinated speech; record model load and inference time separately where
possible. One successful clip does not qualify general accuracy.

The real operational clock/stale-backup and independent validation blockers
remain open. This is an isolated one-file engineering evaluation, not
production permission or authorization to publish.

## Implementation checkpoint

`asr/media_pilot.py` now implements a standalone first-minute pilot. It
binds exact SHA-256, byte count, model/lock/configuration and local-only
attestation scope; copies the source to an anonymous Linux memfd, seals
writes/growth/shrink, and rehashes it. The decoder forces the MOV/MP4
demuxer, disables external data references and absolute aliases, requires
one AAC audio stream and zero container/audio origin, and caps the decoded
window to 60 seconds. Input duration may exceed ten minutes: the pilot
candidate is bound only to the first minute, not the existing whole-source
fixture or operational contract. The source size bound remains 128 MiB.

The pilot uses 6 GiB address-space, 240-second soft CPU, 360-second wall
and 1 MiB result bounds. Install/model verification, no-network checks,
bounded child, source-relative candidate validation and no execution
authority are retained. No actual recording was processed in development.
A locally generated silent 60-second AAC/MP4 decoded 1,920,000 PCM bytes
using the sealed source path. Local full-offline gate passed 301 tests
(14 mandatory pilot tests). Independent native decoder/sandbox review and
operational authorization remain outstanding. The owner may explicitly
approve this narrow development pilot by running its owner-attestation
flag; it does not substitute for independent operational acceptance.
Output must be captured in a private local file, never committed.
