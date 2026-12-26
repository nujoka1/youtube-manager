"""Isolated synthetic-speech smoke test. No user media, persistence or publishing."""
import argparse
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import resource
import selectors
import signal
import subprocess
import sys
import time

from probe import (ROOT, LOCK_SHA256, LOCK_LINE, MANIFEST_SHA256,
                   verify_model_directory)

REFERENCE = "The local transcription system is ready for a controlled test."
MAX_OUTPUT = 65536
TIMEOUT = 180


class SmokeError(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise SmokeError(code)


def require_isolation(host_netns):
    require(os.geteuid() != 0, "root_denied")
    require(os.readlink("/proc/self/ns/net") != host_netns, "network_namespace_denied")
    require(host_netns.startswith("net:["), "invalid_host_namespace")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    require(int(status["CapEff"].strip(), 16) == 0 and status["NoNewPrivs"].strip() == "1",
            "privilege_denied")
    interfaces = {line.split(":", 1)[0].strip()
                  for line in Path("/proc/net/dev").read_text().splitlines() if ":" in line}
    require(interfaces == {"lo"}, "network_interface_denied")


def run_bounded(command, timeout=TIMEOUT, limit=MAX_OUTPUT, failure_handler=None):
    """Run fixed child with an absolute deadline and bounded captured output."""
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    finished = False
    try:
        data = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                require(remaining > 0, "timeout")
                require(bool(selector.select(remaining)), "timeout")
                chunk = os.read(proc.stdout.fileno(), min(4096, limit - len(data) + 1))
                if not chunk:
                    break
                data.extend(chunk)
                require(len(data) <= limit, "output_limit")
        remaining = deadline - time.monotonic()
        require(remaining > 0, "timeout")
        try:
            code = proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            raise SmokeError("timeout") from None
        finished = True
        if code != 0:
            # Only an explicitly supplied caller-specific sanitizing handler
            # may inspect failed output. Never expose it by default.
            if failure_handler is not None:
                raise SmokeError(failure_handler(code, bytes(data)))
            raise SmokeError("child_failed")
        return bytes(data)
    finally:
        if not finished:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        proc.stdout.close()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "invalid_result")
        result[key] = value
    return result


def validate_result(payload):
    require(type(payload) is bytes and 0 < len(payload) <= MAX_OUTPUT, "invalid_result")
    try:
        result = json.loads(payload, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise SmokeError("invalid_result") from None
    require(type(result) is dict and set(result) == {
        "result", "reference", "segments", "audio_sha256", "samples",
        "peak_rss_kib", "elapsed_ms", "execution_authorized"}, "invalid_result")
    require(result["result"] == "synthetic_transcription" and result["reference"] == REFERENCE
            and result["execution_authorized"] is False, "invalid_result")
    require(type(result["samples"]) is int and 0 < result["samples"] <= 128000, "invalid_result")
    require(type(result["audio_sha256"]) is str and len(result["audio_sha256"]) == 64
            and all(c in "0123456789abcdef" for c in result["audio_sha256"]), "invalid_result")
    for key in ("peak_rss_kib", "elapsed_ms"):
        require(type(result[key]) is int and result[key] > 0, "invalid_result")
    segments = result["segments"]
    require(type(segments) is list and len(segments) <= 32, "invalid_result")
    prior = 0
    for item in segments:
        require(type(item) is dict and set(item) == {"start_ms", "end_ms", "text"},
                "invalid_result")
        start, end, value = item["start_ms"], item["end_ms"], item["text"]
        require(type(start) is int and type(end) is int and prior <= start < end
                <= result["samples"] * 1000 // 16000, "invalid_result")
        require(type(value) is str and 0 < len(value) <= 1024 and value.strip()
                and not any(ord(c) < 32 or 127 <= ord(c) <= 159
                            or 0xD800 <= ord(c) <= 0xDFFF for c in value), "invalid_result")
        prior = end
    return result


def child(model_dir):
    # Conservative pilot bounds; RLIMIT_AS is address space, not measured RSS.
    resource.setrlimit(resource.RLIMIT_AS, (6 * 1024**3, 6 * 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (120, 125))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    lock = (ROOT / "requirements-linux-x86_64-cp312.lock").read_bytes()
    require(hashlib.sha256(lock).hexdigest() == LOCK_SHA256, "lock_mismatch")
    for line in lock.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = LOCK_LINE.fullmatch(line)
        require(match is not None and version(match[1]) == match[2], "environment_mismatch")
    verify_model_directory(model_dir, (ROOT / "model-manifest.json").read_bytes(), MANIFEST_SHA256)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", OMP_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1", UCX_VFS_ENABLE="n")
    # Only a hardcoded, original synthetic sentence. No path supplied by a user
    # is decoded. FFmpeg output is raw 16 kHz mono PCM and bounded by duration.
    audio = subprocess.run(
        ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "flite=text=" + REFERENCE,
         "-af", "apad", "-t", "8", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=20, check=True).stdout
    require(0 < len(audio) <= 256000 and len(audio) % 2 == 0, "invalid_synthetic_audio")
    import numpy as np
    import ctranslate2
    from faster_whisper import WhisperModel
    require("int8" in ctranslate2.get_supported_compute_types("cpu"), "int8_unavailable")
    start = time.monotonic()
    model = WhisperModel(str(model_dir.absolute()), device="cpu", compute_type="int8",
                         cpu_threads=1, num_workers=1, local_files_only=True)
    pcm = np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768
    segments, _ = model.transcribe(pcm, language="en", beam_size=1, vad_filter=False,
                                  condition_on_previous_text=False, temperature=0)
    output = []
    duration = len(pcm) * 1000 // 16000
    for segment in segments:
        require(len(output) < 32 and math.isfinite(segment.start) and math.isfinite(segment.end),
                "invalid_timing")
        a, b = round(segment.start * 1000), round(segment.end * 1000)
        # Do not invent or silently clip out-of-range timing.
        require(0 <= a < b <= duration, "invalid_timing")
        output.append({"start_ms": a, "end_ms": b, "text": segment.text.strip()})
    return {"result": "synthetic_transcription", "reference": REFERENCE, "segments": output,
            "audio_sha256": hashlib.sha256(audio).hexdigest(), "samples": len(pcm),
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "elapsed_ms": max(1, round((time.monotonic() - start) * 1000)),
            "execution_authorized": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_directory", type=Path)
    parser.add_argument("--host-netns", required=True)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        require_isolation(args.host_netns)
        require(sys.version_info[:2] == (3, 12) and sys.prefix != sys.base_prefix,
                "environment_mismatch")
        if args.child:
            result = child(args.model_directory)
        else:
            result = validate_result(run_bounded(
                [sys.executable, str(Path(__file__).resolve()), str(args.model_directory),
                 "--host-netns", args.host_netns, "--child"]))
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"result": "cancelled", "execution_authorized": False}))
        return 1
    except Exception as exc:
        # Do not expose native exception text or partially generated transcript.
        code = str(exc) if type(exc) is SmokeError else "worker_failure"
        print(json.dumps({"result": "failed", "code": code, "execution_authorized": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
