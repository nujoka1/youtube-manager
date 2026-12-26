"""Bounded full-source development transcript and SRT candidate; no publishing."""
import argparse
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import html
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import resource
import re
import subprocess
import sys
import time

from checkpoints import CheckpointStore
from media_pilot import (MAX_SOURCE, canonical, digest, hex_digest, parse_probe,
                         sealed_source)
from probe import ROOT, LOCK_LINE, LOCK_SHA256, MANIFEST_SHA256, verify_model_directory
from synthetic_smoke import SmokeError, require, require_isolation, run_bounded, unique_pairs

RATE = 16000
CHUNK = 60 * RATE
MAX_DURATION_MS = 900_000
MAX_SAMPLES = 900 * RATE
MAX_RESULT = 2 * 1024 * 1024
CONFIG = {"schema_version": 1, "language": "en", "sample_rate": RATE,
          "chunk_samples": CHUNK, "overlap_samples": 0, "end_frame_tolerance_ms": 20,
          "compute_type": "int8",
          "device": "cpu", "cpu_threads": 1, "num_workers": 1, "beam_size": 1,
          "vad_filter": False, "condition_on_previous_text": False, "temperature": 0,
          "decoder": "ffmpeg-mov-aac-pcm-s16le"}


def admission(sha, size, duration_ms):
    require(hex_digest(sha), "invalid_source_digest")
    require(type(size) is int and 0 < size <= MAX_SOURCE, "source_size_denied")
    require(type(duration_ms) is int and 60000 <= duration_ms <= MAX_DURATION_MS,
            "source_duration_denied")
    return {"schema_version": 1, "scope": "owner_attested_full_local_pilot_only",
            "source_sha256": sha, "source_size": size, "expected_duration_ms": duration_ms,
            "model_manifest_sha256": MANIFEST_SHA256, "dependency_lock_sha256": LOCK_SHA256,
            "configuration_sha256": digest(canonical(CONFIG)), "execution_authorized": False}


def parse_full_probe(raw, expected_duration_ms):
    idx = parse_probe(raw)
    try:
        duration = Decimal(json.loads(raw, object_pairs_hook=unique_pairs)["format"]["duration"])
        actual = int((duration * 1000).to_integral_value(rounding=ROUND_HALF_UP))
        require(actual == expected_duration_ms and actual <= MAX_DURATION_MS,
                "source_duration_mismatch")
        return idx
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
        raise SmokeError("invalid_probe") from None


def check_sample_count(samples, expected_duration_ms):
    require(type(samples) is int and 0 < samples <= MAX_SAMPLES, "invalid_audio_identity")
    # Allow at most 1 second container/audio end mismatch; larger truncation is denied.
    require(abs(samples * 1000 - expected_duration_ms * RATE) <= 1000 * RATE,
            "audio_duration_mismatch")


