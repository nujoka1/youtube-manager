"""Offline, Linux fixture-only byte intake; no media decoding or DB admission."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import time

_CHUNK = 1024 * 1024
_MAX = 2**63 - 1
_MARKER = b"ytm-isolated-intake-fixture-v1\n"
_NAME = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\.(mp4|mov|mkv|webm)", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_PART = re.compile(r"part-[0-9a-f]{32}", re.ASCII)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class IntakeError(RuntimeError):
    """Bounded reason code, no raw local paths or content."""


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


@dataclass(frozen=True)
class Limits:
    max_bytes: int
    reserve_bytes: int
    scan_limit: int = 1000

    def __post_init__(self):
        if (not _integer(self.max_bytes, 1, _MAX)
                or not _integer(self.reserve_bytes, 0, _MAX)
                or not _integer(self.scan_limit, 1, 10000)):
            raise IntakeError("invalid_limits")


@dataclass(frozen=True)
class Completion:
    ready_name: str
    byte_count: int
    sha256: str

    def __post_init__(self):
        if (not isinstance(self.ready_name, str) or not _NAME.fullmatch(self.ready_name)
                or not _integer(self.byte_count, 1, _MAX) or not _digest(self.sha256)):
            raise IntakeError("invalid_completion")


@dataclass(frozen=True)
class StoredObject:
    sha256: str
    byte_count: int
    storage_ref: str
    reused: bool


@dataclass(frozen=True)
class RecoveryReport:
    object_digests: tuple[str, ...]
    temporary_count: int
    unexpected_count: int
    truncated: bool


@contextmanager
def _fd(descriptor):
    try:
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _open_directory(path: Path):
    # Do not resolve away symlinks. Walk every component by descriptor.
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise IntakeError("invalid_root")
    with ExitStack() as stack:
        current = stack.enter_context(_fd(os.open("/", _DIR_FLAGS)))
        for part in path.parts[1:]:
            current = stack.enter_context(_fd(os.open(part, _DIR_FLAGS, dir_fd=current)))
        yield current


def _private_directory(fd):
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise IntakeError("unsafe_directory")


def _regular(fd, *, private=False, links=1):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or (links is not None and info.st_nlink != links)
            or info.st_mode & 0o022
            or (private and stat.S_IMODE(info.st_mode) != 0o600)):
        raise IntakeError("unsafe_file")
    return info


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        count = os.write(fd, view)
        if count <= 0:
            raise IntakeError("short_write")
        view = view[count:]


def initialize_fixture_root(root: Path):
    """Create a fresh private fixture root; never adopt existing directories."""
    if (not isinstance(root, Path) or not root.is_absolute() or ".." in root.parts
            or not root.name.startswith("synthetic-") or len(root.name) > 128):
        raise IntakeError("invalid_root")
    try:
        with _open_directory(root.parent) as parent:
            os.mkdir(root.name, mode=0o700, dir_fd=parent)
            with _fd(os.open(root.name, _DIR_FLAGS, dir_fd=parent)) as root_fd:
                _private_directory(root_fd)
                for name in ("staging", "ready", "parts", "sha256"):
                    os.mkdir(name, mode=0o700, dir_fd=root_fd)
                    with _fd(os.open(name, _DIR_FLAGS, dir_fd=root_fd)) as sub:
                        _private_directory(sub)
                        os.fsync(sub)
                with _fd(os.open("fixture.marker", os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                 os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=root_fd)) as marker:
                    _write_all(marker, _MARKER)
                    os.fsync(marker)
                os.fsync(root_fd)
            os.fsync(parent)
    except OSError:
        raise IntakeError("fixture_initialization_failed") from None


@contextmanager
def _locked(root):
    if not isinstance(root, Path) or not root.name.startswith("synthetic-"):
        raise IntakeError("invalid_root")
    try:
        with _open_directory(root) as root_fd, ExitStack() as stack:
            _private_directory(root_fd)
            marker = stack.enter_context(_fd(os.open("fixture.marker", _FILE_FLAGS, dir_fd=root_fd)))
            info = _regular(marker, private=True)
            if info.st_size != len(_MARKER) or os.read(marker, len(_MARKER)+1) != _MARKER:
                raise IntakeError("invalid_fixture")
            deadline = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise IntakeError("intake_busy")
                    time.sleep(0.02)
            descriptors = {}
            for name in ("staging", "ready", "parts", "sha256"):
                fd = stack.enter_context(_fd(os.open(name, _DIR_FLAGS, dir_fd=root_fd)))
                _private_directory(fd)
                if os.fstat(fd).st_dev != os.fstat(root_fd).st_dev:
                    raise IntakeError("cross_filesystem")
                descriptors[name] = fd
            yield descriptors
    except OSError:
        raise IntakeError("filesystem_failure") from None


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_nlink, info.st_mode)


def _same_name(fd, directory, name, before):
    if (_signature(os.fstat(fd)) != _signature(before)
            or _signature(os.stat(name, dir_fd=directory, follow_symlinks=False)) != _signature(before)):
        raise IntakeError("file_changed")


def _free(fd, required):
    info = os.fstatvfs(fd)
    if info.f_bavail * info.f_frsize < required:
        raise IntakeError("insufficient_space")


def _hash_fd(fd, expected, *, dest=None, reserve=0):
    hasher = hashlib.sha256()
    count = 0
    while True:
        data = os.read(fd, min(_CHUNK, expected-count+1))
        if not data:
            break
        count += len(data)
        if count > expected:
            raise IntakeError("size_mismatch")
        hasher.update(data)
        if dest is not None:
            _free(dest, reserve+len(data))
            _write_all(dest, data)
    if count != expected:
        raise IntakeError("size_mismatch")
    return hasher.hexdigest()


def _verify_named(directory, name, expected, sha, *, links=1):
    with _fd(os.open(name, _FILE_FLAGS, dir_fd=directory)) as fd:
        before = _regular(fd, private=True, links=links)
        if before.st_size != expected or _hash_fd(fd, expected) != sha:
            raise IntakeError("object_integrity_failure")
        _same_name(fd, directory, name, before)


def _existing_links(dirs, sha, limit):
    info = os.stat(sha, dir_fd=dirs["sha256"], follow_symlinks=False)
    if info.st_nlink == 1:
        return 1
    # A crash between link and unlink leaves a second, known private part name.
    # Accept only exactly one matching part in a bounded scan; never delete it.
    if info.st_nlink != 2:
        raise IntakeError("unsafe_object_links")
    matches = 0
    with os.scandir(dirs["parts"]) as entries:
        for index, entry in enumerate(entries):
            if index >= limit:
                raise IntakeError("recovery_scan_limit")
            if _PART.fullmatch(entry.name):
                part = entry.stat(follow_symlinks=False)
                if (part.st_dev, part.st_ino) == (info.st_dev, info.st_ino):
                    matches += 1
    if matches != 1:
        raise IntakeError("unsafe_object_links")
    return 2


def _existing(dirs, expected, sha, limit):
    try:
        links = _existing_links(dirs, sha, limit)
    except FileNotFoundError:
        return False
    _verify_named(dirs["sha256"], sha, expected, sha, links=links)
    # Ensure a retry after an interrupted promotion makes the published name durable.
    os.fsync(dirs["sha256"])
    return True


def ingest_fixture(root: Path, completion: Completion, limits: Limits) -> StoredObject:
    """Copy a declared completed fixture, verify, and atomically publish by hash.

    The producer must have closed/fsynced the staging file and moved it into
    ready on the same filesystem before providing the expected size and hash.
    Neither input nor existing objects are overwritten or deleted.
    """
    if type(completion) is not Completion or type(limits) is not Limits:
        raise IntakeError("invalid_request")
    size, sha, name = completion.byte_count, completion.sha256, completion.ready_name
    if size > limits.max_bytes:
        raise IntakeError("oversize")
    with _locked(root) as dirs:
        with _fd(os.open(name, _FILE_FLAGS, dir_fd=dirs["ready"])) as src:
            before = _regular(src)
            if before.st_size != size:
                raise IntakeError("size_mismatch")
            if _existing(dirs, size, sha, limits.scan_limit):
                if _hash_fd(src, size) != sha:
                    raise IntakeError("source_integrity_failure")
                _same_name(src, dirs["ready"], name, before)
                return StoredObject(sha, size, "sha256/"+sha, True)
            _free(dirs["parts"], limits.reserve_bytes+size)
            part = "part-"+secrets.token_hex(16)
            owned = False
            published = False
            durable = False
            try:
                fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW |
                             os.O_CLOEXEC, 0o600, dir_fd=dirs["parts"])
                owned = True
                with _fd(fd) as dest:
                    if _hash_fd(src, size, dest=dest, reserve=limits.reserve_bytes) != sha:
                        raise IntakeError("source_integrity_failure")
                    _same_name(src, dirs["ready"], name, before)
                    os.fsync(dest)
                    _free(dest, limits.reserve_bytes)
                _verify_named(dirs["parts"], part, size, sha)
                os.fsync(dirs["parts"])
                _same_name(src, dirs["ready"], name, before)
                # Hard-link publication is atomic and refuses existing names.
                try:
                    os.link(part, sha, src_dir_fd=dirs["parts"], dst_dir_fd=dirs["sha256"],
                            follow_symlinks=False)
                    published = True
                    reused = False
                except FileExistsError:
                    if not _existing(dirs, size, sha, limits.scan_limit):
                        raise IntakeError("object_race")
                    reused = True
                os.fsync(dirs["sha256"])
                durable = True
                return StoredObject(sha, size, "sha256/"+sha, reused)
            finally:
                if owned and (not published or durable):
                    # Keep an already-linked part if final fsync failed. Only remove this invocation's temporary name; never clean
                    # previous crash remnants or source/original files.
                    os.unlink(part, dir_fd=dirs["parts"])
                    os.fsync(dirs["parts"])


def verify_fixture_object(root: Path, sha256: str, byte_count: int, limits: Limits) -> bool:
    if (type(limits) is not Limits or not _digest(sha256)
            or not _integer(byte_count, 1, limits.max_bytes)):
        raise IntakeError("invalid_request")
    with _locked(root) as dirs:
        if not _existing(dirs, byte_count, sha256, limits.scan_limit):
            raise IntakeError("object_missing")
    return True


def scan_fixture_recovery(root: Path, limits: Limits) -> RecoveryReport:
    """Bounded inventory only; no automatic cleanup or DB orphan assertion."""
    if type(limits) is not Limits:
        raise IntakeError("invalid_limits")
    digests, parts, unexpected, visited = [], 0, 0, 0
    with _locked(root) as dirs:
        for kind, pattern in (("parts", _PART), ("sha256", _DIGEST)):
            with os.scandir(dirs[kind]) as entries:
                for entry in entries:
                    if visited >= limits.scan_limit:
                        return RecoveryReport(tuple(sorted(digests)), parts, unexpected, True)
                    visited += 1
                    if not pattern.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                        unexpected += 1
                    elif kind == "parts":
                        parts += 1
                    else:
                        digests.append(entry.name)
    return RecoveryReport(tuple(sorted(digests)), parts, unexpected, False)
