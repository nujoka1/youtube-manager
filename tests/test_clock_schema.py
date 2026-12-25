import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_manager import database as db


class ClockSchemaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        db.initialize(self.path)

    def downgrade_to_nine(self):
        with db._connection(self.path, mode="rw") as conn, db._transaction(conn, write=True):
            conn.execute("DROP TABLE clock_intent")
            conn.execute("PRAGMA user_version=9")

    def test_pending_intent_survives_reopen_and_blocks_second_insert(self):
        token = "a" * 32
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("INSERT INTO clock_intent(id,token) VALUES(1,?)", (token,))
        with db._connection(self.path, mode="rw") as conn:
            self.assertEqual(conn.execute("SELECT token FROM clock_intent").fetchone(), (token,))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO clock_intent(id,token) VALUES(1,?)", ("b" * 32,))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE clock_intent SET token=?", ("b" * 32,))

    def test_v9_upgrade_failure_rolls_back_and_retry_succeeds(self):
        self.downgrade_to_nine()
        with patch.object(db, "MIGRATION_10", db.MIGRATION_10 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                db.initialize(self.path)
        with db._connection(self.path, mode="ro") as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_schema WHERE name='clock_intent'").fetchone())
        db.initialize(self.path)
        self.assertEqual(db.read_state(self.path).mode.value, "OFF")

    def test_missing_guard_rejected(self):
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("DROP TABLE clock_intent")
        with self.assertRaises(db.DatabaseError):
            db.read_state(self.path)

    def test_replace_cannot_overwrite_pending_intent(self):
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("INSERT INTO clock_intent(id,token) VALUES(1,?)", ("a"*32,))
            before = conn.execute("SELECT * FROM clock_intent").fetchall()
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT OR REPLACE INTO clock_intent(id,token) VALUES(1,?)", ("b"*32,))
            self.assertEqual(conn.execute("SELECT * FROM clock_intent").fetchall(), before)

    def test_missing_replacement_guard_rejected(self):
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("DROP TRIGGER clock_intent_no_replace")
        with self.assertRaises(db.DatabaseError):
            db.read_state(self.path)
