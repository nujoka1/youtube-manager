"""Owner-attested, isolated first-minute transcription pilot; no application authority."""
import argparse
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import resource
import stat
import subprocess
import sys
import time

from probe import ROOT, LOCK_LINE, LOCK_SHA256, MANIFEST_SHA256, verify_model_directory
from synthetic_smoke import SmokeError, require, require_isolation, run_bounded, unique_pairs

MAX_SOURCE = 128 * 1024 * 1024
MAX_SAMPLES = 60 * 16000
MAX_RESULT = 1024 * 1024
# Linux UAPI linux/fcntl.h and asm-generic/fcntl.h; some Python builds omit
# these names. The kernel must still accept and report all requested seals.
F_ADD_SEALS = getattr(fcntl, "F_ADD_SEALS", 1033)
F_GET_SEALS = getattr(fcntl, "F_GET_SEALS", 1034)
REQUIRED_SEALS = 0x000F
CONFIG = {
    "window_start_ms": 0, "window_end_ms": 60000, "sample_rate": 16000,
    "language": "en", "device": "cpu", "compute_type": "int8", "cpu_threads": 1,
    "num_workers": 1, "beam_size": 1, "vad_filter": False,
    "condition_on_previous_text": False, "temperature": 0,
    "decoder": "ffmpeg-mov-aac-pcm-s16le", "schema_version": 1,
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=True).encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hex_digest(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def admission(source_sha256, source_size):
    require(hex_digest(source_sha256), "invalid_source_digest")
    require(type(source_size) is int and 0 < source_size <= MAX_SOURCE, "source_size_denied")
    return {"schema_version": 1, "scope": "owner_attested_local_pilot_only",
            "source_sha256": source_sha256, "source_size": source_size,
            "model_manifest_sha256": MANIFEST_SHA256, "dependency_lock_sha256": LOCK_SHA256,
            "configuration_sha256": digest(canonical(CONFIG)), "window_start_ms": 0,
            "window_end_ms": 60000, "language": "en", "execution_authorized": False}


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def sealed_source(path, source_sha256, source_size):
    """Exact bytes in a sealed anonymous Linux file, not a live path."""
    admission(source_sha256, source_size)
    src = snapshot = None
    try:
        src = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        before = os.fstat(src)
        require(stat.S_ISREG(before.st_mode) and before.st_size == source_size,
                "source_identity_denied")
        snapshot = os.memfd_create("ytm-pilot", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        hasher = hashlib.sha256()
        count = 0
        while True:
            block = os.read(src, min(1024 * 1024, source_size - count + 1))
            if not block:
                break
            count += len(block)
            require(count <= source_size, "source_changed")
            hasher.update(block)
            view = memoryview(block)
            while view:
                written = os.write(snapshot, view)
                require(written > 0, "snapshot_write_failed")
                view = view[written:]
        require(count == source_size and hasher.hexdigest() == source_sha256,
                "source_digest_mismatch")
        require(identity(before) == identity(os.fstat(src)) ==
                identity(os.stat(path, follow_symlinks=False)), "source_changed")
        require(sys.platform == "linux", "unsupported_platform")
        fcntl.fcntl(snapshot, F_ADD_SEALS, REQUIRED_SEALS)
        require(fcntl.fcntl(snapshot, F_GET_SEALS) & REQUIRED_SEALS == REQUIRED_SEALS,
                "snapshot_seal_failed")
        os.lseek(snapshot, 0, os.SEEK_SET)
        hasher = hashlib.sha256()
        while block := os.read(snapshot, 1024 * 1024):
            hasher.update(block)
        require(hasher.hexdigest() == source_sha256, "snapshot_digest_mismatch")
        os.lseek(snapshot, 0, os.SEEK_SET)
        yield snapshot
    except OSError:
        raise SmokeError("source_io_failure") from None
    finally:
        if src is not None:
            os.close(src)
        if snapshot is not None:
            os.close(snapshot)


def parse_probe(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 65536, "invalid_probe")
    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
        streams = obj["streams"]
        require(type(streams) is list and 0 < len(streams) <= 8, "invalid_streams")
        audio = [item for item in streams if item.get("codec_type") == "audio"]
        require(len(audio) == 1 and audio[0].get("codec_name") == "aac", "audio_stream_denied")
        idx = audio[0]["index"]
        require(type(idx) is int and 0 <= idx <= 7, "audio_stream_denied")
        # A zero media and audio origin is required for this initial mapping.
        require(Decimal(obj["format"]["start_time"]) == 0 and
                Decimal(audio[0]["start_time"]) == 0, "timeline_origin_denied")
        duration = Decimal(obj["format"]["duration"])
        require(duration.is_finite() and duration >= 60, "source_duration_denied")
        return idx
    except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation, RecursionError):
        raise SmokeError("invalid_probe") from None


def decode(fd):
    source = f"/proc/self/fd/{fd}"
    options = ["-protocol_whitelist", "file,pipe", "-f", "mov", "-enable_drefs", "0",
               "-use_absolute_path", "0"]
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        probe = subprocess.run(
            ["/usr/bin/ffprobe", "-v", "error", *options,
             "-show_entries", "format=start_time,duration:stream=index,codec_type,codec_name,start_time",
             "-of", "json", source], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, pass_fds=(fd,), timeout=25, check=True).stdout
        idx = parse_probe(probe)
        os.lseek(fd, 0, os.SEEK_SET)
        pcm = subprocess.run(
            ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
             "-xerror", "-err_detect", "explode", "-threads", "1", *options,
             "-i", source, "-map", f"0:{idx}", "-vn", "-sn", "-dn", "-t", "60",
             "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            pass_fds=(fd,), timeout=45, check=True).stdout
    except (subprocess.SubprocessError, OSError):
        raise SmokeError("decoder_failed") from None
    require(0 < len(pcm) <= MAX_SAMPLES * 2 and len(pcm) % 2 == 0,
            "invalid_decoded_audio")
    return pcm, idx


def validate_result(raw, bound):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_RESULT, "invalid_result")
    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise SmokeError("invalid_result") from None
    require(type(obj) is dict and set(obj) == {"result", "admission", "request_key",
            "audio_sha256", "samples", "audio_stream_index", "segments", "model_load_ms",
            "inference_ms", "peak_rss_kib", "execution_authorized"}, "invalid_result")
    require(obj["result"] == "untrusted_local_transcript_candidate" and
            canonical(obj["admission"]) == canonical(bound) and
            obj["request_key"] == digest(canonical(bound)) and
            obj["execution_authorized"] is False, "result_binding_denied")
    require(hex_digest(obj["audio_sha256"]) and type(obj["samples"]) is int and
            0 < obj["samples"] <= MAX_SAMPLES, "invalid_audio_identity")
    require(type(obj["audio_stream_index"]) is int and 0 <= obj["audio_stream_index"] <= 7,
            "invalid_audio_identity")
    for key in ("model_load_ms", "inference_ms", "peak_rss_kib"):
        require(type(obj[key]) is int and obj[key] > 0, "invalid_metrics")
    segments = obj["segments"]
    require(type(segments) is list and len(segments) <= 128, "invalid_segments")
    end = 0
    for seg in segments:
        require(type(seg) is dict and set(seg) == {"start_ms", "end_ms", "text"}, "invalid_segments")
        a, b, text = seg["start_ms"], seg["end_ms"], seg["text"]
        require(type(a) is int and type(b) is int and end <= a < b <= obj["samples"] * 1000 // 16000,
                "invalid_timing")
        require(type(text) is str and 0 < len(text) <= 4096 and text.strip() and
                not any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF
                        for c in text), "invalid_text")
        end = b
    return obj


