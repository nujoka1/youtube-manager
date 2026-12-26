"""Offline integrity check for a pinned local ASR model directory.

A successful check is evidence about bytes read, not authorization or a
guarantee that a later model loader will read the same bytes.
"""
from dataclasses import dataclass
import hashlib
import json
import os
import re
import stat

REPOSITORY = "Systran/faster-whisper-small.en"
FILES = frozenset({"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"})
MAX_MANIFEST_BYTES = 8192
MAX_MODEL_BYTES = 1024 * 1024 * 1024
_DIGEST = re.compile(r"[a-f0-9]{64}", re.ASCII)
_REVISION = re.compile(r"[a-f0-9]{40}", re.ASCII)


class ModelIntegrityError(ValueError):
    pass


def _require(condition, code):
    if not condition:
        raise ModelIntegrityError(code)


def _match(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate_key")
        result[key] = value
    return result


def _keys(value, keys):
    _require(type(value) is dict and set(value) == set(keys), "invalid_fields")


@dataclass(frozen=True, slots=True)
class ModelFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ModelManifest:
    revision: str
    manifest_sha256: str
    files: tuple[ModelFile, ...]


@dataclass(frozen=True, slots=True)
class ModelIntegrityEvidence:
    manifest_sha256: str
    verified_files: int
    verified_bytes: int

    @property
    def execution_authorized(self):
        return False


def parse_model_manifest(payload, expected_sha256):
    """Require an independently supplied, exact raw-manifest trust anchor."""
    _require(type(payload) is bytes and 0 < len(payload) <= MAX_MANIFEST_BYTES,
             "invalid_manifest_size")
    _require(_match(_DIGEST, expected_sha256), "invalid_anchor")
    _require(hashlib.sha256(payload).hexdigest() == expected_sha256, "manifest_mismatch")
    try:
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique)
    except ModelIntegrityError:
        raise
    except (ValueError, RecursionError):
        raise ModelIntegrityError("invalid_json") from None
    _keys(obj, ("schema_version", "repository", "revision", "license", "files"))
    _require(type(obj["schema_version"]) is int and obj["schema_version"] == 1,
             "invalid_schema")
    _require(obj["repository"] == REPOSITORY and obj["license"] == "MIT",
             "invalid_identity")
    _require(_match(_REVISION, obj["revision"]), "invalid_revision")
    rows = obj["files"]
    _require(type(rows) is list and len(rows) == len(FILES), "invalid_file_set")
    files = []
    names = set()
    total = 0
    for row in rows:
        _keys(row, ("name", "size", "sha256"))
        name = row["name"]
        _require(type(name) is str and name in FILES and name not in names, "invalid_file_set")
        names.add(name)
        size = row["size"]
        _require(type(size) is int and 0 < size <= MAX_MODEL_BYTES, "invalid_file_size")
        total += size
        _require(total <= MAX_MODEL_BYTES, "invalid_file_size")
        _require(_match(_DIGEST, row["sha256"]), "invalid_file_digest")
        files.append(ModelFile(name, size, row["sha256"]))
    return ModelManifest(obj["revision"], expected_sha256, tuple(sorted(files, key=lambda f: f.name)))


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def verify_model_directory(directory, payload, expected_sha256):
    """Check exact file set using Linux directory-relative, no-follow opens.

    Caller must provide a private, trusted directory on a local filesystem.
    No engine is loaded. The caller must prevent replacement after verification.
    """
    manifest = parse_model_manifest(payload, expected_sha256)
    _require(all(hasattr(os, name) for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")),
             "unsupported_platform")
    root_fd = None
    try:
        root_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        _require(set(os.listdir(root_fd)) == FILES, "invalid_file_set")
        identities = {}
        for file in manifest.files:
            fd = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
            try:
                before = os.fstat(fd)
                _require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                         "nonregular_file")
                _require(before.st_size == file.size, "file_size_mismatch")
                digest = hashlib.sha256()
                count = 0
                while True:
                    block = os.read(fd, min(1024 * 1024, file.size - count + 1))
                    if not block:
                        break
                    count += len(block)
                    _require(count <= file.size, "file_size_mismatch")
                    digest.update(block)
                _require(count == file.size, "file_size_mismatch")
                _require(_identity(before) == _identity(os.fstat(fd)), "file_changed")
                _require(digest.hexdigest() == file.sha256, "file_digest_mismatch")
                identities[file.name] = _identity(before)
            finally:
                os.close(fd)
        _require(set(os.listdir(root_fd)) == FILES, "invalid_file_set")
        for name, expected in identities.items():
            _require(_identity(os.stat(name, dir_fd=root_fd, follow_symlinks=False)) == expected,
                     "file_changed")
        _require(_identity(os.stat(directory, follow_symlinks=False)) ==
                 _identity(os.fstat(root_fd)), "directory_changed")
    except (OSError, NotImplementedError, TypeError, ValueError) as exc:
        if isinstance(exc, ModelIntegrityError):
            raise
        raise ModelIntegrityError("model_io_failure") from None
    finally:
        if root_fd is not None:
            os.close(root_fd)
    return ModelIntegrityEvidence(manifest.manifest_sha256, len(manifest.files),
                                  sum(file.size for file in manifest.files))
