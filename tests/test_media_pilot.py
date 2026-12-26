import errno
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ASR = Path(__file__).resolve().parents[1] / "asr"
sys.path.insert(0, str(ASR))
try:
    import media_pilot as pilot
finally:
    sys.path.remove(str(ASR))


class MediaPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "source.mp4"
        self.data = b"synthetic fixture not media"
        self.path.write_bytes(self.data)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.bound = pilot.admission(self.sha, len(self.data))

    def test_admission_inert(self):
        self.assertFalse(self.bound["execution_authorized"])
        self.assertEqual(self.bound["window_end_ms"], 60000)

    def test_source_oversize(self):
        with self.assertRaisesRegex(pilot.SmokeError, "source_size_denied"):
            pilot.admission(self.sha, pilot.MAX_SOURCE + 1)

    def test_source_wrong_hash(self):
        with self.assertRaisesRegex(pilot.SmokeError, "source_digest_mismatch"):
            with pilot.sealed_source(self.path, "a"*64, len(self.data)):
                self.fail("unexpected admission")

    def test_source_symlink(self):
        link = self.path.parent / "link"
        link.symlink_to(self.path)
        with self.assertRaises(pilot.SmokeError):
            with pilot.sealed_source(link, self.sha, len(self.data)):
                self.fail("unexpected admission")

    def test_source_sealed_immutable(self):
        with pilot.sealed_source(self.path, self.sha, len(self.data)) as fd:
            self.assertEqual(os.read(fd, len(self.data)), self.data)
            with self.assertRaises(OSError) as error:
                os.write(fd, b"x")
            self.assertEqual(error.exception.errno, errno.EPERM)
            self.path.write_bytes(b"changed")
            os.lseek(fd, 0, os.SEEK_SET)
            self.assertEqual(os.read(fd, len(self.data)), self.data)

    def test_source_size_mismatch(self):
        with self.assertRaisesRegex(pilot.SmokeError, "source_identity_denied"):
            with pilot.sealed_source(self.path, self.sha, len(self.data) + 1):
                self.fail("unexpected admission")

    def probe(self):
        return {"streams": [{"index": 1, "codec_type": "audio", "codec_name": "aac",
                             "start_time": "0.000000"}],
                "format": {"duration": "648.347574", "start_time": "0.000000"}}

    def test_probe_single_audio(self):
        self.assertEqual(pilot.parse_probe(json.dumps(self.probe()).encode()), 1)

    def test_probe_ambiguous_audio(self):
        p = self.probe()
        p["streams"].append(dict(p["streams"][0], index=2))
        with self.assertRaisesRegex(pilot.SmokeError, "audio_stream_denied"):
            pilot.parse_probe(json.dumps(p).encode())

    def test_probe_invalid_origin(self):
        p = self.probe()
        p["streams"][0]["start_time"] = "0.05"
        with self.assertRaisesRegex(pilot.SmokeError, "timeline_origin_denied"):
            pilot.parse_probe(json.dumps(p).encode())

    def test_probe_missing_audio(self):
        p = self.probe()
        p["streams"][0]["codec_type"] = "video"
        with self.assertRaisesRegex(pilot.SmokeError, "audio_stream_denied"):
            pilot.parse_probe(json.dumps(p).encode())

    def result(self):
        return {"result": "untrusted_local_transcript_candidate", "admission": self.bound,
                "request_key": pilot.digest(pilot.canonical(self.bound)),
                "audio_sha256": "b"*64, "samples": 960000, "audio_stream_index": 1,
                "segments": [{"start_ms": 10, "end_ms": 2000, "text": "test"}],
                "model_load_ms": 1, "inference_ms": 2, "peak_rss_kib": 3,
                "execution_authorized": False}

    def test_result_bound(self):
        value = self.result()
        self.assertEqual(pilot.validate_result(pilot.canonical(value), self.bound), value)

    def test_result_wrong_binding(self):
        value = self.result()
        value["request_key"] = "c"*64
        with self.assertRaisesRegex(pilot.SmokeError, "result_binding_denied"):
            pilot.validate_result(pilot.canonical(value), self.bound)

    def test_result_wrong_timing(self):
        value = self.result()
        value["segments"][0]["end_ms"] = 60001
        with self.assertRaisesRegex(pilot.SmokeError, "invalid_timing"):
            pilot.validate_result(pilot.canonical(value), self.bound)

    def test_result_no_execution_authority(self):
        value = self.result()
        value["execution_authorized"] = True
        with self.assertRaisesRegex(pilot.SmokeError, "result_binding_denied"):
            pilot.validate_result(pilot.canonical(value), self.bound)


if __name__ == "__main__":
    unittest.main()
