import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager.audit import list_events, list_governance_events, operational_summary
from youtube_manager.cli import main
from youtube_manager.database import (
    APPLICATION_ID, MIGRATION_1, MIGRATION_2, MIGRATION_3, MIGRATION_4, MIGRATION_5,
    emergency_stop, initialize,
)
from youtube_manager.jobs import JobState, cancel, enqueue, get_job, list_jobs
from youtube_manager.synthetic_worker import (
    StaleLease, _claim, _complete, heartbeat, initialize_synthetic, recover, run_one,
)


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "private-token-123.sqlite"

    def sql(self, statement, params=()):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("PRAGMA recursive_triggers=ON")
            return conn.execute(statement,params).fetchall()

    def add(self, key="private-key-secret", kind="synthetic.pass", subject="synthetic:private-subject-secret"):
        return enqueue(self.path, kind=kind, subject_id=subject, idempotency_key=key)

    def v4(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("BEGIN")
            for statement in MIGRATION_1+MIGRATION_2+MIGRATION_3+MIGRATION_4:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=4")
            conn.execute("""INSERT INTO job(kind,subject_id,idempotency_key,state,policy_revision)
                            VALUES('intake','recording:private','old','queued',1)""")

    def test_migration_baseline_not_fabricated_history(self):
        self.v4()
        initialize(self.path)
        event, = list_events(self.path)
        self.assertEqual(event.event_type,"baseline_snapshot")
        self.assertIsNone(event.from_state)
        self.assertEqual(event.to_state,"queued")
        initialize(self.path)
        self.assertEqual(list_events(self.path),(event,))
        self.assertEqual(self.sql("PRAGMA user_version"),[(10,)])

    def test_migration_audit_failure_rolls_back(self):
        self.v4()
        with patch("youtube_manager.database.MIGRATION_5",MIGRATION_5+("INVALID SQL",)):
            with self.assertRaises(sqlite3.OperationalError):
                initialize(self.path)
        self.assertEqual(self.sql("PRAGMA user_version"),[(4,)])
        self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='job_event'"),[])
        self.assertEqual(self.sql("SELECT state FROM job"),[("queued",)])

    def test_lifecycle_events_and_correlation(self):
        initialize_synthetic(self.path)
        job = self.add()
        claim = _claim(self.path,lease_seconds=1)
        heartbeat(self.path,claim,lease_seconds=30)
        _complete(self.path,claim,JobState.SUCCEEDED)
        events = list_events(self.path,job_id=job.id)
        self.assertEqual([event.event_type for event in events],
                         ["registered","state_changed","lease_changed","state_changed"])
        self.assertEqual([(event.from_state,event.to_state) for event in events],
                         [(None,"queued"),("queued","running"),("running","running"),("running","succeeded")])
        self.assertEqual([event.attempt for event in events],[0,1,1,1])
        self.assertEqual([event.fencing_token for event in events],[0,1,1,1])
        self.assertTrue(all(event.public()["job_correlation_id"]==f"job:{job.id}" for event in events))
        self.assertEqual(events[-1].public()["attempt_correlation_id"],f"job:{job.id}:attempt:1")

    def test_concurrent_duplicate_registration_does_not_duplicate_event(self):
        initialize(self.path)
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = list(pool.map(lambda _: self.add(),range(20)))
        self.assertEqual(len({job.id for job in jobs}),1)
        self.assertEqual(len(list_events(self.path)),1)
        cancel(self.path,jobs[0].id)
        cancel(self.path,jobs[0].id)
        self.assertEqual([event.to_state for event in list_events(self.path)],["queued","cancelled"])

    def test_audit_failure_rolls_back_registration(self):
        initialize(self.path)
        self.sql("""CREATE TRIGGER audit_fail BEFORE INSERT ON job_event
                    BEGIN SELECT RAISE(ABORT,'audit failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add()
        self.assertEqual(list_jobs(self.path),())
        self.assertEqual(list_events(self.path),())

    def test_audit_failure_rolls_back_completion(self):
        initialize_synthetic(self.path)
        job = self.add()
        claim = _claim(self.path)
        self.sql("""CREATE TRIGGER audit_fail BEFORE INSERT ON job_event WHEN NEW.to_state='succeeded'
                     BEGIN SELECT RAISE(ABORT,'audit failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            _complete(self.path,claim,JobState.SUCCEEDED)
        self.assertEqual(get_job(self.path,job.id).state,JobState.RUNNING)
        self.assertEqual([event.to_state for event in list_events(self.path)],["queued","running"])

    def test_append_only_guards(self):
        initialize(self.path)
        self.add()
        for sql in ("UPDATE job_event SET to_state='cancelled'",
                    "DELETE FROM job_event",
                    "INSERT OR REPLACE INTO job_event(id,job_id,event_type,to_state,attempt,fencing_token,policy_revision) "
                    "VALUES(1,1,'registered','queued',0,0,1)",
                    "UPDATE governance_event SET action='modified'",
                    "DELETE FROM governance_event"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.sql(sql)
        self.assertEqual(len(list_events(self.path)),1)

    def test_redaction_does_not_expose_input_or_unstructured_reason(self):
        initialize(self.path)
        job = self.add()
        self.sql("UPDATE job SET failure_reason=? WHERE id=?",("Bearer secret-A-123\nprivate",job.id))
        records = [event.public() for event in list_events(self.path)]
        encoded = json.dumps(records)
        for private in ("private-key-secret","private-subject-secret","secret-A-123","private-token-123"):
            self.assertNotIn(private, encoded)
        self.assertEqual(records[-1]["reason_code"],"redacted")

    def test_retry_and_recovery_reason_codes(self):
        initialize_synthetic(self.path)
        job = self.add(kind="synthetic.retry")
        result = run_one(self.path)
        self.assertEqual(result.state,JobState.RETRY_WAIT)
        self.assertEqual(list_events(self.path)[-1].reason_code,"synthetic_transient")
        self.sql("UPDATE job SET next_run_at='2000-01-01T00:00:00.000Z' WHERE id=?",(job.id,))
        claim = _claim(self.path)
        self.sql("UPDATE job SET lease_until='2000-01-01T00:00:00.000Z' WHERE id=?",(job.id,))
        recover(self.path)
        self.assertEqual(list_events(self.path)[-1].reason_code,"lease_expired")
        with self.assertRaises(StaleLease):
            _complete(self.path,claim,JobState.SUCCEEDED)

    def test_logging_allowlist_and_failure_diagnostic(self):
        initialize(self.path)
        with self.assertLogs("youtube_manager.operations",level="INFO") as logs:
            self.add()
            with self.assertRaises(ValueError):
                self.add(key="private input secret")
        records = [json.loads(record.getMessage()) for record in logs.records]
        self.assertEqual([record["outcome"] for record in records],["completed","failed"])
        self.assertEqual(records[-1]["error_code"],"invalid_input")
        self.assertEqual(records[0]["job_correlation_id"],"job:1")
        self.assertNotEqual(records[0]["correlation_id"],records[1]["correlation_id"])
        encoded=json.dumps(records)
        for private in ("private-key-secret","private-subject-secret","private input secret","private-token-123"):
            self.assertNotIn(private,encoded)

    def test_worker_log_distinguishes_operation_completion_from_job_failure(self):
        initialize_synthetic(self.path)
        self.add(kind="synthetic.fail")
        with self.assertLogs("youtube_manager.operations",level="INFO") as logs:
            run_one(self.path)
        record=json.loads(logs.records[-1].getMessage())
        self.assertEqual(record["outcome"],"completed")
        self.assertEqual(record["job_state"],"quarantined")
        self.assertEqual(record["reason_code"],"synthetic_permanent")

    def test_logging_failure_does_not_change_committed_result(self):
        initialize(self.path)
        with patch("youtube_manager.diagnostics.LOGGER.log",side_effect=OSError("private failure")):
            job = self.add()
        self.assertEqual(get_job(self.path,job.id),job)

    def test_read_only_pagination_and_summary(self):
        initialize_synthetic(self.path)
        first=self.add("a")
        second=self.add("b")
        cancel(self.path,second.id)
        _claim(self.path)
        self.sql("UPDATE job SET lease_until='2000-01-01T00:00:00.000Z' WHERE id=?",(first.id,))
        emergency_stop(self.path)
        events=list_events(self.path)
        self.assertEqual(list_events(self.path,limit=2),events[:2])
        self.assertEqual(list_events(self.path,after_id=events[1].id),events[2:])
        self.assertTrue(all(e.job_id==first.id for e in list_events(self.path,job_id=first.id)))
        summary=operational_summary(self.path)
        self.assertEqual(summary["job_counts"]["running"],1)
        self.assertEqual(summary["job_counts"]["cancelled"],1)
        self.assertEqual(summary["expired_claims"],1)
        self.assertEqual(summary["total_jobs"],2)
        self.assertEqual(summary["job_event_count"],len(events))
        self.assertTrue(summary["emergency_stop"])
        self.assertFalse(summary["processing_enabled"])
        self.assertEqual([e["action"] for e in list_governance_events(self.path)],
                         ["INITIALIZED","EMERGENCY_STOP"])
        self.assertEqual(list_events(self.path),events)

    def test_readers_never_create_missing_database(self):
        for reader in (list_events,list_governance_events,operational_summary):
            with self.assertRaises(sqlite3.OperationalError):
                reader(self.path)
            self.assertFalse(self.path.exists())

    def test_cli_commands_return_json(self):
        initialize(self.path)
        self.add()
        for command, expected in (("diagnostics","total_jobs"),("audit-events","event_type"),
                                  ("governance-events","action")):
            output=io.StringIO()
            with patch("sys.argv",["youtube-manager",command,"--db",str(self.path)]),contextlib.redirect_stdout(output):
                self.assertEqual(main(),0)
            data=json.loads(output.getvalue())
            self.assertIn(expected,data if isinstance(data,dict) else data[0])


if __name__=="__main__":
    unittest.main()
