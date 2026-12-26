from dataclasses import replace
import json
import unittest

from youtube_manager.local_asr_contract import (
    FAILURES, MAX_RESULT_BYTES, LocalASRContractError, LocalASRRequest,
    validate_local_asr_result,
)


class LocalASRContractTests(unittest.TestCase):
    def setUp(self):
        self.request = LocalASRRequest(
            1, "a" * 64, 1200, 1000, 2, 3, "local-engine",
            "b" * 64, "c" * 64, "local-adapter")
        self.result = {
            "schema_version": 1, "request_key": self.request.request_key,
            "source_sha256": self.request.source_sha256,
            "outcome": "candidate", "failure": None,
            "segments": [{"index": 0, "start_ms": 100, "end_ms": 500,
                          "language": "en", "text": "Hello"}],
        }

    def validate(self):
        return validate_local_asr_result(self.request, json.dumps(self.result).encode())

    def test_candidate_is_inert_and_stable(self):
        candidate = self.validate()
        self.assertEqual(candidate, self.validate())
        self.assertEqual(candidate.outcome, "candidate")
        self.assertFalse(candidate.execution_authorized)
        self.assertFalse(self.request.execution_authorized)

    def test_identity_binding(self):
        for field, value in (("rights_revision", 4), ("policy_revision", 4),
                             ("model_sha256", "d" * 64), ("config_sha256", "d" * 64),
                             ("duration_ms", 1001), ("source_byte_count", 1201),
                             ("source_sha256", "d" * 64), ("recording_id", 2),
                             ("engine_id", "different"), ("adapter_id", "different")):
            with self.subTest(field=field):
                self.assertNotEqual(replace(self.request, **{field: value}).request_key,
                                    self.request.request_key)

    def test_invalid_request(self):
        for field, value in (("recording_id", True), ("duration_ms", 600001),
                             ("source_byte_count", 0), ("engine_id", "fixture-engine"),
                             ("language_policy", "de"), ("timebase", "clock"),
                             ("source_sha256", "x"), ("schema_version", True)):
            with self.subTest(field=field), self.assertRaises(LocalASRContractError):
                replace(self.request, **{field: value})

    def test_wrong_request(self):
        self.result["request_key"] = "0" * 64
        with self.assertRaisesRegex(LocalASRContractError, "request_mismatch"):
            self.validate()

    def test_source_mutation(self):
        self.result["source_sha256"] = "d" * 64
        with self.assertRaisesRegex(LocalASRContractError, "source_mismatch"):
            self.validate()

    def test_failure_outcomes_are_inert(self):
        for failure in FAILURES:
            with self.subTest(failure=failure):
                self.result.update(outcome="failed", failure=failure, segments=[])
                self.assertEqual(self.validate().outcome, "failed")
                self.assertFalse(self.validate().execution_authorized)

    def test_failure_cannot_carry_transcript(self):
        self.result.update(outcome="failed", failure="timeout")
        with self.assertRaisesRegex(LocalASRContractError, "invalid_failure"):
            self.validate()

    def test_invalid_failure(self):
        self.result.update(outcome="failed", failure=["timeout"], segments=[])
        with self.assertRaisesRegex(LocalASRContractError, "invalid_failure"):
            self.validate()

    def test_empty_is_uncertain_not_silence(self):
        self.result["segments"] = []
        self.assertEqual(self.validate().outcome, "uncertain")

    def test_timing_bounds(self):
        for start, end in ((True, 500), (100, 1001), (100, 100), (-1, 500)):
            with self.subTest(start=start, end=end):
                self.result["segments"][0].update(start_ms=start, end_ms=end)
                with self.assertRaisesRegex(LocalASRContractError, "invalid_timing"):
                    self.validate()

    def test_overlap(self):
        self.result["segments"].append({"index": 1, "start_ms": 400,
                                        "end_ms": 700, "language": "en", "text": "world"})
        with self.assertRaisesRegex(LocalASRContractError, "invalid_timing"):
            self.validate()

    def test_unsupported_language(self):
        self.result["segments"][0]["language"] = "de"
        with self.assertRaisesRegex(LocalASRContractError, "unsupported_language"):
            self.validate()

    def test_unknown_fields(self):
        self.result["authorization"] = True
        with self.assertRaisesRegex(LocalASRContractError, "invalid_fields"):
            self.validate()

    def test_malformed_bytes(self):
        for payload in (b"", b"\xff", b"{}", b'{"x":1,"x":2}', b"[" * 9,
                        b'{"x":1.5}', b'{"x":NaN}', b'{"x":999999999999999999999}',
                        b" " * (MAX_RESULT_BYTES + 1)):
            with self.subTest(size=len(payload)), self.assertRaises(LocalASRContractError):
                validate_local_asr_result(self.request, payload)

    def test_invalid_unicode(self):
        self.result["segments"][0]["text"] = "\ud800"
        with self.assertRaisesRegex(LocalASRContractError, "invalid_unicode"):
            self.validate()

    def test_fake_engine_result(self):
        def fake_engine(request):
            return json.dumps({**self.result, "request_key": request.request_key}).encode()
        candidate = validate_local_asr_result(self.request, fake_engine(self.request))
        self.assertFalse(candidate.execution_authorized)


if __name__ == "__main__":
    unittest.main()
