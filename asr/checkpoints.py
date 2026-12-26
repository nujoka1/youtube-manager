"""Private, immutable-by-convention, restartable local pilot chunk candidates."""
import json
import os
from pathlib import Path
import secrets
import stat

from media_pilot import canonical
from synthetic_smoke import SmokeError, require, unique_pairs

MAX_CHECKPOINT = 1024 * 1024


class CheckpointStore:
    """Owner-private cooperative filesystem; not an authenticated evidence store."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.fd = None

    def __enter__(self):
        try:
            self.fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            info = os.fstat(self.fd)
            require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
                    "checkpoint_directory_denied")
            return self
        except OSError:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            raise SmokeError("checkpoint_io_failure") from None
        except BaseException:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            raise

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    @staticmethod
    def name(index):
        require(type(index) is int and 0 <= index < 15, "checkpoint_binding_denied")
        return f"chunk-{index:03d}.json"

    def read(self, index, request_key, audio_sha, pcm_sha, validate):
        name = self.name(index)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        except FileNotFoundError:
            return None
        except OSError:
            raise SmokeError("checkpoint_io_failure") from None
        try:
            before = os.fstat(fd)
            require(stat.S_ISREG(before.st_mode) and before.st_uid == os.geteuid()
                    and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == 0o600
                    and 0 < before.st_size <= MAX_CHECKPOINT, "checkpoint_file_denied")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                raw = handle.read(MAX_CHECKPOINT + 1)
            after = os.fstat(fd)
            require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                    (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    and len(raw) == before.st_size, "checkpoint_changed")
            try:
                obj = json.loads(raw, object_pairs_hook=unique_pairs)
            except (ValueError, RecursionError):
                raise SmokeError("checkpoint_invalid") from None
            require(type(obj) is dict and set(obj) == {"schema_version", "request_key",
                    "audio_sha256", "chunk"} and type(obj["schema_version"]) is int
                    and obj["schema_version"] == 1 and obj["request_key"] == request_key
                    and obj["audio_sha256"] == audio_sha, "checkpoint_binding_denied")
            chunk = obj["chunk"]
            require(type(chunk) is dict and chunk.get("pcm_sha256") == pcm_sha,
                    "checkpoint_binding_denied")
            validate(chunk)
            return chunk
        except OSError:
            raise SmokeError("checkpoint_io_failure") from None
        finally:
            os.close(fd)

    def write(self, index, request_key, audio_sha, chunk):
        name = self.name(index)
        raw = canonical({"schema_version": 1, "request_key": request_key,
                         "audio_sha256": audio_sha, "chunk": chunk})
        require(len(raw) <= MAX_CHECKPOINT, "checkpoint_invalid")
        temp = ".pending-" + secrets.token_hex(16)
        created = False
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=self.fd)
            created = True
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            # No overwrite; a competing writer or unexpected existing file is denied.
            os.link(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
            os.unlink(temp, dir_fd=self.fd)
            created = False
            os.fsync(self.fd)
        except OSError:
            raise SmokeError("checkpoint_io_failure") from None
        finally:
            if created:
                try:
                    os.unlink(temp, dir_fd=self.fd)
                except FileNotFoundError:
                    pass
