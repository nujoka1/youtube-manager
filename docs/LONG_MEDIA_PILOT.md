# Owner-authorized full local transcription and subtitle candidate

Owner approved processing the existing video in full for local testing only.
The first-minute real-media pilot succeeded on the target host (17 segments,
63.829 s inference, 828.56 MiB peak RSS). Owner informally estimated 96%
accuracy; no formal reference-based metric or independent review.

The full pilot is standalone and inert. It binds source hash, byte size,
expected container duration, manifest, dependency lock and configuration.
The existing sealed-source path is reused. Limit inputs to 128 MiB and
15 minutes, with a single AAC stream and zero media/audio origin. Decode
to mono 16 kHz PCM once, check decoded duration within one second of the
bound container duration, partition into consecutive nonoverlapping
60-second windows (last window shorter), load the model once and translate
chunk-local timestamps to absolute sample-relative milliseconds. A final
frame excess up to 20 ms is clipped to the measured chunk end; greater
excess is rejected. No silence or speech completeness inferred from gaps.
Each chunk binds its PCM digest and exact sample boundaries. The parent
rejects missing, shifted or malformed chunks and invalid segments before
emitting the complete candidate. SRT export revalidates the same admission
identity and candidate, escapes markup and preserves segment timing.

Limits: 1800 s wall, 1600 s soft CPU, 6 GiB address space, 2 MiB JSON,
private local outputs only. Fixed chunk boundaries may cut speech or
introduce boundary errors; no overlap reconciliation or resume checkpoint
is implemented. Decoder sample time is not proof of exact source PTS
continuity; tolerance and alignment need independent review. The one-second
container/PCM tolerance accounts for codec padding but cannot establish
speech completeness. No candidate is promoted to production or uploaded.

Development evidence: generated silent 61 s AAC/MP4 control decoded
1,953,792 PCM bytes (61.056 s) across two windows. Local full offline gate
314 tests including 12 mandatory long-media tests. The actual full-video
inference and subtitle alignment have not yet been executed or qualified.

## Failure diagnosis checkpoint

Owner's first full-video invocation returned the generic child_failed code.
This is not sufficient to identify the root cause. The supervisor now
optionally passes only bounded failed-child bytes to a caller-specific
sanitizer. The long-pilot sanitizer recognizes fixed stage/error pairs and
numeric signal status; it never forwards transcript fragments, arbitrary
exception text or paths. An explicit decode-only mode verifies the same
sealed source and full PCM sample count but does not load the model or
transcribe. Existing short-pilot failure behavior is unchanged. Local
full offline gate passed 319 tests (17 mandatory long-media tests).
Root cause and actual full-video success remain unverified.

## Resumable local pilot checkpoint

Owner-reported decode-only diagnostic passed on the full 648.347574-second
source: 10,373,561 samples at 16 kHz recovered in 12.786 seconds. That
isolates the earlier failure to a downstream stage (or prior transient
process failure), but does not identify its cause.

An optional private 0700 checkpoint directory now retains individually
validated chunk candidates. Each file binds the admission request, whole
decoded PCM SHA-256, exact chunk SHA-256, index/sample boundaries and
validated segments. Files are written 0600 via temporary file, fsync and
no-overwrite publication, then revalidated on resume; malformed, wrong
source, wrong PCM or unsafe expected checkpoint files deny processing rather than
being silently replaced. An interruption between link and unlink can leave
an ambiguous extra link and require manual review/new directory. Private
cooperative storage is assumed; these files do not authenticate model
provenance against a same-user privileged writer and are never production
artifacts. No result is emitted until every chunk validates. Inference
elapsed time on a resumed attempt includes only that attempt, not previous
completed chunks. The actual model checkpoint/resume path still requires
target-host validation. Local full offline gate passed 329 tests, including
9 mandatory checkpoint tests.
