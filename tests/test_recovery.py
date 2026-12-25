import contextlib
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from youtube_manager.database import (
    APPLICATION_ID, MIGRATION_1, MIGRATION_2, MIGRATION_3, MIGRATION_4,
    emergency_stop, initialize,
)
from youtube_manager.jobs import JobState, QueueError, cancel, enqueue, get_job
from youtube_manager.synthetic_worker import (
    StaleLease, _claim, _complete, heartbeat, initialize_synthetic, recover, run_one,
)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "recovery.sqlite"

    def sql(self, statement, params=()):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            return conn.execute(statement, params).fetchall()

    def add(self, key="job", kind="synthetic.pass", deps=(), path=None):
        return enqueue(path or self.path, kind=kind, subject_id="synthetic:test",
                       idempotency_key=key, depends_on=deps)

    def age(self, job_id, column):
        assert column in ("lease_until", "next_run_at")
        self.sql(f"UPDATE job SET {column}='2000-01-01T00:00:00.000Z' WHERE id=?", (job_id,))

    def v3(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            for statement in MIGRATION_1 + MIGRATION_2 + MIGRATION_3:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=3")
            conn.execute("INSERT INTO synthetic_harness VALUES(1)")
            conn.execute("""INSERT INTO job(kind,subject_id,idempotency_key,state,attempt,fencing_token,policy_revision)
                            VALUES('synthetic.pass','synthetic:old','old','running',1,1,1)""")

    def test_v3_unleased_claim_quarantined_not_replayed(self):
        self.v3()
        initialize(self.path)
        job = get_job(self.path, 1)
        self.assertEqual(job.state, JobState.QUARANTINED)
        self.assertEqual(job.failure_reason,"legacy_unleased_claim")
        self.assertIsNone(run_one(self.path))
        self.assertEqual(self.sql("PRAGMA user_version"),[(10,)])

    def test_v4_failure_rolls_back_migration_and_legacy_job(self):
        self.v3()
        with patch("youtube_manager.database.MIGRATION_4", MIGRATION_4 + ("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"),[(3,)])
        self.assertEqual(self.sql("SELECT state FROM job"),[("running",)])
        self.assertNotIn("failure_reason", [r[1] for r in self.sql("PRAGMA table_info(job)")])

    def test_flaky_job_waits_then_succeeds(self):
        initialize_synthetic(self.path)
        job = self.add(kind="synthetic.flaky")
        failed = run_one(self.path)
        self.assertEqual(failed.state,JobState.RETRY_WAIT)
        self.assertEqual(failed.attempt,1)
        self.assertGreater(failed.next_run_at,failed.updated_at)
        self.assertIsNone(run_one(self.path))
        self.age(job.id,"next_run_at")
        result = run_one(self.path)
        self.assertEqual(result.state,JobState.SUCCEEDED)
        self.assertEqual((result.attempt,result.fencing_token),(2,2))
        self.assertIsNone(result.failure_reason)

    def test_retry_exhaustion_and_backoff(self):
        initialize_synthetic(self.path)
        job = self.add(kind="synthetic.retry")
        first = run_one(self.path)
        self.assertEqual(first.state, JobState.RETRY_WAIT)
        self.age(job.id,"next_run_at")
        second = run_one(self.path)
        self.assertEqual(second.state, JobState.RETRY_WAIT)
        from datetime import datetime
        delta = datetime.fromisoformat(second.next_run_at)-datetime.fromisoformat(second.updated_at)
        self.assertEqual(delta.total_seconds(),2)
        self.age(job.id,"next_run_at")
        third = run_one(self.path)
        self.assertEqual(third.state, JobState.QUARANTINED)
        self.assertEqual(third.attempt,3)
        self.assertEqual(third.failure_reason,"retry_exhausted:synthetic_transient")
        self.assertIsNone(run_one(self.path))

    def test_heartbeat_extends_never_shortens_and_stop_denies(self):
        initialize_synthetic(self.path)
        self.add()
        claim = _claim(self.path,lease_seconds=2)
        renewed = heartbeat(self.path,claim,lease_seconds=30)
        self.assertGreater(renewed.job.lease_until,claim.job.lease_until)
        shortened = heartbeat(self.path,claim,lease_seconds=1)
        self.assertEqual(shortened.job.lease_until,renewed.job.lease_until)
        emergency_stop(self.path)
        with self.assertRaises(QueueError):
            heartbeat(self.path,claim)
        self.assertEqual(_complete(self.path,claim,JobState.SUCCEEDED).state,JobState.QUARANTINED)

    def test_expired_claim_denied_even_before_recovery(self):
        initialize_synthetic(self.path)
        job = self.add()
        claim = _claim(self.path)
        self.age(job.id,"lease_until")
        for operation in (lambda: heartbeat(self.path,claim),
                          lambda: _complete(self.path,claim,JobState.SUCCEEDED)):
            with self.assertRaises(StaleLease):
                operation()
        self.assertEqual(get_job(self.path,job.id).state,JobState.RUNNING)

    def test_recovered_claim_fences_old_worker(self):
        initialize_synthetic(self.path)
        job = self.add()
        old = _claim(self.path)
        self.age(job.id,"lease_until")
        self.assertEqual(recover(self.path).expired_claims,1)
        self.assertEqual(recover(self.path).expired_claims,0)
        self.age(job.id,"next_run_at")
        new = _claim(self.path)
        self.assertEqual(new.job.fencing_token,2)
        for operation in (lambda: heartbeat(self.path,old),
                          lambda: _complete(self.path,old,JobState.SUCCEEDED)):
            with self.assertRaises(StaleLease):
                operation()
        self.assertEqual(_complete(self.path,new,JobState.SUCCEEDED).state,JobState.SUCCEEDED)

    def test_cross_database_claim_denied(self):
        initialize_synthetic(self.path)
        other = self.path.with_name("other.sqlite")
        initialize_synthetic(other)
        self.add()
        self.add(path=other)
        first = _claim(self.path)
        second = _claim(other)
        self.assertEqual(first.job.id,second.job.id)
        with self.assertRaises(StaleLease):
            _complete(other,first,JobState.SUCCEEDED)
        self.assertEqual(_complete(other,second,JobState.SUCCEEDED).state,JobState.SUCCEEDED)

    def test_stop_quarantines_expired_and_prevents_new_claim(self):
        initialize_synthetic(self.path)
        job = self.add()
        waiting = self.add("waiting")
        _claim(self.path)
        emergency_stop(self.path)
        self.age(job.id,"lease_until")
        self.assertEqual(recover(self.path).expired_claims,1)
        self.assertEqual(get_job(self.path,job.id).failure_reason,"emergency_stop")
        self.assertIsNone(run_one(self.path))
        self.assertEqual(get_job(self.path,waiting.id).state,JobState.QUEUED)

    def test_dependency_failure_propagates_transitively(self):
        initialize_synthetic(self.path)
        parent = self.add("parent",kind="synthetic.fail")
        child = self.add("child",deps=(parent.id,))
        grandchild = self.add("grandchild",deps=(child.id,))
        self.assertEqual(run_one(self.path).id,parent.id)
        self.assertEqual(recover(self.path).blocked_dependencies,2)
        for job in (child,grandchild):
            current = get_job(self.path,job.id)
            self.assertEqual(current.state,JobState.QUARANTINED)
            self.assertEqual(current.attempt,0)
            self.assertEqual(current.failure_reason,"dependency_failed")

    def test_cancel_retry_wait_blocks_child(self):
        initialize_synthetic(self.path)
        parent = self.add("parent",kind="synthetic.retry")
        child = self.add("child",deps=(parent.id,))
        self.assertEqual(run_one(self.path).state,JobState.RETRY_WAIT)
        self.assertEqual(cancel(self.path,parent.id).state,JobState.CANCELLED)
        recover(self.path)
        self.assertEqual(get_job(self.path,child.id).state,JobState.QUARANTINED)

    def test_concurrent_recovery_single_expired_transition(self):
        initialize_synthetic(self.path)
        job = self.add()
        _claim(self.path)
        self.age(job.id,"lease_until")
        with ThreadPoolExecutor(max_workers=6) as pool:
            reports = list(pool.map(lambda _: recover(self.path),range(12)))
        self.assertEqual(sum(report.expired_claims for report in reports),1)
        self.assertEqual(get_job(self.path,job.id).attempt,1)

    def test_expired_final_attempt_quarantined(self):
        initialize_synthetic(self.path)
        job = self.add()
        for attempt in range(1, 4):
            claim = _claim(self.path)
            self.assertEqual(claim.job.attempt, attempt)
            self.age(job.id, "lease_until")
            recover(self.path)
            if attempt < 3:
                self.age(job.id, "next_run_at")
        result = get_job(self.path, job.id)
        self.assertEqual(result.state, JobState.QUARANTINED)
        self.assertEqual(result.failure_reason, "retry_exhausted:lease_expired")
        self.assertIsNone(run_one(self.path))

    def test_recovery_batch_limit(self):
        initialize_synthetic(self.path)
        parent = self.add("parent", kind="synthetic.fail")
        for i in range(101):
            self.add(f"child:{i}", deps=(parent.id,))
        run_one(self.path)
        self.assertEqual(recover(self.path).blocked_dependencies, 100)
        self.assertEqual(recover(self.path).blocked_dependencies, 1)
        self.assertEqual(recover(self.path).blocked_dependencies, 0)

    def test_real_process_kill_then_natural_expiry_and_restart(self):
        initialize_synthetic(self.path)
        job = self.add()
        code = ("from pathlib import Path; import sys,time; "
                "from youtube_manager.synthetic_worker import _claim; "
                "claim=_claim(Path(sys.argv[1]),lease_seconds=1); "
                "print(claim.job.id, flush=True); time.sleep(60)")
        env = os.environ | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        marker = self.path.with_suffix(".marker")
        with marker.open("w") as stream:
            process = subprocess.Popen([sys.executable,"-c",code,str(self.path)],stdout=stream,stderr=subprocess.DEVNULL,env=env)
            try:
                deadline = time.monotonic()+5
                while not marker.read_text().strip() and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertEqual(marker.read_text().strip(),str(job.id))
                process.kill()
                self.assertNotEqual(process.wait(timeout=5),0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        self.assertEqual(get_job(self.path,job.id).state,JobState.RUNNING)
        deadline = time.monotonic()+5
        while get_job(self.path,job.id).state is JobState.RUNNING and time.monotonic()<deadline:
            recover(self.path)
            time.sleep(.03)
        self.assertEqual(get_job(self.path,job.id).state,JobState.RETRY_WAIT)
        code = ("from pathlib import Path; import sys,time; "
                "from youtube_manager.synthetic_worker import run_one; "
                "db=Path(sys.argv[1]); deadline=time.monotonic()+5; job=run_one(db);\n"
                "while job is None and time.monotonic()<deadline:\n time.sleep(.03); job=run_one(db)\n"
                "print(job.id,job.attempt,job.state.value)")
        result = subprocess.run([sys.executable,"-c",code,str(self.path)],env=env,
                                text=True,capture_output=True,check=True,timeout=7)
        self.assertEqual(result.stdout.strip(),f"{job.id} 2 succeeded")
        self.assertEqual(get_job(self.path,job.id).fencing_token,2)


if __name__ == "__main__":
    unittest.main()
