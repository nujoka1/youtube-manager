"""Boundary acceptance scenarios for the offline orchestration foundation."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from youtube_manager.audit import list_events, list_governance_events
from youtube_manager.database import (
    APPLICATION_ID, MIGRATION_1, MIGRATION_2, MIGRATION_3, MIGRATION_4,
    DatabaseError, emergency_stop, initialize, read_state,
)
from youtube_manager.jobs import enqueue, list_jobs
from youtube_manager.synthetic_worker import initialize_synthetic, run_one


class FoundationAcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "acceptance.sqlite"

    def sql(self, statement):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(statement).fetchall()

    def add(self, key="fixture:1", kind="intake", subject="recording:fixture"):
        return enqueue(self.path, kind=kind, subject_id=subject, idempotency_key=key)

    def test_missing_audit_trigger_denies_registration_and_reads(self):
        initialize(self.path)
        self.sql("DROP TRIGGER job_event_insert")
        for operation in (self.add, lambda: read_state(self.path),
                          lambda: list_events(self.path), lambda: initialize(self.path)):
            with self.assertRaises(DatabaseError):
                operation()
        self.assertEqual(self.sql("SELECT count(*) FROM job"),[(0,)])
        self.assertEqual(self.sql("SELECT count(*) FROM job_event"),[(0,)])

    def test_same_name_replaced_trigger_denies_work(self):
        initialize_synthetic(self.path)
        self.add(kind="synthetic.pass",subject="synthetic:fixture")
        self.sql("DROP TRIGGER job_event_update")
        self.sql("""CREATE TRIGGER job_event_update AFTER UPDATE ON job
                     BEGIN SELECT 1; END""")
        with self.assertRaises(DatabaseError):
            run_one(self.path)
        self.assertEqual(self.sql("SELECT state FROM job"),[("queued",)])

    def test_missing_required_queue_index_denies_operation(self):
        initialize(self.path)
        self.sql("DROP INDEX job_queue_order")
        with self.assertRaises(DatabaseError):
            self.add()

    def test_incomplete_legacy_schema_not_silently_upgraded(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            for statement in MIGRATION_1+MIGRATION_2+MIGRATION_3+MIGRATION_4:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=4")
            conn.execute("DROP TRIGGER job_no_delete")
        with self.assertRaises(DatabaseError):
            initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"),[(4,)])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='job_event'"),[])

    def test_invalid_database_file_is_not_overwritten(self):
        original=b"not a sqlite database\x00fixture"
        self.path.write_bytes(original)
        for operation in (lambda: initialize(self.path), lambda: read_state(self.path), self.add):
            with self.assertRaises(sqlite3.DatabaseError):
                operation()
        self.assertEqual(self.path.read_bytes(),original)

    def test_stopped_ordinary_database_backup_restore(self):
        initialize(self.path)
        self.add()
        emergency_stop(self.path)
        backup=self.path.with_name("backup.sqlite")
        with contextlib.closing(sqlite3.connect(self.path)) as source, \
             contextlib.closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        # No worker is allowed on either ordinary database.
        self.assertEqual(read_state(backup),read_state(self.path))
        self.assertTrue(read_state(backup).emergency_stop)
        self.assertEqual(list_jobs(backup),list_jobs(self.path))
        self.assertEqual(list_events(backup),list_events(self.path))
        self.assertEqual(list_governance_events(backup),list_governance_events(self.path))
        with contextlib.closing(sqlite3.connect(backup)) as target:
            self.assertEqual(target.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(target.execute("PRAGMA foreign_key_check").fetchall(),[])
        with self.assertRaises(DatabaseError):
            run_one(backup)

    def test_concurrent_subprocess_replay_is_single_registration(self):
        initialize(self.path)
        code=("from pathlib import Path; import sys; from youtube_manager.jobs import enqueue; "
              "j=enqueue(Path(sys.argv[1]),kind='intake',subject_id='recording:fixture',"
              "idempotency_key='fixture:process'); print(j.id)")
        env=os.environ | {"PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src")}
        def register(_):
            result=subprocess.run([sys.executable,"-c",code,str(self.path)],env=env,
                                  capture_output=True,text=True,check=True,timeout=10)
            return result.stdout.strip()
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids=list(pool.map(register,range(12)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(len(list_jobs(self.path)),1)
        self.assertEqual(len(list_events(self.path)),1)

    def test_completed_synthetic_graph_reconciles_with_audit_and_database_integrity(self):
        initialize_synthetic(self.path)
        first=self.add("parent",kind="synthetic.pass",subject="synthetic:parent")
        enqueue(self.path,kind="synthetic.fail",subject_id="synthetic:child",
                idempotency_key="child",depends_on=(first.id,))
        enqueue(self.path,kind="synthetic.pass",subject_id="synthetic:grandchild",
                idempotency_key="grandchild",depends_on=(2,))
        self.assertIsNotNone(run_one(self.path))
        self.assertIsNotNone(run_one(self.path))
        self.assertIsNone(run_one(self.path))
        self.assertEqual(self.sql("PRAGMA integrity_check"),[("ok",)])
        self.assertEqual(self.sql("PRAGMA foreign_key_check"),[])
        jobs=list_jobs(self.path)
        self.assertEqual([j.state.value for j in jobs],["succeeded","quarantined","quarantined"])
        for job in jobs:
            event=list_events(self.path,job_id=job.id)[-1]
            self.assertEqual((event.to_state,event.attempt,event.fencing_token),
                             (job.state.value,job.attempt,job.fencing_token))


if __name__=="__main__":
    unittest.main()
