"""Tests for the deliberately narrow offline validation policy."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


_SPEC = importlib.util.spec_from_file_location(
    "ytm_validation_gate", Path(__file__).resolve().parents[1] / "scripts/validate.py")
GATE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(GATE)


class ValidationGateTests(unittest.TestCase):
    def inspect(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.py"
            path.write_text(source)
            return GATE.inspect_source(path)

    def test_direct_and_aliased_execution_denied(self):
        for source in ("eval('1')\n", "import os as shell\nshell.system('test')\n",
                       "from os import popen as p\np('test')\n"):
            with self.subTest(source=source):
                self.assertTrue(self.inspect(source))

    def test_remote_and_third_party_imports_denied(self):
        for source in ("import socket\n", "from urllib import request\n", "import fake_package\n"):
            with self.subTest(source=source):
                self.assertTrue(self.inspect(source))

    def test_ordinary_local_source_accepted(self):
        self.assertEqual(self.inspect("import sqlite3\nfrom pathlib import Path\n"), [])

    def test_hygiene_and_syntax_failure(self):
        self.assertTrue(self.inspect("x = 1 "))
        with self.assertRaises(SyntaxError):
            self.inspect("def invalid(\n")

    def test_credential_marker_does_not_echo_value(self):
        marker = "ghp_" + "f" * 36
        issues = self.inspect(f"token = {marker!r}\n")
        self.assertTrue(issues)
        self.assertNotIn(marker, " ".join(issues))

    def test_required_transcription_names_pass(self):
        output = "\n".join(
            f"{name} (test_transcription.TranscriptionTests.{name}) ... ok"
            for name in sorted(GATE.REQUIRED_TRANSCRIPTION_TESTS))
        self.assertEqual(GATE.check_required_transcription_tests(output),
                         len(GATE.REQUIRED_TRANSCRIPTION_TESTS))

    def test_required_transcription_names_fail_closed(self):
        names = sorted(GATE.REQUIRED_TRANSCRIPTION_TESTS)
        lines = [f"{name} (test_transcription.TranscriptionTests.{name}) ... ok"
                 for name in names]
        for replacement in ("", lines[0].replace("... ok", "... skipped"),
                            lines[0].replace("test_transcription.", "other_module."),
                            lines[0].replace("... ok", "... FAIL")):
            with self.subTest(replacement=replacement):
                with self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_transcription_tests("\n".join([replacement]+lines[1:]))

    def test_test_count_and_skip_regression_are_denied(self):
        digits = GATE.MIN_TESTS
        valid = f"Ran {digits} tests in 0.5s\n\nOK\n"
        self.assertEqual(GATE.parse_test_summary(valid)["tests_passed"], digits)
        for output in (f"Ran {digits-1} tests in 0.5s\n\nOK\n",
                       f"Ran {digits} tests in 0.5s\n\nOK (skipped=1)\n",
                       "invalid summary"):
            with self.subTest(output=output), self.assertRaises(GATE.ValidationFailure):
                GATE.parse_test_summary(output)

    def test_required_store_gate_rejects_each_missing_or_skipped_test(self):
        names = sorted(GATE.REQUIRED_TRANSCRIPT_STORE_TESTS)
        lines = [f"{name} (test_transcript_store.TranscriptStoreTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_transcript_store_tests("\n".join(lines)), len(names))
        for index, name in enumerate(names):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(name=name, replacement=replacement), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_transcript_store_tests("\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_checkpoint_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_CHECKPOINT_TESTS)
        lines = [f"{name} (test_checkpoints.CheckpointTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_checkpoint_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_checkpoint_tests(
                        "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_long_media_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_LONG_MEDIA_TESTS)
        lines = [f"{name} (test_long_media_pilot.LongMediaPilotTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_long_media_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_long_media_tests(
                        "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_media_pilot_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_MEDIA_PILOT_TESTS)
        lines = [f"{name} (test_media_pilot.MediaPilotTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_media_pilot_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_media_pilot_tests(
                        "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_smoke_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_SMOKE_TESTS)
        lines = [f"{name} (test_synthetic_smoke.SyntheticSmokeTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_smoke_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_smoke_tests(
                        "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_model_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_MODEL_TESTS)
        lines = [f"{name} (test_model_integrity.ModelIntegrityTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_model_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_model_tests(
                        "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_local_asr_gate_rejects_missing_or_skipped(self):
        names = sorted(GATE.REQUIRED_LOCAL_ASR_TESTS)
        lines = [f"{name} (test_local_asr_contract.LocalASRContractTests.{name}) ... ok"
                 for name in names]
        self.assertEqual(GATE.check_required_local_asr_tests("\n".join(lines)), len(names))
        for index in range(len(lines)):
            for replacement in ("", lines[index].replace("... ok", "... skipped")):
                with self.subTest(index=index, replacement=replacement):
                    with self.assertRaises(GATE.ValidationFailure):
                        GATE.check_required_local_asr_tests(
                            "\n".join(lines[:index] + [replacement] + lines[index+1:]))

    def test_required_schema_gate_rejects_each_missing_or_failed_test(self):
        names = ("test_upgrade_preserves_stop_and_history", "test_upgrade_rolls_back",
                 "test_populated_v8_upgrade_preserves_all_existing_rows", "test_missing_trigger_rejected",
                 "test_unbound_insert_rejected", "test_bound_row_immutable",
                 "test_stop_blocks_bound_insert", "test_audit_immutable",
                 "test_accepted_audit_operation_binding",
                 "test_accepted_audit_wrong_admission_rejected",
                 "test_missing_audit_binding_guard_rejected")
        lines = [f"{name} (test_transcript_schema.TranscriptSchemaTests.{name}) ... ok" for name in names]
        self.assertEqual(GATE.check_required_transcript_schema_tests("\n".join(lines)), len(names))
        for index, name in enumerate(names):
            for replacement in ("", lines[index].replace("... ok", "... FAIL")):
                with self.subTest(name=name, replacement=replacement), self.assertRaises(GATE.ValidationFailure):
                    GATE.check_required_transcript_schema_tests("\n".join(lines[:index] + [replacement] + lines[index+1:]))


if __name__ == "__main__":
    unittest.main()

