"""Explicit, non-operational CPU model-load smoke probe; never accepts audio."""
import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import sys

from youtube_manager.model_integrity import verify_model_directory

ROOT = Path(__file__).resolve().parent
MANIFEST_SHA256 = "afc88f139eab83f2a44f37b986deb61b89dea29808e933cc852af4d2fa526013"
LOCK_SHA256 = "f34a27f4b8d051814e762a9f3de365397e91270a83f4f92c5940fc878e6b279b"
LOCK_LINE = re.compile(r"([a-z0-9-]+)==([^ ]+) --hash=sha256:[0-9a-f]{64}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_directory", type=Path)
    args = parser.parse_args()
    if (sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12)
            or platform.system() != "Linux" or platform.machine() != "x86_64"
            or sys.prefix == sys.base_prefix):
        parser.error("requires separate CPython 3.12 Linux x86-64 virtual environment")
    if platform.libc_ver()[0] != "glibc" or tuple(map(int, platform.libc_ver()[1].split("."))) < (2, 28):
        parser.error("requires glibc 2.28 or later")
    lock = (ROOT / "requirements-linux-x86_64-cp312.lock").read_bytes()
    if hashlib.sha256(lock).hexdigest() != LOCK_SHA256:
        parser.error("lock integrity mismatch")
    for line in lock.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = LOCK_LINE.fullmatch(line)
        if match is None or version(match[1]) != match[2]:
            parser.error("candidate environment version mismatch")
    evidence = verify_model_directory(args.model_directory,
                                      (ROOT / "model-manifest.json").read_bytes(),
                                      MANIFEST_SHA256)
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", OMP_NUM_THREADS="1",
                      UCX_VFS_ENABLE="n")
    # Separate from the installed application and fixture validation gate.
    import ctranslate2
    from faster_whisper import WhisperModel
    if "int8" not in ctranslate2.get_supported_compute_types("cpu"):
        parser.error("CPU int8 unavailable; no automatic fallback")
    model = WhisperModel(str(args.model_directory.absolute()), device="cpu",
                         compute_type="int8", cpu_threads=1, num_workers=1,
                         local_files_only=True)
    # Keep reference through scope; no transcribe or decoding call.
    print(json.dumps({"result": "model_loaded", "manifest_sha256": evidence.manifest_sha256,
                      "verified_files": evidence.verified_files,
                      "verified_bytes": evidence.verified_bytes,
                      "cpu_compute_type": "int8", "audio_processed": False,
                      "execution_authorized": False}))
    del model


if __name__ == "__main__":
    main()
