import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_manager import database as db


class TranscriptSchemaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.sqlite"

    def legacy(self):
        with db._connection(self.path, mode="rwc") as conn, db._transaction(conn, write=True):
            for migration in (db.MIGRATION_1, db.MIGRATION_2, db.MIGRATION_3,
                              db.MIGRATION_4, db.MIGRATION_5, db.MIGRATION_6,
                              db.MIGRATION_7, db.MIGRATION_8):
                for statement in migration:
                    conn.execute(statement)
            conn.execute(f"PRAGMA application_id={db.APPLICATION_ID}")
            conn.execute("PRAGMA user_version=8")
            conn.execute("UPDATE runtime_state SET emergency_stop=1")
            conn.execute("INSERT INTO governance_event(action,policy_revision) VALUES('EMERGENCY_STOP',1)")

    def test_upgrade_preserves_stop_and_history(self):
        self.legacy()
        self.assertTrue(db.initialize(self.path).emergency_stop)
        self.assertTrue(db.initialize(self.path).emergency_stop)
        with db._connection(self.path, mode="ro") as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (9,))
            self.assertEqual(conn.execute("SELECT action FROM governance_event ORDER BY id").fetchall(),
                             [("INITIALIZED",), ("EMERGENCY_STOP",)])
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript").fetchone(), (0,))
            self.assertIsNone(conn.execute("PRAGMA foreign_key_check").fetchone())

    def test_upgrade_rolls_back(self):
        self.legacy()
        with patch.object(db, "MIGRATION_9", db.MIGRATION_9 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                db.initialize(self.path)
        with db._connection(self.path, mode="ro") as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (8,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_schema WHERE name='fixture_transcript'").fetchone())
        self.assertTrue(db.initialize(self.path).emergency_stop)

    def test_missing_trigger_rejected(self):
        db.initialize(self.path)
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("DROP TRIGGER fixture_transcript_no_update")
        with self.assertRaises(db.DatabaseError):
            db.read_state(self.path)

    def test_unbound_insert_rejected(self):
        db.initialize(self.path)
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("""INSERT INTO fixture_transcript(request_key,admission_job_id,
                    canonical_request,canonical_payload,content_sha256,byte_count,synthetic)
                    VALUES(?,?,?,?,?,?,?)""", ("a"*64, 1, b"{}", b"{}", "b"*64, 2, 1))
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript").fetchone(), (0,))
