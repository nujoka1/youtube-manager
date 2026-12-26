from pathlib import Path
import os
import sys
import tempfile
import unittest

ASR = Path(__file__).resolve().parents[1] / "asr"
sys.path.insert(0, str(ASR))
try:
    from checkpoints import CheckpointStore
    from long_media_pilot import validate_chunk
    from synthetic_smoke import SmokeError
finally:
    sys.path.remove(str(ASR))


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.chunk = {"index": 0, "start_sample": 0, "end_sample": 960000,
                      "pcm_sha256": "c"*64,
                      "segments": [{"start_ms": 1, "end_ms": 2, "text": "test"}]}

    def read(self, store, request="a"*64, pcm="c"*64, audio="b"*64):
        return store.read(0, request, audio, pcm, lambda item: validate_chunk(item, 0, 0, 960000))

    def write(self, store):
        store.write(0, "a"*64, "b"*64, self.chunk)

    def test_missing_then_restart(self):
        with CheckpointStore(self.root) as store:
            self.assertIsNone(self.read(store))
            self.write(store)
        with CheckpointStore(self.root) as store:
            self.assertEqual(self.read(store), self.chunk)

    def test_no_overwrite(self):
        with CheckpointStore(self.root) as store:
            self.write(store)
            with self.assertRaisesRegex(SmokeError, "checkpoint_io_failure"):
                self.write(store)
            self.assertEqual(self.read(store), self.chunk)

    def test_wrong_request(self):
        with CheckpointStore(self.root) as store:
            self.write(store)
            with self.assertRaisesRegex(SmokeError, "checkpoint_binding_denied"):
                self.read(store, request="e"*64)

    def test_wrong_audio(self):
        with CheckpointStore(self.root) as store:
            self.write(store)
            with self.assertRaisesRegex(SmokeError, "checkpoint_binding_denied"):
                self.read(store, audio="e"*64)

    def test_wrong_pcm(self):
        with CheckpointStore(self.root) as store:
            self.write(store)
            with self.assertRaisesRegex(SmokeError, "checkpoint_binding_denied"):
                self.read(store, pcm="e"*64)

    def test_bad_timestamp_denied(self):
        self.chunk["segments"][0]["end_ms"] = 60001
        with CheckpointStore(self.root) as store:
            self.write(store)
            with self.assertRaisesRegex(SmokeError, "invalid_timing"):
                self.read(store)

    def test_world_readable_directory_denied(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(SmokeError, "checkpoint_directory_denied"):
            with CheckpointStore(self.root):
                self.fail("unsafe directory accepted")

    def test_symlink_file_denied(self):
        target = self.root / "target"
        target.write_text("private")
        (self.root / "chunk-000.json").symlink_to(target)
        with CheckpointStore(self.root) as store:
            with self.assertRaisesRegex(SmokeError, "checkpoint_io_failure"):
                self.read(store)

    def test_malformed_checkpoint_denied(self):
        target = self.root / "chunk-000.json"
        target.write_text("{")
        target.chmod(0o600)
        with CheckpointStore(self.root) as store:
            with self.assertRaisesRegex(SmokeError, "checkpoint_invalid"):
                self.read(store)


if __name__ == "__main__":
    unittest.main()
