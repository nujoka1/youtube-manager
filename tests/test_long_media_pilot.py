import json
from pathlib import Path
import sys
import unittest

ASR = Path(__file__).resolve().parents[1] / "asr"
sys.path.insert(0, str(ASR))
try:
    import long_media_pilot as pilot
finally:
    sys.path.remove(str(ASR))


class LongMediaPilotTests(unittest.TestCase):
    def setUp(self):
        self.bound = pilot.admission("a"*64, 1234, 61000)

    def candidate(self):
        return {"result": "untrusted_full_local_transcript_candidate",
                "admission": self.bound, "request_key": pilot.digest(pilot.canonical(self.bound)),
                "audio_sha256": "b"*64, "samples": 976000, "audio_stream_index": 1,
                "chunks": [
                    {"index": 0, "start_sample": 0, "end_sample": 960000,
                     "pcm_sha256": "c"*64, "segments": [
                         {"start_ms": 1000, "end_ms": 2000, "text": "First"}]},
                    {"index": 1, "start_sample": 960000, "end_sample": 976000,
                     "pcm_sha256": "d"*64, "segments": [
                         {"start_ms": 60000, "end_ms": 61000, "text": "Second <test>"}]},
                ], "model_load_ms": 1, "inference_ms": 2, "peak_rss_kib": 3,
                "execution_authorized": False}

    def validate(self, value):
        return pilot.validate_result(pilot.canonical(value), self.bound)

    def test_full_authority_inert(self):
        value = self.candidate()
        self.assertEqual(self.validate(value), value)
        self.assertFalse(value["execution_authorized"])

    def test_chunk_tail(self):
        self.assertEqual(pilot.windows(976000), [(0, 960000), (960000, 976000)])

    def test_exact_boundary(self):
        self.assertEqual(len(pilot.windows(1920000)), 2)

    def test_duration_limit(self):
        with self.assertRaisesRegex(pilot.SmokeError, "source_duration_denied"):
            pilot.admission("a"*64, 100, 900001)

    def test_duration_truncation(self):
        value = self.candidate()
        value["samples"] = 500000
        with self.assertRaisesRegex(pilot.SmokeError, "audio_duration_mismatch"):
            self.validate(value)

    def test_missing_chunk(self):
        value = self.candidate()
        value["chunks"].pop()
        with self.assertRaisesRegex(pilot.SmokeError, "chunk_coverage_denied"):
            self.validate(value)

    def test_wrong_chunk_offset(self):
        value = self.candidate()
        value["chunks"][1]["start_sample"] -= 1
        with self.assertRaisesRegex(pilot.SmokeError, "chunk_coverage_denied"):
            self.validate(value)

    def test_wrong_source_binding(self):
        value = self.candidate()
        value["request_key"] = "e"*64
        with self.assertRaisesRegex(pilot.SmokeError, "result_binding_denied"):
            self.validate(value)

    def test_cross_chunk_timestamp(self):
        value = self.candidate()
        value["chunks"][1]["segments"][0]["start_ms"] = 59999
        with self.assertRaisesRegex(pilot.SmokeError, "invalid_timing"):
            self.validate(value)

    def test_srt_absolute_time(self):
        text = pilot.render_srt(self.validate(self.candidate()))
        self.assertEqual(text, "1\n00:00:01,000 --> 00:00:02,000\nFirst\n\n"
                               "2\n00:01:00,000 --> 00:01:01,000\nSecond &lt;test&gt;\n")

    def test_srt_empty_is_not_silence_evidence(self):
        value = self.candidate()
        for c in value["chunks"]:
            c["segments"] = []
        self.assertEqual(pilot.render_srt(self.validate(value)), "")

    def test_safe_child_diagnostic(self):
        raw = json.dumps({"result": "failed", "code": "invalid_timing", "stage": "chunk_7",
                          "execution_authorized": False}).encode()
        self.assertEqual(pilot.safe_failure(1, raw), "chunk_7.invalid_timing")

    def test_child_diagnostic_filters_untrusted_content(self):
        for value in ({"code": "secret transcript", "stage": "chunk_7"},
                      {"code": "invalid_timing", "stage": "secret filename"},
                      {"code": "invalid_timing", "stage": "chunk_7", "transcript": "private"}):
            raw = json.dumps({"result": "failed", "execution_authorized": False, **value}).encode()
            self.assertEqual(pilot.safe_failure(1, raw), "child_failed")
        self.assertEqual(pilot.safe_failure(1, b"not json"), "child_failed")

    def test_child_signal(self):
        self.assertEqual(pilot.safe_failure(-9, b"private"), "child_signal_9")

    def test_supervisor_propagates_only_sanitized_failure(self):
        raw = json.dumps({"result": "failed", "code": "audio_duration_mismatch",
                          "stage": "decode", "execution_authorized": False})
        with self.assertRaisesRegex(pilot.SmokeError, "^decode.audio_duration_mismatch$"):
            pilot.run_bounded([sys.executable, "-c", f"print({raw!r});raise SystemExit(1)"],
                              timeout=5, failure_handler=pilot.safe_failure)

    def test_decode_only_bound(self):
        d = {"result": "decode_verified_only", "admission": self.bound,
             "audio_sha256": "b"*64, "samples": 976000, "audio_stream_index": 1,
             "execution_authorized": False}
        self.assertEqual(pilot.validate_decode_diagnostic(pilot.canonical(d), self.bound), d)
        d["samples"] = 500000
        with self.assertRaisesRegex(pilot.SmokeError, "audio_duration_mismatch"):
            pilot.validate_decode_diagnostic(pilot.canonical(d), self.bound)

    def test_probe_binding(self):
        raw = json.dumps({"streams": [{"index": 1, "codec_type": "audio", "codec_name": "aac",
                                      "start_time": "0.0"}],
                          "format": {"duration": "61.000001", "start_time": "0.0"}}).encode()
        self.assertEqual(pilot.parse_full_probe(raw, 61000), 1)
        with self.assertRaisesRegex(pilot.SmokeError, "source_duration_mismatch"):
            pilot.parse_full_probe(raw, 61001)


if __name__ == "__main__":
    unittest.main()
