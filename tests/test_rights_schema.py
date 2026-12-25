from contextlib import closing
"""Offline SQL invariants and migration regression; no live rights decisions."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_manager import database as db
from youtube_manager.jobs import enqueue, list_jobs
from youtube_manager.rights_schema import MIGRATION_6, RETAIN, PRIVATE_UPLOAD


class RightsSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.sqlite"

    def connect(self):
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        return conn

    def create_v5(self):
        with self.connect() as conn:
            for migration in (db.MIGRATION_1, db.MIGRATION_2, db.MIGRATION_3,
                              db.MIGRATION_4, db.MIGRATION_5):
                for statement in migration:
                    conn.execute(statement)
            conn.execute(f"PRAGMA application_id={db.APPLICATION_ID}")
            conn.execute("PRAGMA user_version=5")

    def seed(self, conn):
        conn.execute("INSERT INTO source_blob(sha256,byte_count,storage_ref) VALUES(?,?,?)",
                     ("a"*64, 10, "sha256/"+"a"*64))
        conn.execute("""INSERT INTO recording(id,registration_key,source_sha256,language,
            provenance_ref,origin_kind,actor_ref,correlation_id)
            VALUES(1,'reg1',?,'en','prov1','local_original','actor1','corr1')""", ("a"*64,))

    def grant(self, conn, **overrides):
        values = dict(recording_id=1, revision=1, lineage=1, disposition="grant",
                      evidence_ref="ev1", evidence_sha256="b"*64, reviewer_ref="reviewer1",
                      actor_ref="actor1", correlation_id="corr1", valid_from_ms=1000,
                      expires_at_ms=2000, allowed_actions=RETAIN, destination_channel_id=None,
                      policy_revision=1)
        values.update(overrides)
        conn.execute("INSERT INTO rights_revision("+",".join(values)+") VALUES("+
                     ",".join("?" for _ in values)+")", tuple(values.values()))

    def revoke(self, conn, **overrides):
        args = dict(revision=2, disposition="revoke", valid_from_ms=None,
                    expires_at_ms=None, allowed_actions=0)
        args.update(overrides)
        self.grant(conn, **args)

    def test_fresh_schema_and_off(self):
        state = db.initialize(self.path)
        self.assertEqual(state.mode.value, "OFF")
        with self.connect() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (10,))
            for table in ("source_blob", "recording", "rights_revision", "intake_event", "rights_event"):
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(db.initialize(self.path), state)

    def test_v5_upgrade_preserves_jobs_audit_stop(self):
        self.create_v5()
        with self.connect() as conn:
            conn.execute("""INSERT INTO job(kind,subject_id,idempotency_key,state,policy_revision)
                VALUES('intake','recording:fixture','fixture1','queued',1)""")
            conn.execute("UPDATE runtime_state SET emergency_stop=1")
            conn.execute("INSERT INTO governance_event(action,policy_revision) VALUES('EMERGENCY_STOP',1)")
            before = [conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                      for t in ("runtime_state","policy_revision","governance_event","job","job_event")]
        state = db.initialize(self.path)
        self.assertTrue(state.emergency_stop)
        with self.connect() as conn:
            after = [conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                     for t in ("runtime_state","policy_revision","governance_event","job","job_event")]
        self.assertEqual(before, after)
        self.assertEqual(len(list_jobs(self.path)), 1)

    def test_migration_rollback(self):
        self.create_v5()
        with patch.object(db,"MIGRATION_6", MIGRATION_6+("INVALID SQL",)):
            with self.assertRaises(sqlite3.Error):
                db.initialize(self.path)
        with self.connect() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (5,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='recording'").fetchone())
        db.initialize(self.path)

    def test_schema_drift_denies_existing_apis(self):
        db.initialize(self.path)
        with self.connect() as conn:
            conn.execute("DROP TRIGGER rights_event_insert")
        for operation in (db.read_state, db.initialize, db.emergency_stop):
            with self.assertRaises(db.DatabaseError):
                operation(self.path)
        with self.assertRaises(db.DatabaseError):
            enqueue(self.path,kind="intake",subject_id="fixture",idempotency_key="fixture")

    def test_source_constraints_and_foreign_key(self):
        db.initialize(self.path)
        with self.connect() as conn:
            for digest,size,ref in (("A"*64,10,"sha256/"+"A"*64),
                                    ("a"*64,0,"sha256/"+"a"*64),
                                    ("a"*64,10,"../../escape"),
                                    ("a"*63+"\x00",10,"sha256/"+"a"*63+"\x00")):
                with self.subTest(digest=digest,size=size,ref=ref), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("INSERT INTO source_blob(sha256,byte_count,storage_ref) VALUES(?,?,?)",
                                 (digest,size,ref))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("""INSERT INTO recording(registration_key,source_sha256,language,
                    provenance_ref,origin_kind,actor_ref,correlation_id)
                    VALUES('reg1',?,'en','prov','local_original','actor','corr')""",("a"*64,))

    def test_distinct_provenance_shared_bytes_and_unique_registration(self):
        db.initialize(self.path)
        with self.connect() as conn:
            self.seed(conn)
            sql = """INSERT INTO recording(registration_key,source_sha256,language,
            provenance_ref,origin_kind,actor_ref,correlation_id)
            VALUES(?,?,'en','prov2','retained_youtube_original','actor2','corr2')"""
            conn.execute(sql,("reg2","a"*64))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(sql,("reg1","a"*64))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_blob").fetchone(),(1,))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intake_event").fetchone(),(2,))

    def test_grant_shape_and_channel_binding(self):
        db.initialize(self.path)
        with self.connect() as conn:
            self.seed(conn)
            for invalid in (dict(valid_from_ms=None),dict(expires_at_ms=1000),
                            dict(expires_at_ms=253402300800000),dict(allowed_actions=0),
                            dict(allowed_actions=64),dict(allowed_actions=PRIVATE_UPLOAD),
                            dict(destination_channel_id="UC"+"x"*22),
                            dict(allowed_actions=PRIVATE_UPLOAD,destination_channel_id="bad"),
                            dict(evidence_sha256="B"*64),dict(evidence_ref="bad/path"),
                            dict(policy_revision=99),dict(recording_id=99),dict(revision=2),
                            dict(lineage=2)):
                with self.subTest(invalid=invalid), self.assertRaises(sqlite3.IntegrityError):
                    self.grant(conn, **invalid)
            self.grant(conn, allowed_actions=PRIVATE_UPLOAD,destination_channel_id="UC"+"x"*22)
            self.assertEqual(conn.execute("SELECT event_type FROM rights_event").fetchall(),[("grant",)])

    def test_revision_and_revocation_lineage(self):
        db.initialize(self.path)
        with self.connect() as conn:
            self.seed(conn)
            with self.assertRaises(sqlite3.IntegrityError):
                self.revoke(conn,revision=1)
            self.grant(conn)
            with self.assertRaises(sqlite3.IntegrityError):
                self.grant(conn,revision=3)
            self.revoke(conn)
            for invalid in (dict(revision=3,lineage=1),dict(revision=3,lineage=3)):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.grant(conn,**invalid)
            with self.assertRaises(sqlite3.IntegrityError):
                self.revoke(conn,revision=3,lineage=2)
            self.grant(conn,revision=3,lineage=2)
            self.assertEqual(conn.execute("SELECT revision,event_type FROM rights_event ORDER BY id").fetchall(),
                             [(1,"grant"),(2,"revoke"),(3,"grant")])

    def test_immutable_and_replace_denied(self):
        db.initialize(self.path)
        with self.connect() as conn:
            self.seed(conn)
            self.grant(conn)
            for table in ("source_blob","recording","rights_revision","intake_event","rights_event"):
                for statement in (f"DELETE FROM {table}", f"UPDATE {table} SET created_at=created_at"
                                  if table in ("source_blob","recording","rights_revision")
                                  else f"UPDATE {table} SET id=id"):
                    with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(statement)
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")

    def test_audit_and_subject_rollback_together(self):
        db.initialize(self.path)
        conn = self.connect()
        self.seed(conn)
        conn.commit()
        self.grant(conn)
        conn.rollback()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM rights_revision").fetchone(), (0,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM rights_event").fetchone(), (0,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM intake_event").fetchone(), (1,))

    def test_preexisting_fk_violation_blocks_migration(self):
        self.create_v5()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("INSERT INTO job_dependency(job_id,prerequisite_id) VALUES(2,1)")
        with self.assertRaises(db.DatabaseError):
            db.initialize(self.path)
        with self.connect() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(),(5,))


if __name__ == "__main__":
    unittest.main()
