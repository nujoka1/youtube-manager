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
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (10,))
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

    def test_populated_v8_upgrade_preserves_all_existing_rows(self):
        # Create valid linked fixture data through the public fixture APIs, then
        # remove only the v9 objects to obtain a populated v8 database.
        self.bound_row()
        db.emergency_stop(self.path)
        with db._connection(self.path, mode="rw") as conn, db._transaction(conn, write=True):
            conn.execute("DROP TABLE clock_intent")
            conn.execute("DROP TABLE fixture_transcript_event")
            conn.execute("DROP TABLE fixture_transcript")
            conn.execute("PRAGMA user_version=8")
            db._load_state(conn, schema_version=8)
            tables = [row[0] for row in conn.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            before = {table: conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                      for table in tables}
            self.assertGreater(len(before["admission_binding"]), 0)
            self.assertGreater(len(before["job"]), 0)
            self.assertGreater(len(before["governance_event"]), 1)

        with patch.object(db, "MIGRATION_9", db.MIGRATION_9 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                db.initialize(self.path)
        with db._connection(self.path, mode="ro") as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (8,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_schema WHERE name='fixture_transcript'").fetchone())
            self.assertEqual(before, {table: conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                                      for table in tables})

        self.assertTrue(db.initialize(self.path).emergency_stop)
        with db._connection(self.path, mode="ro") as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (10,))
            self.assertEqual(before, {table: conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                                      for table in tables})
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript").fetchone(), (0,))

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

    def bound_row(self):
        from youtube_manager.admission import AdmissionRequest, admit_fixture, register_fixture_recording
        from youtube_manager.intake import Completion, Limits, ingest_fixture, initialize_fixture_root
        from youtube_manager.rights import FixtureClaim, append_fixture_revision, fixture_evidence
        from youtube_manager.rights_schema import TRANSCRIBE
        from youtube_manager.synthetic_worker import initialize_synthetic
        import hashlib

        initialize_synthetic(self.path)
        root = self.path.parent / "synthetic-root"
        initialize_fixture_root(root)
        data = b"synthetic source"
        (root / "ready" / "synthetic-test.mp4").write_bytes(data)
        limits = Limits(100000, 0)
        source = ingest_fixture(root, Completion("synthetic-test.mp4", len(data), hashlib.sha256(data).hexdigest()), limits)
        rec = register_fixture_recording(self.path, root, source, limits,
            registration_key="synthetic:rec", provenance_ref="fixture:prov",
            actor_ref="actor", correlation_id="corr")
        claim = FixtureClaim(rec, 1, 1, "grant", "fixture:evidence", "reviewer", "actor", "corr",
                             1000, 2000, TRANSCRIBE, None, 1)
        evidence = {claim.evidence_ref: fixture_evidence(claim, source_sha256=source.sha256)}
        append_fixture_revision(self.path, claim, expected_revision=0, evidence=evidence)
        result = admit_fixture(self.path, root, AdmissionRequest(rec, TRANSCRIBE, 1, 1),
                               limits, clock=lambda: 1500, evidence=evidence)
        self.assertTrue(result.eligible)
        return ("a"*64, result.job_id, b"{}", b"{}", "b"*64, 2, 1)

    def insert_row(self, conn, row, replace=False):
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        conn.execute(verb + """ INTO fixture_transcript(request_key,admission_job_id,
            canonical_request,canonical_payload,content_sha256,byte_count,synthetic)
            VALUES(?,?,?,?,?,?,?)""", row)

    def test_bound_row_immutable(self):
        row = self.bound_row()
        with db._connection(self.path, mode="rw") as conn:
            self.insert_row(conn, row)
            for sql in ("UPDATE fixture_transcript SET byte_count=2", "DELETE FROM fixture_transcript"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql)
            with self.assertRaises(sqlite3.IntegrityError):
                self.insert_row(conn, row, replace=True)
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript").fetchone(), (1,))

    def test_stop_blocks_bound_insert(self):
        row = self.bound_row()
        db.emergency_stop(self.path)
        with db._connection(self.path, mode="rw") as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                self.insert_row(conn, row)

    def test_audit_immutable(self):
        row = self.bound_row()
        with db._connection(self.path, mode="rw") as conn:
            self.insert_row(conn, row)
            conn.execute("""INSERT INTO fixture_transcript_event(request_key,admission_job_id,operation,outcome,reason_code)
                VALUES(?,?,'register','accepted','registered')""", row[:2])
            for sql in ("UPDATE fixture_transcript_event SET reason_code='replayed'",
                        "DELETE FROM fixture_transcript_event"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql)
            self.assertEqual(conn.execute("SELECT reason_code FROM fixture_transcript_event").fetchall(), [("registered",)])


    def test_accepted_audit_operation_binding(self):
        row = self.bound_row()
        with db._connection(self.path, mode="rw") as conn:
            self.insert_row(conn, row)
            sql = """INSERT INTO fixture_transcript_event
                (request_key,admission_job_id,operation,outcome,reason_code)
                VALUES(?,?,?,'accepted',?)"""
            for operation, reason in (("read","registered"), ("read","replayed"),
                                      ("register","verified")):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql, (*row[:2], operation, reason))
            for operation, reason in (("register","registered"), ("register","replayed"),
                                      ("read","verified")):
                conn.execute(sql, (*row[:2], operation, reason))
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript_event").fetchone(), (3,))

    def test_accepted_audit_wrong_admission_rejected(self):
        row = self.bound_row()
        from youtube_manager.admission import AdmissionRequest, admit_fixture
        from youtube_manager.intake import Limits
        from youtube_manager.rights import FixtureClaim, fixture_evidence
        from youtube_manager.rights_schema import TRANSCRIBE
        with db._connection(self.path, mode="rw") as conn:
            self.insert_row(conn, row)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "invalid fixture transcript audit binding"):
                conn.execute("""INSERT INTO fixture_transcript_event
                    (request_key,admission_job_id,operation,outcome,reason_code)
                    VALUES(?,?,'register','accepted','registered')""", (row[0], row[1]+1))
            self.assertEqual(conn.execute("SELECT count(*) FROM fixture_transcript_event").fetchone(), (0,))

    def test_missing_audit_binding_guard_rejected(self):
        db.initialize(self.path)
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("DROP TRIGGER fixture_transcript_event_binding_guard")
        with self.assertRaises(db.DatabaseError):
            db.read_state(self.path)
