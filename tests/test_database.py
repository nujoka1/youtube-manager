import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager.cli import main
from youtube_manager.config import ConfigurationError, Mode, Policy
from youtube_manager.database import (
    APPLICATION_ID, DatabaseError, MIGRATION_1, emergency_stop, initialize, read_state,
)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state ?#.sqlite"

    def sql(self, statement):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(statement).fetchall()

    def test_fresh_state_and_repeat_initialization(self):
        state = initialize(self.path)
        self.assertEqual(state.mode, Mode.OFF)
        self.assertFalse(state.emergency_stop)
        self.assertIsNone(state.policy.timezone)
        self.assertIsNone(state.policy.daily_ai_budget_usd_cents)
        self.assertFalse(state.status()["publishing_enabled"])
        self.assertFalse(state.status()["paid_calls_enabled"])
        self.assertFalse(state.status()["processing_enabled"])
        self.assertEqual(initialize(self.path), state)
        self.assertEqual(read_state(self.path), state)
        self.assertEqual(self.sql("SELECT action FROM governance_event"), [("INITIALIZED",)])

    def test_stop_survives_restart_and_is_idempotent(self):
        initialize(self.path)
        self.assertTrue(emergency_stop(self.path).emergency_stop)
        self.assertTrue(initialize(self.path).emergency_stop)
        self.assertTrue(read_state(self.path).emergency_stop)
        emergency_stop(self.path)
        self.assertEqual(self.sql("SELECT action FROM governance_event ORDER BY id"),
                         [("INITIALIZED",), ("EMERGENCY_STOP",)])

    def test_concurrent_initialization_and_stop(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            states = list(pool.map(lambda _: initialize(self.path), range(8)))
            self.assertTrue(all(s.mode is Mode.OFF for s in states))
            stopped = list(pool.map(lambda _: emergency_stop(self.path), range(8)))
            self.assertTrue(all(s.emergency_stop for s in stopped))
        self.assertEqual(self.sql("SELECT count(*) FROM governance_event"), [(2,)])

    def test_status_and_stop_never_create_database(self):
        for operation in (read_state, emergency_stop):
            with self.assertRaises(sqlite3.OperationalError):
                operation(self.path)
            self.assertFalse(self.path.exists())

    def test_unrelated_database_preserved(self):
        self.sql("CREATE TABLE unrelated(x)")
        with self.assertRaises(DatabaseError):
            initialize(self.path)
        self.assertEqual(self.sql("SELECT name FROM sqlite_master"), [("unrelated",)])

    def test_unknown_schema_version_rejected_without_downgrade(self):
        initialize(self.path)
        self.sql("PRAGMA user_version = 99")
        for operation in (initialize, read_state, emergency_stop):
            with self.assertRaises(DatabaseError):
                operation(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"), [(99,)])

    def test_foreign_application_id_rejected(self):
        initialize(self.path)
        self.sql("PRAGMA application_id = 1")
        with self.assertRaises(DatabaseError):
            read_state(self.path)

    def test_migration_rolls_back_on_failure(self):
        with patch("youtube_manager.database.MIGRATION_1", MIGRATION_1 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                initialize(self.path)
        self.assertEqual(self.sql("SELECT name FROM sqlite_master"), [])
        self.assertEqual(self.sql("PRAGMA user_version"), [(0,)])
        self.assertEqual(self.sql("PRAGMA application_id"), [(0,)])
        initialize(self.path)
        self.assertEqual(self.sql("PRAGMA application_id"), [(APPLICATION_ID,)])

    def test_stop_rolls_back_when_journal_fails(self):
        initialize(self.path)
        self.sql("""CREATE TRIGGER reject_event BEFORE INSERT ON governance_event
                  BEGIN SELECT RAISE(ABORT, 'injected journal failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            emergency_stop(self.path)
        self.assertFalse(read_state(self.path).emergency_stop)
        self.assertEqual(self.sql("SELECT count(*) FROM governance_event"), [(1,)])

    def test_non_off_modes_rejected(self):
        initialize(self.path)
        for mode in Mode:
            if mode is Mode.OFF:
                continue
            with self.subTest(mode=mode):
                self.sql(f"UPDATE runtime_state SET mode='{mode.value}'")
                with self.assertRaises(DatabaseError):
                    read_state(self.path)

    def test_missing_state_rejected_without_reseed(self):
        initialize(self.path)
        self.sql("DELETE FROM runtime_state")
        with self.assertRaises(DatabaseError):
            initialize(self.path)

    def test_policy_revision_is_immutable(self):
        initialize(self.path)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("UPDATE policy_revision SET shorts_per_day=100")
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("DELETE FROM policy_revision")

    def test_invalid_policy_fields_rejected(self):
        valid = dict(revision=1, language="en", timezone=None, shorts_per_day=5,
                     long_videos_per_week=2, daily_ai_budget_usd_cents=None)
        for key, value in (("revision", 0), ("timezone", "not/a-zone"),
                           ("shorts_per_day", True), ("language", "fr"),
                           ("daily_ai_budget_usd_cents", -1)):
            with self.subTest(key=key), self.assertRaises(ConfigurationError):
                Policy(**(valid | {key: value}))

    def test_cli_failure_is_nonzero_and_closed(self):
        error = io.StringIO()
        with patch("sys.argv", ["youtube-manager", "status", "--db", str(self.path)]), contextlib.redirect_stderr(error):
            self.assertEqual(main(), 1)
        status = json.loads(error.getvalue())
        self.assertFalse(status["publishing_enabled"])
        self.assertFalse(status["paid_calls_enabled"])
        self.assertFalse(self.path.exists())

    def test_cli_init_and_persisted_stop(self):
        for command in ("init-db", "emergency-stop", "status"):
            output = io.StringIO()
            with patch("sys.argv", ["youtube-manager", command, "--db", str(self.path)]), contextlib.redirect_stdout(output):
                self.assertEqual(main(), 0)
            state = json.loads(output.getvalue())
            self.assertEqual(state["emergency_stop"], command != "init-db")


if __name__ == "__main__":
    unittest.main()
