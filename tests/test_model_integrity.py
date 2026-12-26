import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from youtube_manager.model_integrity import (
    FILES, ModelIntegrityError, parse_model_manifest, verify_model_directory,
)


class ModelIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "model"
        self.root.mkdir()
        rows = []
        for name in sorted(FILES):
            data = name.encode()
            (self.root / name).write_bytes(data)
            rows.append({"name": name, "size": len(data),
                         "sha256": hashlib.sha256(data).hexdigest()})
        self.doc = {"schema_version": 1, "repository": "Systran/faster-whisper-small.en",
                    "revision": "a" * 40, "license": "MIT", "files": rows}

    def payload(self):
        data = json.dumps(self.doc).encode()
        return data, hashlib.sha256(data).hexdigest()

    def verify(self):
        return verify_model_directory(self.root, *self.payload())

    def test_valid_evidence_inert(self):
        result = self.verify()
        self.assertEqual(result.verified_files, 4)
        self.assertEqual(result.manifest_sha256, self.payload()[1])
        self.assertFalse(result.execution_authorized)

    def test_committed_manifest(self):
        root = Path(__file__).resolve().parents[1]
        raw = (root / "asr/model-manifest.json").read_bytes()
        manifest = parse_model_manifest(
            raw, "afc88f139eab83f2a44f37b986deb61b89dea29808e933cc852af4d2fa526013")
        self.assertEqual(manifest.revision, "d1d751a5f8271d482d14ca55d9e2deeebbae577f")
        self.assertEqual(sum(f.size for f in manifest.files), 486098798)

    def test_committed_lock_and_probe(self):
        root = Path(__file__).resolve().parents[1]
        lock = (root / "asr/requirements-linux-x86_64-cp312.lock").read_bytes()
        self.assertEqual(hashlib.sha256(lock).hexdigest(),
                         "f34a27f4b8d051814e762a9f3de365397e91270a83f4f92c5940fc878e6b279b")
        pins = [line for line in lock.decode("ascii").splitlines() if not line.startswith("#")]
        self.assertEqual(len(pins), 23)
        for line in pins:
            self.assertRegex(line, r"^[a-z0-9-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$")
        probe = root / "asr/probe.py"
        compile(probe.read_bytes(), str(probe), "exec")

    def test_wrong_anchor(self):
        with self.assertRaisesRegex(ModelIntegrityError, "manifest_mismatch"):
            parse_model_manifest(self.payload()[0], "0" * 64)

    def test_invalid_identity(self):
        self.doc["revision"] = "main"
        with self.assertRaisesRegex(ModelIntegrityError, "invalid_revision"):
            self.verify()

    def test_duplicate_json_key(self):
        data = b'{"x":1,"x":2}'
        with self.assertRaisesRegex(ModelIntegrityError, "duplicate_key"):
            parse_model_manifest(data, hashlib.sha256(data).hexdigest())

    def test_duplicate_or_traversal_file(self):
        for name in ("../model.bin", self.doc["files"][1]["name"]):
            self.doc["files"][0]["name"] = name
            with self.assertRaisesRegex(ModelIntegrityError, "invalid_file_set"):
                self.verify()

    def test_invalid_size(self):
        for value in (True, 0, 2**31):
            self.doc["files"][0]["size"] = value
            with self.assertRaisesRegex(ModelIntegrityError, "invalid_file_size"):
                self.verify()

    def test_missing_file(self):
        (self.root / "model.bin").unlink()
        with self.assertRaisesRegex(ModelIntegrityError, "invalid_file_set"):
            self.verify()

    def test_extra_file(self):
        (self.root / "unexpected").write_bytes(b"x")
        with self.assertRaisesRegex(ModelIntegrityError, "invalid_file_set"):
            self.verify()

    def test_corrupt_same_size(self):
        (self.root / "model.bin").write_bytes(b"x" * len("model.bin"))
        with self.assertRaisesRegex(ModelIntegrityError, "file_digest_mismatch"):
            self.verify()

    def test_wrong_size(self):
        (self.root / "model.bin").write_bytes(b"x")
        with self.assertRaisesRegex(ModelIntegrityError, "file_size_mismatch"):
            self.verify()

    def test_symlink_file(self):
        p = self.root / "model.bin"
        external = self.root.parent / "external"
        p.rename(external)
        p.symlink_to(external)
        with self.assertRaises(ModelIntegrityError):
            self.verify()

    def test_hardlink_file(self):
        os.link(self.root / "model.bin", self.root.parent / "external")
        with self.assertRaisesRegex(ModelIntegrityError, "nonregular_file"):
            self.verify()

    def test_fifo_file(self):
        p = self.root / "model.bin"
        p.unlink()
        os.mkfifo(p)
        with self.assertRaisesRegex(ModelIntegrityError, "nonregular_file"):
            self.verify()

    def test_symlink_directory(self):
        linked = self.root.parent / "linked"
        linked.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ModelIntegrityError):
            verify_model_directory(linked, *self.payload())


if __name__ == "__main__":
    unittest.main()
