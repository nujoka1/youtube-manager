# YTM-004D.3 — local ASR dependency and model qualification

Status: candidate, not production-qualified. Existing application dependencies
and execution authority remain unchanged. No audio has been processed.

## Evidence (2026-12-26)

- CPython 3.12.16, Linux x86-64, glibc 2.41 in the development environment.
  Not the owner Ubuntu target; CPU/RAM/codec capacity remains unqualified.
- Resolved faster-whisper 1.2.1 from PyPI using wheel-only resolution. Locked
  the 23 exact resolved wheel hashes, including CTranslate2 4.9.5, PyAV 19.1.0,
  and all resolved transitive dependencies. Download with hash enforcement
  passed; installation in a separate fresh virtualenv with no index passed;
  pip check passed. No modifications to the application environment.
- Queried OSV batch API for all 23 exact PyPI versions; zero vulnerability
  records returned at the time. This is not a security clearance: native
  libraries bundled in wheels, undisclosed vulnerabilities and license
  obligations still require independent review.
- CPU int8 was reported supported (float32, int8, int8_float32). Explicit model
  initialization with one CPU thread and one worker succeeded using local
  files only; no audio/decode/transcribe call. The initial import reported a
  UCX VFS socket warning in the sandbox; subsequent probe disabled UCX VFS.
  Environment offline flags are not a network security boundary.
- Publisher model card identifies MIT licensing and conversion from
  openai/whisper-small.en. Exact revision d1d751a5f8271d482d14ca55d9e2deeebbae577f.
  The publisher metadata gave the model.bin LFS SHA-256; the downloaded
  483545366-byte weight matched. Small files were downloaded at that same
  revision, checked against publisher Git blob IDs and independently SHA-256
  hashed. Exact 4 runtime files, 486098798 total bytes, passed model integrity
  verification. The model card was retained outside the runtime directory
  during the probe. No model binary, third-party wheel or media is committed.
- Manifest anchor:
  afc88f139eab83f2a44f37b986deb61b89dea29808e933cc852af4d2fa526013.
- Lock anchor:
  f34a27f4b8d051814e762a9f3de365397e91270a83f4f92c5940fc878e6b279b.

Primary sources: https://pypi.org/project/faster-whisper/1.2.1/ ,
https://github.com/SYSTRAN/faster-whisper ,
https://huggingface.co/Systran/faster-whisper-small.en/tree/d1d751a5f8271d482d14ca55d9e2deeebbae577f ,
https://huggingface.co/api/models/Systran/faster-whisper-small.en?blobs=true ,
https://api.osv.dev/v1/querybatch .

## Reproduce only in isolated development

Use a dedicated CPython 3.12 Linux x86-64 virtualenv, glibc >= 2.28,
private staging and a clean environment. From the reviewed repository root:

1. Online provisioning phase: run
   `python3.12 -m pip download --index-url https://pypi.org/simple --only-binary=:all: --require-hashes -r asr/requirements-linux-x86_64-cp312.lock --dest "$WHEELHOUSE"`
   into a newly created directory. Fetch only the four manifest-listed files
   from the exact revision URL shown above, using the revision-specific
   Hugging Face resolve URLs. Do not load from a mutable branch or cache.
2. Offline installation phase: create a dedicated venv with Python 3.12.
   With network denied, use its Python for
   `python -m pip install --no-index --find-links="$WHEELHOUSE" --only-binary=:all: --require-hashes -r asr/requirements-linux-x86_64-cp312.lock`
   and `python -m pip check`. No dependency or model fallback.
3. In a network-denied sandbox without credentials or media mounts, invoke
   `PYTHONPATH=src "$ASR_VENV/bin/python" asr/probe.py "$MODEL_DIRECTORY"`.
   The explicit probe only initializes a model. It binds the lock and
   manifest anchors, requires the pinned package versions, rejects unsupported
   CPU int8, and does not invoke transcription.

The manifest verifier refuses missing/extra files, nonregular files, symlinks,
hardlinks, hash/size mismatches and observed changes. It does not protect against
a privileged writer or a change after verification; the eventual worker must
use an immutable private model mount or equivalent, and independently enforce
network denial, resource limits and source/rights admission. The manifest
anchor must come from reviewed deployment policy, never from an untrusted
model directory. The probe is not a production worker or proof of isolation.
Version checks are not installed-byte attestation; wheel hash enforcement and
fresh environment provisioning remain mandatory.

## Outstanding

Target host reproduction; independent package, provenance and license review
(including native bundled codecs); controlled offline decoder/inference
process with timeout, cancellation and output bounds; real-media admission,
rights/clock recovery and stale-backup controls; quality and resource evidence.
No publishing authority.