def decode_full(fd, duration_ms):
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
        idx = parse_full_probe(probe, duration_ms)
        os.lseek(fd, 0, os.SEEK_SET)
        pcm = subprocess.run(
            ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
             "-xerror", "-err_detect", "explode", "-threads", "1", *options,
             "-i", source, "-map", f"0:{idx}", "-vn", "-sn", "-dn", "-t", "900",
             "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            pass_fds=(fd,), timeout=120, check=True).stdout
    except (subprocess.SubprocessError, OSError):
        raise SmokeError("decoder_failed") from None
    require(len(pcm) % 2 == 0, "invalid_decoded_audio")
    check_sample_count(len(pcm)//2, duration_ms)
    return pcm, idx


def windows(samples):
    require(type(samples) is int and 0 < samples <= MAX_SAMPLES, "invalid_audio_identity")
    return [(start, min(start+CHUNK, samples)) for start in range(0, samples, CHUNK)]


def validate_result(raw, bound):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_RESULT, "invalid_result")
    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise SmokeError("invalid_result") from None
    require(type(obj) is dict and set(obj) == {"result", "admission", "request_key",
            "audio_sha256", "samples", "audio_stream_index", "chunks",
            "model_load_ms", "inference_ms", "peak_rss_kib", "execution_authorized"},
            "invalid_result")
    require(obj["result"] == "untrusted_full_local_transcript_candidate" and
            canonical(obj["admission"]) == canonical(bound) and
            obj["request_key"] == digest(canonical(bound)) and
            obj["execution_authorized"] is False, "result_binding_denied")
    require(hex_digest(obj["audio_sha256"]), "invalid_audio_identity")
    check_sample_count(obj["samples"], bound["expected_duration_ms"])
    require(type(obj["audio_stream_index"]) is int and 0 <= obj["audio_stream_index"] <= 7,
            "invalid_audio_identity")
    for key in ("model_load_ms", "inference_ms", "peak_rss_kib"):
        require(type(obj[key]) is int and obj[key] > 0, "invalid_metrics")
    chunks = obj["chunks"]
    expected = windows(obj["samples"])
    require(type(chunks) is list and len(chunks) == len(expected), "chunk_coverage_denied")
    for i, (chunk, (a, b)) in enumerate(zip(chunks, expected)):
        validate_chunk(chunk, i, a, b)
    return obj


def validate_chunk(chunk, i, a, b):
    require(type(chunk) is dict and set(chunk) == {"index", "start_sample",
            "end_sample", "pcm_sha256", "segments"}, "invalid_chunk")
    require(type(chunk["index"]) is int and chunk["index"] == i and
            type(chunk["start_sample"]) is int and chunk["start_sample"] == a and
            type(chunk["end_sample"]) is int and chunk["end_sample"] == b and
            hex_digest(chunk["pcm_sha256"]), "chunk_coverage_denied")
    segments = chunk["segments"]
    require(type(segments) is list and len(segments) <= 128, "invalid_segments")
    prior = a * 1000 // RATE
    for seg in segments:
        require(type(seg) is dict and set(seg) == {"start_ms", "end_ms", "text"},
                "invalid_segments")
        start, end, text = seg["start_ms"], seg["end_ms"], seg["text"]
        require(type(start) is int and type(end) is int and prior <= start < end
                <= b*1000//RATE, "invalid_timing")
        require(type(text) is str and 0 < len(text) <= 4096 and text.strip() and
                not any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF
                        for c in text), "invalid_text")
        prior = end


def stamp(ms):
    seconds, millis = divmod(ms, 1000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def render_srt(candidate):
    blocks = []
    for chunk in candidate["chunks"]:
        for seg in chunk["segments"]:
            blocks.append(f"{len(blocks)+1}\n{stamp(seg['start_ms'])} --> {stamp(seg['end_ms'])}\n"
                          + html.escape(seg["text"], quote=False))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


# Fixed diagnostics only. No exception messages, media paths or transcript
# fragments from a failed child are forwarded to the operator.
SAFE_CODES = frozenset({
    "worker_failure", "owner_attestation_required", "root_denied",
    "network_namespace_denied", "invalid_host_namespace", "privilege_denied",
    "network_interface_denied", "environment_mismatch", "lock_mismatch",
    "invalid_source_digest", "source_size_denied", "source_duration_denied",
    "source_identity_denied", "source_digest_mismatch", "source_changed",
    "snapshot_write_failed", "snapshot_seal_failed", "snapshot_digest_mismatch",
    "source_io_failure", "unsupported_platform", "invalid_probe", "invalid_streams",
    "audio_stream_denied", "timeline_origin_denied", "source_duration_mismatch",
    "decoder_failed", "invalid_decoded_audio", "audio_duration_mismatch",
    "invalid_audio_identity", "int8_unavailable", "invalid_timing",
    "invalid_text", "invalid_segments", "invalid_result", "invalid_chunk",
    "checkpoint_directory_denied", "checkpoint_io_failure", "checkpoint_file_denied",
    "checkpoint_binding_denied", "checkpoint_changed", "checkpoint_invalid",
    "chunk_coverage_denied", "result_binding_denied", "invalid_metrics",
})
STAGE = re.compile(r"(?:startup|environment|model_verify|decode|model_load|inference|finalize|chunk_(?:[0-9]|1[0-4]))")


def safe_failure(status, raw):
    if status < 0:
        return f"child_signal_{-status}"
    if status != 1 or len(raw) > 4096:
        return "child_failed"
    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
        if (type(obj) is dict and set(obj) == {"result", "code", "stage", "execution_authorized"}
                and obj["result"] == "failed" and obj["execution_authorized"] is False
                and type(obj["code"]) is str and obj["code"] in SAFE_CODES
                and type(obj["stage"]) is str and STAGE.fullmatch(obj["stage"])):
            return obj["stage"] + "." + obj["code"]
    except (ValueError, TypeError, RecursionError, SmokeError):
        pass
    return "child_failed"


def validate_decode_diagnostic(raw, bound):
    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, RecursionError):
        raise SmokeError("invalid_result") from None
    require(type(obj) is dict and set(obj) == {"result", "admission", "audio_sha256",
            "samples", "audio_stream_index", "execution_authorized"}, "invalid_result")
    require(obj["result"] == "decode_verified_only" and
            canonical(obj["admission"]) == canonical(bound) and
            obj["execution_authorized"] is False and hex_digest(obj["audio_sha256"]),
            "result_binding_denied")
    check_sample_count(obj["samples"], bound["expected_duration_ms"])
    require(type(obj["audio_stream_index"]) is int and 0 <= obj["audio_stream_index"] <= 7,
            "invalid_audio_identity")
    return obj


def child(args, bound):
    args.stage = "environment"
    resource.setrlimit(resource.RLIMIT_AS, (6*1024**3, 6*1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (1600, 1605))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_SOURCE, MAX_SOURCE))
    lock = (ROOT / "requirements-linux-x86_64-cp312.lock").read_bytes()
    require(digest(lock) == LOCK_SHA256, "lock_mismatch")
    for line in lock.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = LOCK_LINE.fullmatch(line)
        require(match is not None and version(match[1]) == match[2], "environment_mismatch")
    args.stage = "model_verify"
    verify_model_directory(args.model_directory, (ROOT/"model-manifest.json").read_bytes(),
                           MANIFEST_SHA256)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", OMP_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1", UCX_VFS_ENABLE="n")
    args.stage = "decode"
    with sealed_source(args.source, args.expected_sha256, args.expected_size) as fd:
        pcm, idx = decode_full(fd, args.expected_duration_ms)
    if args.decode_only:
        return {"result": "decode_verified_only", "admission": bound,
                "audio_sha256": digest(pcm), "samples": len(pcm)//2,
                "audio_stream_index": idx, "execution_authorized": False}
    args.stage = "model_load"
    import numpy as np
    import ctranslate2
    from faster_whisper import WhisperModel
    require("int8" in ctranslate2.get_supported_compute_types("cpu"), "int8_unavailable")
    start = time.monotonic()
    model = WhisperModel(str(args.model_directory.absolute()), device="cpu", compute_type="int8",
                         cpu_threads=1, num_workers=1, local_files_only=True)
    load = max(1, round((time.monotonic()-start)*1000))
    start = time.monotonic()
    chunks = []
    samples = len(pcm)//2
    audio_sha = digest(pcm)
    request_key = digest(canonical(bound))
    args.stage = "inference"
    with (CheckpointStore(args.checkpoint_dir) if args.checkpoint_dir else nullcontext(None)) as store:
        for i, (a, b) in enumerate(windows(samples)):
            args.stage = f"chunk_{i}"
            raw = pcm[2*a:2*b]
            pcm_sha = digest(raw)
            if store is not None:
                cached = store.read(i, request_key, audio_sha, pcm_sha,
                                    lambda item: validate_chunk(item, i, a, b))
                if cached is not None:
                    chunks.append(cached)
                    continue
            data = np.frombuffer(raw, dtype="<i2").astype(np.float32)/32768
            segments, _ = model.transcribe(data, language="en", beam_size=1, vad_filter=False,
                                          condition_on_previous_text=False, temperature=0)
            entries = []
            origin = a*1000//RATE
            duration = (b-a)*1000//RATE
            for seg in segments:
                require(len(entries) < 128 and math.isfinite(seg.start) and math.isfinite(seg.end),
                        "invalid_timing")
                aa, bb = round(seg.start*1000), round(seg.end*1000)
                # Whisper's final frame may be rounded one frame beyond the PCM.
                # Clip only <=20 ms boundary excess, preserving the measured PCM end.
                if duration < bb <= duration+20:
                    bb = duration
                require(0 <= aa < bb <= duration, "invalid_timing")
                entries.append({"start_ms": origin+aa, "end_ms": origin+bb, "text": seg.text.strip()})
            item = {"index": i, "start_sample": a, "end_sample": b,
                    "pcm_sha256": pcm_sha, "segments": entries}
            validate_chunk(item, i, a, b)
            if store is not None:
                store.write(i, request_key, audio_sha, item)
            chunks.append(item)
    args.stage = "finalize"
    return {"result": "untrusted_full_local_transcript_candidate", "admission": bound,
            "request_key": digest(canonical(bound)), "audio_sha256": digest(pcm),
            "samples": samples, "audio_stream_index": idx, "chunks": chunks,
            "model_load_ms": load, "inference_ms": max(1, round((time.monotonic()-start)*1000)),
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "execution_authorized": False}


