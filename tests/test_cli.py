import contextlib
import io
import json
import sys
import unittest
from unittest.mock import patch

from youtube_manager.cli import main

class CliTests(unittest.TestCase):
    def test_offline_status(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["youtube-manager", "status"]), contextlib.redirect_stdout(output):
            self.assertEqual(main(), 0)
        status = json.loads(output.getvalue())
        self.assertEqual(status["mode"], "OFF")
        self.assertIs(status["publishing_enabled"], False)
        self.assertIs(status["paid_calls_enabled"], False)

    def test_unknown_command_rejected(self):
        with patch.object(sys, "argv", ["youtube-manager", "publish"]), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as exc:
                main()
        self.assertEqual(exc.exception.code, 2)
