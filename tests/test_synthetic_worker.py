import contextlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager.database import (
    APPLICATION_ID, MIGRATION_1, MIGRATION_2, MIGRATION_3,
    emergency_stop, initialize, read_state,
)
from youtube_manager.jobs import (
    IdempotencyConflict, InvalidTransition, JobNotFound, JobState, QueueError,
    cancel, dependencies, enqueue, get_job, list_jobs,
)
from youtube_manager.synthetic_worker import initialize_synthetic, run_one


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "worker.sqlite"

    def sql(self, statement, params=()):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(statement, params).fetchall()

    def add(self, key, kind="synthetic.pass", subject="synthetic:fixture", deps=()):
        return enqueue(self.path, kind=kind, subject_id=subject,
                       idempotency_key=key, depends_on=deps)

    def v2(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            for statement in MIGRATION_1 + MIGRATION_2:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=2")
            conn.execute("INSERT INTO job(kind,subject_id,idempotency_key,state,policy_revision) "
                         "VALUES('intake','recording:old','old','queued',1)")

    def test_v2_upgrade_preserves_old_queue_without_synthetic_marker(self):
        self.v2()
        initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"), [(10,)])
        self.assertEqual(get_job(self.path, 1).idempotency_key, "old")
        self.assertEqual(dependencies(self.path, 1), ())
        with self.assertRaises(QueueError):
            run_one(self.path)

    def test_failed_v3_migration_rolls_back(self):
        self.v2()
        with patch("youtube_manager.database.MIGRATION_3", MIGRATION_3 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"), [(2,)])
        self.assertEqual(self.sql("SELECT idempotency_key FROM job"), [("old",)])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='job_dependency'"), [])
        initialize(self.path)

    def test_worker_cannot_convert_or_run_normal_database(self):
        initialize(self.path)
        self.add("normal")
        with self.assertRaises(FileExistsError):
            initialize_synthetic(self.path)
        with self.assertRaises(QueueError):
            run_one(self.path)
        self.assertEqual(list_jobs(self.path)[0].state, JobState.QUEUED)

    def test_success_and_failure_are_durable(self):
        initialize_synthetic(self.path)
        good = self.add("good")
        bad = self.add("bad", kind="synthetic.fail")
        self.assertEqual(run_one(self.path).state, JobState.SUCCEEDED)
        self.assertEqual(run_one(self.path).state, JobState.QUARANTINED)
        self.assertIsNone(run_one(self.path))
        self.assertEqual(get_job(self.path, good.id).attempt, 1)
        self.assertEqual(get_job(self.path, bad.id).state, JobState.QUARANTINED)
        self.assertFalse(read_state(self.path).status()["processing_enabled"])
        self.assertFalse(read_state(self.path).status()["publishing_enabled"])

    def test_real_and_unknown_jobs_never_run(self):
        initialize_synthetic(self.path)
        real = self.add("real", kind="intake", subject="recording:1")
        unknown = self.add("unknown", kind="synthetic.unknown")
        wrong_subject = self.add("wrong", subject="recording:1")
        self.assertIsNone(run_one(self.path))
        for job in (real, unknown, wrong_subject):
            self.assertEqual(get_job(self.path, job.id).state, JobState.QUEUED)

    def test_dependencies_enforced_in_order(self):
        initialize_synthetic(self.path)
        parent = self.add("parent")
        child = self.add("child", deps=(parent.id,))
        grandchild = self.add("grandchild", deps=(child.id,))
        self.assertEqual(dependencies(self.path, child.id), (parent.id,))
        for job in (parent, child, grandchild):
            self.assertEqual(run_one(self.path).id, job.id)
        self.assertIsNone(run_one(self.path))

    def test_dependency_replay_is_set_order_independent(self):
        initialize(self.path)
        first, second = self.add("a"), self.add("b")
        original = self.add("c", deps=(first.id, second.id))
        self.assertEqual(self.add("c", deps=(second.id, first.id)), original)
        with self.assertRaises(IdempotencyConflict):
            self.add("c", deps=(first.id,))

    def test_missing_and_duplicate_dependencies_rejected(self):
        initialize(self.path)
        parent = self.add("parent")
        with self.assertRaises(JobNotFound):
            self.add("missing", deps=(999,))
        with self.assertRaises(ValueError):
            self.add("duplicate", deps=(parent.id,parent.id))
        self.assertEqual(len(list_jobs(self.path)), 1)

    def test_dependency_graph_cannot_cycle(self):
        initialize(self.path)
        first = self.add("a")
        second = self.add("b", deps=(first.id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("INSERT INTO job_dependency VALUES(?,?)", (first.id, second.id))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("DELETE FROM job_dependency")

    def test_failed_cancelled_and_non_synthetic_parents_block_children(self):
        initialize_synthetic(self.path)
        fail = self.add("fail", kind="synthetic.fail")
        cancelled = self.add("cancel")
        cancel(self.path,cancelled.id)
        real = self.add("real",kind="intake", subject="recording:1")
        for i, parent in enumerate((fail,cancelled,real)):
            self.add(f"child:{i}", deps=(parent.id,))
        self.assertEqual(run_one(self.path).id, fail.id)
        self.assertIsNone(run_one(self.path))
        self.assertTrue(all(job.state is JobState.QUARANTINED for job in list_jobs(self.path)[3:]))

    def test_registration_rolls_back_if_dependency_write_fails(self):
        initialize(self.path)
        parent = self.add("a")
        self.sql("""CREATE TRIGGER fail_dep BEFORE INSERT ON job_dependency
                    BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add("b",deps=(parent.id,))
        self.assertEqual(list_jobs(self.path),(parent,))

    def test_concurrent_claim_executes_each_job_once(self):
        initialize_synthetic(self.path)
        jobs = [self.add(f"job:{i}") for i in range(16)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: run_one(self.path), range(24)))
        completed = [result.id for result in results if result is not None]
        self.assertCountEqual(completed, [job.id for job in jobs])
        self.assertTrue(all(job.attempt == 1 and job.state is JobState.SUCCEEDED
                            for job in list_jobs(self.path)))

    def test_stop_before_claim_and_during_execution(self):
        initialize_synthetic(self.path)
        job = self.add("first")
        waiting = self.add("waiting")
        def stop_during_claim(_):
            emergency_stop(self.path)
            return JobState.SUCCEEDED
        with patch("youtube_manager.synthetic_worker._execute", side_effect=stop_during_claim):
            self.assertEqual(run_one(self.path).state, JobState.QUARANTINED)
        self.assertIsNone(run_one(self.path))
        self.assertTrue(read_state(self.path).emergency_stop)
        self.assertEqual(get_job(self.path,job.id).state, JobState.QUARANTINED)
        self.assertEqual(get_job(self.path,waiting.id).state, JobState.QUEUED)

    def test_interruption_leaves_running_without_replay(self):
        initialize_synthetic(self.path)
        job = self.add("interrupted")
        with patch("youtube_manager.synthetic_worker._execute", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                run_one(self.path)
        self.assertEqual(get_job(self.path, job.id).state, JobState.RUNNING)
        self.assertIsNone(run_one(self.path))
        with self.assertRaises(InvalidTransition):
            cancel(self.path, job.id)

    def test_success_completion_failure_leaves_running(self):
        initialize_synthetic(self.path)
        job = self.add("completion-failure")
        self.sql("""CREATE TRIGGER reject_completion BEFORE UPDATE OF state ON job
                     WHEN NEW.state='succeeded' BEGIN SELECT RAISE(ABORT,'injected'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            run_one(self.path)
        self.assertEqual(get_job(self.path,job.id).state, JobState.RUNNING)
        self.assertIsNone(run_one(self.path))

    def test_future_job_not_claimed(self):
        initialize_synthetic(self.path)
        job = self.add("future")
        self.sql("UPDATE job SET next_run_at='9999-01-01T00:00:00.000Z'")
        self.assertIsNone(run_one(self.path))
        self.assertEqual(get_job(self.path,job.id).state, JobState.QUEUED)


if __name__ == "__main__":
    unittest.main()