def common(parser):
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--expected-size", type=int, required=True)
    parser.add_argument("--expected-duration-ms", type=int, required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("model_directory", type=Path)
    run.add_argument("source", type=Path)
    run.add_argument("--host-netns", required=True)
    run.add_argument("--owner-authorized-full-local-pilot", action="store_true")
    run.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    run.add_argument("--decode-only", action="store_true", help="verify entire PCM without ASR")
    run.add_argument("--checkpoint-dir", type=Path, help="existing owner-private mode 0700 directory")
    common(run)
    export = sub.add_parser("srt")
    export.add_argument("candidate", type=Path)
    common(export)
    args = parser.parse_args()
    args.stage = "startup"
    try:
        bound = admission(args.expected_sha256, args.expected_size, args.expected_duration_ms)
        if args.command == "srt":
            with args.candidate.open("rb") as source:
                candidate = validate_result(source.read(MAX_RESULT+1), bound)
            sys.stdout.write(render_srt(candidate))
            return 0
        require(args.owner_authorized_full_local_pilot, "owner_attestation_required")
        require_isolation(args.host_netns)
        require(sys.version_info[:2] == (3, 12) and sys.prefix != sys.base_prefix,
                "environment_mismatch")
        if args.child:
            result = child(args, bound)
        else:
            raw = run_bounded(
                [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--child"],
                timeout=180 if args.decode_only else 1800, limit=MAX_RESULT,
                failure_handler=safe_failure)
            result = (validate_decode_diagnostic(raw, bound) if args.decode_only
                      else validate_result(raw, bound))
        print(canonical(result).decode("ascii"))
        return 0
    except KeyboardInterrupt:
        if args.command == "run":
            print(json.dumps({"result": "cancelled", "execution_authorized": False}))
        return 1
    except Exception as exc:
        code = str(exc) if type(exc) is SmokeError else "worker_failure"
        if args.command == "run":
            failure = {"result": "failed", "code": code, "execution_authorized": False}
            if args.child:
                failure["code"] = code if code in SAFE_CODES else "worker_failure"
                failure["stage"] = args.stage
            print(json.dumps(failure))
        else:
            print(code, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
