# YTM-004D.4 initial synthetic inference smoke

Explicit standalone pilot only. No integration with application admission,
persistence or publication. The only audio is a fixed original sentence
synthesized by the installed FFmpeg flite filter, converted to 16 kHz mono
8-second PCM with padding. No external media argument is accepted.

The supervising process checks non-root UID, no effective capabilities,
no-new-privileges, distinct recorded host network namespace and loopback-only
interfaces. It bounds captured stdout and wall time, kills the child process
group on timeout/cancellation, and withholds unsuccessful child output.
The worker applies a 6 GiB address-space limit, 120 s soft CPU limit,
no core dumps, and a bounded file-size limit; verifies the pinned model/lock,
uses CPU INT8 with one thread, and validates segment timing in the supervisor.
No automatic fallback. Results remain inert. The outer operator-provided
isolation is cooperative evidence, not a security guarantee against a
malicious privileged caller. Privileged launch, filesystem isolation,
installed-byte attestation, native codec review, further fault injection,
and real-media admission remain separate qualification requirements.

The operator previously reported a successful independent model-load probe
on Ubuntu 26.04.1 with four verified files. This smoke has not yet executed
against a real model at the time of commit. The fixed FFmpeg fixture
synthesis command produced 256000 PCM bytes in the development environment;
the standard-library supervisor tests cover success, failure, timeout,
output bounds and malformed candidate rejection. A short synthetic speech
success does not establish quality on real videos. Do not invoke this as
an operational worker or process real recordings before admission review.