def child(args, bound):
    resource.setrlimit(resource.RLIMIT_AS, (6 * 1024**3, 6 * 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (240, 245))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_SOURCE, MAX_SOURCE))
    lock = (ROOT / "requirements-linux-x86_64-cp312.lock").read_bytes()
    require(digest(lock) == LOCK_SHA256, "lock_mismatch")
    for line in lock.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = LOCK_LINE.fullmatch(line)
        require(match is not None and version(match[1]) == match[2], "environment_mismatch")
    verify_model_directory(args.model_directory, (ROOT / "model-manifest.json").read_bytes(),
                           MANIFEST_SHA256)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", OMP_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1", UCX_VFS_ENABLE="n")
    with sealed_source(args.source, args.expected_sha256, args.expected_size) as fd:
        pcm, idx = decode(fd)
    import numpy as np
    import ctranslate2
    from faster_whisper import WhisperModel
    require("int8" in ctranslate2.get_supported_compute_types("cpu"), "int8_unavailable")
    start = time.monotonic()
    model = WhisperModel(str(args.model_directory.absolute()), device="cpu", compute_type="int8",
                         cpu_threads=1, num_workers=1, local_files_only=True)
    load = max(1, round((time.monotonic() - start) * 1000))
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    start = time.monotonic()
    segments, _ = model.transcribe(samples, language="en", beam_size=1, vad_filter=False,
                                  condition_on_previous_text=False, temperature=0)
    output = []
    duration = len(samples) * 1000 // 16000
    for seg in segments:
        require(len(output) < 128 and math.isfinite(seg.start) and math.isfinite(seg.end),
                "invalid_timing")
        a, b = round(seg.start * 1000), round(seg.end * 1000)
        require(0 <= a < b <= duration, "invalid_timing")
        output.append({"start_ms": a, "end_ms": b, "text": seg.text.strip()})
    return {"result": "untrusted_local_transcript_candidate", "admission": bound,
            "request_key": digest(canonical(bound)), "audio_sha256": digest(pcm),
            "samples": len(samples), "audio_stream_index": idx, "segments": output,
            "model_load_ms": load, "inference_ms": max(1, round((time.monotonic()-start)*1000)),
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "execution_authorized": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_directory", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--host-netns", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--expected-size", type=int, required=True)
    parser.add_argument("--owner-authorized-local-pilot", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        require(args.owner_authorized_local_pilot, "owner_attestation_required")
        require_isolation(args.host_netns)
        require(sys.version_info[:2] == (3, 12) and sys.prefix != sys.base_prefix,
                "environment_mismatch")
        bound = admission(args.expected_sha256, args.expected_size)
        if args.child:
            result = child(args, bound)
        else:
            result = validate_result(run_bounded(
                [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--child"],
                timeout=360, limit=MAX_RESULT), bound)
        # Only the successful validated candidate reaches stdout of the parent.
        print(canonical(result).decode("ascii"))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"result": "cancelled", "execution_authorized": False}))
        return 1
    except Exception as exc:
        print(json.dumps({"result": "failed", "code": str(exc) if type(exc) is SmokeError
                          else "worker_failure", "execution_authorized": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
