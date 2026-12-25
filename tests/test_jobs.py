import contextlib
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager.database import (
    APPLICATION_ID, MIGRATION_1, MIGRATION_2, DatabaseError, emergency_stop, initialize, read_state,
)
from youtube_manager.jobs import (
    IdempotencyConflict, JobNotFound, JobState, QueueError, cancel, enqueue, get_job, list_jobs,
)


class JobTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "queue.sqlite"

    def sql(self, statement, params=()):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(statement, params).fetchall()

    def add(self, key="source:1", kind="intake", subject="recording:1"):
        return enqueue(self.path, kind=kind, subject_id=subject, idempotency_key=key)

    def version_one(self, *, stopped=False):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            for statement in MIGRATION_1:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute("PRAGMA user_version = 1")
            if stopped:
                conn.execute("UPDATE runtime_state SET emergency_stop = 1")
                conn.execute("INSERT INTO governance_event(action,policy_revision) VALUES('EMERGENCY_STOP',1)")

    def test_v1_upgrade_preserves_stop_and_events(self):
        self.version_one(stopped=True)
        self.assertTrue(initialize(self.path).emergency_stop)
        self.assertEqual(self.sql("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.sql("SELECT action FROM governance_event ORDER BY id"),
                         [("INITIALIZED",), ("EMERGENCY_STOP",)])
        self.assertEqual(list_jobs(self.path), ())
        with self.assertRaises(QueueError):
            self.add()

    def test_v1_upgrade_failure_rolls_back(self):
        self.version_one(stopped=True)
        with patch("youtube_manager.database.MIGRATION_2", MIGRATION_2 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"), [(1,)])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='job'"), [])
        self.assertEqual(self.sql("SELECT emergency_stop FROM runtime_state"), [(1,)])
        self.assertTrue(initialize(self.path).emergency_stop)

    def test_invalid_v1_rejected_before_migration(self):
        self.version_one()
        self.sql("UPDATE runtime_state SET mode='AUTONOMOUS'")
        with self.assertRaises(DatabaseError):
            initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"), [(1,)])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='job'"), [])

    def test_queue_registration_and_replay(self):
        initialize(self.path)
        job = self.add()
        self.assertEqual(job.state, JobState.QUEUED)
        self.assertEqual(job.attempt, 0)
        self.assertEqual(job.fencing_token, 0)
        self.assertIsNone(job.lease_until)
        self.assertEqual(job.policy_revision, 1)
        self.assertEqual(self.add(), job)
        self.assertEqual(get_job(self.path, job.id), job)
        self.assertEqual(list_jobs(self.path), (job,))
        self.assertFalse(read_state(self.path).status()["processing_enabled"])

    def test_conflicting_key_rejected(self):
        initialize(self.path)
        job = self.add()
        for params in ({"subject": "recording:2"}, {"kind": "render"}):
            with self.subTest(params=params), self.assertRaises(IdempotencyConflict):
                self.add(**params)
        self.assertEqual(list_jobs(self.path), (job,))

    def test_concurrent_duplicate_registration(self):
        initialize(self.path)
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(lambda _: self.add(), range(30)))
        self.assertEqual(len({j.id for j in jobs}), 1)
        self.assertEqual(len(list_jobs(self.path)), 1)

    def test_concurrent_conflicting_registration(self):
        initialize(self.path)
        def register(subject):
            try:
                return self.add(subject=subject)
            except IdempotencyConflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(register, ("recording:1", "recording:2")))
        self.assertEqual(sum(job is not None for job in results), 1)
        self.assertEqual(len(list_jobs(self.path)), 1)

    def test_cancel_keeps_identity_and_is_idempotent(self):
        initialize(self.path)
        job = self.add()
        cancelled = cancel(self.path, job.id)
        self.assertEqual(cancelled.state, JobState.CANCELLED)
        self.assertEqual(cancel(self.path, job.id), cancelled)
        self.assertEqual(self.add(), cancelled)
        self.assertEqual(get_job(self.path, job.id), cancelled)

    def test_stop_blocks_new_intents_but_allows_read_and_cancel(self):
        initialize(self.path)
        job = self.add()
        emergency_stop(self.path)
        with self.assertRaises(QueueError):
            self.add(key="different")
        self.assertEqual(self.add(), job)
        self.assertEqual(cancel(self.path, job.id).state, JobState.CANCELLED)
        self.assertTrue(read_state(self.path).emergency_stop)

    def test_queue_operations_never_create_database(self):
        for operation in (self.add, lambda: get_job(self.path, 1),
                          lambda: list_jobs(self.path), lambda: cancel(self.path, 1)):
            with self.assertRaises(sqlite3.OperationalError):
                operation()
            self.assertFalse(self.path.exists())

    def test_queue_requires_current_schema(self):
        self.version_one()
        with self.assertRaises(DatabaseError):
            self.add()
        self.assertEqual(self.sql("PRAGMA user_version"), [(1,)])

    def test_failed_insert_rolls_back(self):
        initialize(self.path)
        self.sql("""CREATE TRIGGER fail_insert AFTER INSERT ON job
                    BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add()
        self.assertEqual(list_jobs(self.path), ())
        self.sql("DROP TRIGGER fail_insert")
        self.assertEqual(self.add().state, JobState.QUEUED)

    def test_failed_cancel_rolls_back(self):
        initialize(self.path)
        job = self.add()
        self.sql("""CREATE TRIGGER fail_cancel AFTER UPDATE OF state ON job
                    BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            cancel(self.path, job.id)
        self.assertEqual(get_job(self.path, job.id).state, JobState.QUEUED)

    def test_identity_cannot_be_updated_or_deleted(self):
        initialize(self.path)
        self.add()
        for sql in ("UPDATE job SET idempotency_key='other'", "DELETE FROM job"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.sql(sql)

    def test_unimplemented_execution_states_denied(self):
        initialize(self.path)
        job = self.add()
        self.sql("UPDATE job SET state='running'")
        for operation in (lambda: get_job(self.path, job.id), self.add,
                          lambda: cancel(self.path, job.id), lambda: list_jobs(self.path)):
            with self.assertRaises(QueueError):
                operation()

    def test_missing_job_and_invalid_inputs(self):
        initialize(self.path)
        for operation in (get_job, cancel):
            with self.assertRaises(JobNotFound):
                operation(self.path, 1)
            with self.assertRaises(ValueError):
                operation(self.path, True)
        for args in ({"key": ""}, {"kind": "../exec"}, {"subject": "x"*129}, {"key": "x\n"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.add(**args)
        self.assertEqual(list_jobs(self.path), ())

    def test_pagination(self):
        initialize(self.path)
        jobs = tuple(self.add(key=f"source:{i}") for i in range(5))
        self.assertEqual(list_jobs(self.path, limit=2), jobs[:2])
        self.assertEqual(list_jobs(self.path, after_id=jobs[1].id, limit=2), jobs[2:4])
        self.assertEqual(list_jobs(self.path, after_id=jobs[-1].id), ())
        for limit in (0, 1001, True):
            with self.assertRaises(ValueError):
                list_jobs(self.path, limit=limit)

    def test_restart_across_process(self):
        initialize(self.path)
        job = self.add()
        cancelled = cancel(self.path, job.id)
        code = ("from pathlib import Path; import sys; "
                "from youtube_manager.jobs import enqueue; "
                "j=enqueue(Path(sys.argv[1]), kind='intake', subject_id='recording:1', "
                "idempotency_key='source:1'); print(j.id, j.state.value)")
        result = subprocess.run([sys.executable, "-c", code, str(self.path)],
                                check=True, capture_output=True, text=True, timeout=10,
                                env=os.environ | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
        self.assertEqual(result.stdout.strip(), f"{cancelled.id} cancelled")


if __name__ == "__main__":
    unittest.main()
