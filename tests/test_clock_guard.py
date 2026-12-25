import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from youtube_manager import database as db
from youtube_manager.clock_guard import clock_transaction


class ClockGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        db.initialize(self.path)

    def pending(self):
        with db._connection(self.path, mode="ro") as conn:
            return conn.execute("SELECT count(*) FROM clock_intent").fetchone()[0]

    def test_success_clears_intent(self):
        with db._connection(self.path, mode="rw") as conn:
            with clock_transaction(conn):
                self.assertEqual(self.pending(), 1)
        self.assertEqual(self.pending(), 0)

    def test_first_commit_failure_never_enters_decision(self):
        @contextmanager
        def fail(conn, *, write):
            with db._transaction(conn, write=write):
                yield
                raise sqlite3.OperationalError("injected")
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(sqlite3.OperationalError):
                with clock_transaction(conn, transaction=fail):
                    self.fail("decision entered before intent commit")
        self.assertEqual(self.pending(), 0)

    def test_failed_decision_blocks_reopen(self):
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(sqlite3.OperationalError):
                with clock_transaction(conn):
                    raise sqlite3.OperationalError("injected")
        self.assertEqual(self.pending(), 1)
        db.initialize(self.path)
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(db.DatabaseError):
                with clock_transaction(conn):
                    self.fail("pending intent bypassed")
        self.assertEqual(self.pending(), 1)

    def test_competing_connection_cannot_take_pending_intent(self):
        calls = 0
        @contextmanager
        def interleave(conn, *, write):
            nonlocal calls
            calls += 1
            with db._transaction(conn, write=write):
                yield
            if calls == 1:
                with db._connection(self.path, mode="rw") as competitor:
                    with self.assertRaises(db.DatabaseError):
                        with clock_transaction(competitor):
                            self.fail("competing decision entered")
                self.assertEqual(self.pending(), 1)
        with db._connection(self.path, mode="rw") as conn:
            with clock_transaction(conn, transaction=interleave):
                self.assertEqual(self.pending(), 1)
        self.assertEqual(self.pending(), 0)
        with db._connection(self.path, mode="rw") as conn:
            with clock_transaction(conn):
                pass
        self.assertEqual(self.pending(), 0)

    def test_pending_intent_survives_backup_restore(self):
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(sqlite3.OperationalError):
                with clock_transaction(conn):
                    raise sqlite3.OperationalError("injected")
        restored = self.path.with_name("restored.sqlite")
        source = sqlite3.connect(self.path)
        destination = sqlite3.connect(restored)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        db.initialize(restored)
        with db._connection(restored, mode="rw") as conn:
            with self.assertRaises(db.DatabaseError):
                with clock_transaction(conn):
                    self.fail("restored pending intent bypassed")
            self.assertEqual(conn.execute("SELECT count(*) FROM clock_intent").fetchone(), (1,))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
