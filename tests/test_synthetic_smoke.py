import json
from pathlib import Path
import sys
import unittest

ASR = Path(__file__).resolve().parents[1] / "asr"
sys.path.insert(0, str(ASR))
try:
    import synthetic_smoke as smoke
finally:
    sys.path.remove(str(ASR))


class SyntheticSmokeTests(unittest.TestCase):
    def test_bounded_success(self):
        self.assertEqual(smoke.run_bounded([sys.executable, "-c", "print('ok')"], timeout=5),
                         b"ok\n")

    def test_timeout(self):
        with self.assertRaisesRegex(smoke.SmokeError, "timeout"):
            smoke.run_bounded([sys.executable, "-c", "import time;time.sleep(5)"], timeout=.15)

    def test_output_limit(self):
        with self.assertRaisesRegex(smoke.SmokeError, "output_limit"):
            smoke.run_bounded([sys.executable, "-c", "print('x'*2000)"], timeout=5, limit=100)

    def test_child_failure(self):
        with self.assertRaisesRegex(smoke.SmokeError, "child_failed"):
            smoke.run_bounded([sys.executable, "-c", "raise SystemExit(4)"], timeout=5)

    def result(self):
        return {"result": "synthetic_transcription", "reference": smoke.REFERENCE,
                "segments": [{"start_ms": 0, "end_ms": 500, "text": "Hello"}],
                "audio_sha256": "a"*64, "samples": 16000, "peak_rss_kib": 1,
                "elapsed_ms": 1, "execution_authorized": False}

    def test_result_inert(self):
        value = self.result()
        self.assertEqual(smoke.validate_result(json.dumps(value).encode()), value)

    def test_result_promotion_denied(self):
        value = self.result()
        value["execution_authorized"] = True
        with self.assertRaisesRegex(smoke.SmokeError, "invalid_result"):
            smoke.validate_result(json.dumps(value).encode())

    def test_out_of_bounds_timing(self):
        value = self.result()
        value["segments"][0]["end_ms"] = 1001
        with self.assertRaisesRegex(smoke.SmokeError, "invalid_result"):
            smoke.validate_result(json.dumps(value).encode())

    def test_duplicate_keys_denied(self):
        with self.assertRaisesRegex(smoke.SmokeError, "invalid_result"):
            smoke.validate_result(b'{"result":1,"result":2}')

    def test_untrusted_input_denied(self):
        value = self.result()
        value["reference"] = "other"
        with self.assertRaisesRegex(smoke.SmokeError, "invalid_result"):
            smoke.validate_result(json.dumps(value).encode())


if __name__ == "__main__":
    unittest.main()
