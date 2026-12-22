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

    def test_test_count_and_skip_regression_are_denied(self):
        digits = GATE.MIN_TESTS
        valid = f"Ran {digits} tests in 0.5s\n\nOK\n"
        self.assertEqual(GATE.parse_test_summary(valid)["tests_passed"], digits)
        for output in (f"Ran {digits-1} tests in 0.5s\n\nOK\n",
                       f"Ran {digits} tests in 0.5s\n\nOK (skipped=1)\n",
                       "invalid summary"):
            with self.subTest(output=output), self.assertRaises(GATE.ValidationFailure):
                GATE.parse_test_summary(output)


if __name__ == "__main__":
    unittest.main()
