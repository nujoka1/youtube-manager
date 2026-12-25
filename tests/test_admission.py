"""Integrated fixture admission, race and rollback checks; no real execution."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
from pathlib import Path
import sqlite3
from threading import Event
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager import admission, database as db
from youtube_manager.admission import (AdmissionError, AdmissionRequest, admit_fixture,
    register_fixture_recording, recheck_fixture_admission)
from youtube_manager.admission_schema import MIGRATION_8
from youtube_manager.intake import Completion, Limits, ingest_fixture, initialize_fixture_root
from youtube_manager.jobs import cancel, enqueue, get_job, JobState, QueueError, dependencies
from youtube_manager.rights import FixtureClaim, append_fixture_revision, fixture_evidence
from youtube_manager.rights_schema import RETAIN, TRANSCRIBE, PRIVATE_UPLOAD, DERIVE
from youtube_manager.synthetic_worker import initialize_synthetic, run_one

CHANNEL="UC"+"x"*22


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"synthetic.sqlite"
        self.root=Path(self.tmp.name)/"synthetic-root"
        initialize_synthetic(self.path)
        initialize_fixture_root(self.root)
        self.limits=Limits(100000,0)
        self.bytes=b"fixture bytes\x00"*20
        self.source=self.store(self.root)
        self.rec=self.register()
        self.claim=FixtureClaim(self.rec,1,1,"grant","fixture:evidence1","reviewer","actor","corr",
                                1000,2000,RETAIN|TRANSCRIBE|PRIVATE_UPLOAD,CHANNEL,1)
        self.evidence=self.get_evidence(self.claim)
        self.request=AdmissionRequest(self.rec,TRANSCRIBE,1,1)

    def conn(self):
        conn=sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        return conn

    def query(self, sql):
        with self.conn() as conn:
            return conn.execute(sql).fetchall()

    def store(self, root):
        name="synthetic-test.mp4"
        (root/"ready"/name).write_bytes(self.bytes)
        return ingest_fixture(root,Completion(name,len(self.bytes),hashlib.sha256(self.bytes).hexdigest()),
                              self.limits)

    def register(self, **kwargs):
        args=dict(registration_key="synthetic:rec1",provenance_ref="fixture:prov",
                  actor_ref="actor",correlation_id="corr")
        args.update(kwargs)
        return register_fixture_recording(self.path,self.root,self.source,self.limits,**args)

    def get_evidence(self, claim):
        return {claim.evidence_ref:fixture_evidence(claim,source_sha256=self.source.sha256)}

    def grant(self):
        append_fixture_revision(self.path,self.claim,expected_revision=0,evidence=self.evidence)

    def revoke(self):
        claim=replace(self.claim,revision=2,disposition="revoke",evidence_ref="fixture:revoke",
                      allowed_actions=0, valid_from_ms=None,expires_at_ms=None,destination_channel_id=None)
        append_fixture_revision(self.path,claim,expected_revision=1,evidence=self.get_evidence(claim))

    def admit(self, request=None, **kwargs):
        args=dict(clock=lambda:1500,evidence=self.evidence)
        args.update(kwargs)
        result=admit_fixture(self.path,self.root,request or self.request,self.limits,**args)
        self.assertFalse(result.execution_authorized)
        return result

    def recheck(self, job_id, **kwargs):
        args=dict(clock=lambda:1500,evidence=self.evidence)
        args.update(kwargs)
        result=recheck_fixture_admission(self.path,self.root,job_id,self.limits,**args)
        self.assertFalse(result.execution_authorized)
        return result

    def test_registration_replay_and_conflict(self):
        self.assertEqual(self.register(),self.rec)
        self.assertEqual(len(self.query("SELECT * FROM recording")),1)
        self.assertEqual(len(self.query("SELECT * FROM intake_event")),1)
        with self.assertRaisesRegex(AdmissionError,"registration_conflict"):
            self.register(provenance_ref="different")
        self.assertEqual(self.query("SELECT reason_code FROM admission_event ORDER BY id"),
                         [("registered",),("registration_replayed",),("registration_conflict",)])

    def test_same_bytes_multiple_recordings(self):
        other=self.register(registration_key="synthetic:rec2")
        self.assertNotEqual(other,self.rec)
        self.assertEqual(len(self.query("SELECT * FROM source_blob")),1)
        self.assertEqual(len(self.query("SELECT * FROM recording")),2)
        self.grant()
        self.assertEqual(self.admit(replace(self.request,recording_id=other)).reason,"rights_missing")

    def test_no_rights_then_atomic_admit_and_replay(self):
        denied=self.admit()
        self.assertEqual(denied.reason,"rights_missing")
        self.assertTrue(denied.audit_persisted)
        self.assertEqual(self.query("SELECT * FROM job"),[])
        self.grant()
        result=self.admit()
        self.assertTrue(result.eligible)
        self.assertTrue(result.audit_persisted)
        again=self.admit()
        self.assertEqual(again.reason,"replayed")
        self.assertEqual(again.job_id,result.job_id)
        self.assertEqual(len(self.query("SELECT * FROM job")),1)
        self.assertEqual(len(self.query("SELECT * FROM admission_binding")),1)
        self.assertEqual(len(self.query("SELECT * FROM job_event")),1)
        self.assertEqual(self.recheck(result.job_id).reason,"fixture_eligible")
        self.assertEqual(get_job(self.path,result.job_id).state,JobState.QUEUED)

    def test_rights_denials_and_channel_binding(self):
        self.grant()
        for request,kwargs,reason in (
                (replace(self.request,requested_actions=DERIVE),{},"actions_not_granted"),
                (replace(self.request,requested_actions=PRIVATE_UPLOAD,destination_channel_id="UC"+"y"*22),{},"channel_mismatch"),
                (replace(self.request,expected_policy_revision=2),{},"stale_policy"),
                (self.request,{"evidence":{}},"evidence_invalid"),
                (self.request,{"clock":lambda:2000},"rights_expired")):
            self.assertEqual(self.admit(request,**kwargs).reason,reason)
        self.assertFalse(self.query("SELECT * FROM job"))
        self.assertEqual(self.admit().reason,"clock_rollback")

    def test_channel_intent_is_inert(self):
        self.grant()
        request=replace(self.request,requested_actions=PRIVATE_UPLOAD,destination_channel_id=CHANNEL)
        result=self.admit(request)
        self.assertTrue(result.eligible)
        self.assertIsNone(run_one(self.path))
        self.assertEqual(get_job(self.path,result.job_id).state,JobState.QUEUED)
        self.assertFalse(db.read_state(self.path).status()["publishing_enabled"])

    def test_reserved_namespace_and_unbound_recheck(self):
        for kind,key in (("fixture.admission","plain"),("intake","fixture.admission:plain")):
            with self.assertRaises(QueueError):
                enqueue(self.path,kind=kind,subject_id="synthetic:rec",idempotency_key=key)
        unbound=enqueue(self.path,kind="intake",subject_id="synthetic:rec",idempotency_key="plain")
        self.assertEqual(self.recheck(unbound.id).reason,"binding_invalid")
        self.assertEqual(self.recheck(999).reason,"job_missing")

    def test_revocation_blocks_replay_and_recheck(self):
        self.grant()
        result=self.admit()
        self.revoke()
        self.assertEqual(self.admit().reason,"rights_revoked")
        self.assertEqual(self.recheck(result.job_id).reason,"rights_revoked")
        self.assertEqual(len(self.query("SELECT * FROM job")),1)

    def test_concurrent_revocation_serialized(self):
        self.grant()
        started, release, revoke_started=Event(),Event(),Event()
        def clock():
            started.set()
            if not release.wait(3):
                raise RuntimeError("test timeout")
            return 1500
        def revoke():
            revoke_started.set()
            self.revoke()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(self.admit,clock=clock)
            self.assertTrue(started.wait(2))
            second=pool.submit(revoke)
            self.assertTrue(revoke_started.wait(2))
            release.set()
            result=first.result(timeout=5)
            second.result(timeout=5)
        self.assertTrue(result.eligible)
        self.assertEqual(self.recheck(result.job_id).reason,"rights_revoked")
        self.assertIsNone(run_one(self.path))

    def test_storage_changed_and_missing_blocks(self):
        self.grant()
        result=self.admit()
        target=self.root/self.source.storage_ref
        target.write_bytes(b"x"*len(self.bytes))
        self.assertEqual(self.recheck(result.job_id).reason,"storage_invalid")
        self.assertEqual(self.admit().reason,"storage_invalid")
        target.unlink()
        self.assertEqual(self.recheck(result.job_id).reason,"storage_invalid")
        self.assertEqual(len(self.query("SELECT * FROM job")),1)

    def test_distinct_storage_root_is_denied(self):
        self.grant()
        alternate=Path(self.tmp.name)/"synthetic-other"
        initialize_fixture_root(alternate)
        stored=self.store(alternate)
        self.assertEqual(stored.sha256,self.source.sha256)
        result=admit_fixture(self.path,alternate,self.request,self.limits,clock=lambda:1500,evidence=self.evidence)
        self.assertEqual(result.reason,"store_mismatch")
        with self.assertRaisesRegex(AdmissionError,"store_mismatch"):
            register_fixture_recording(self.path,alternate,stored,self.limits,registration_key="synthetic:other",
                provenance_ref="prov",actor_ref="actor",correlation_id="corr")

    def test_registration_rollback_on_audit_failure(self):
        original=admission._event
        def fail(conn,operation,reason,**kwargs):
            if reason=="registered":
                raise sqlite3.IntegrityError("fixture error")
            return original(conn,operation,reason,**kwargs)
        with patch.object(admission,"_event",side_effect=fail):
            with self.assertRaises(AdmissionError):
                self.register(registration_key="synthetic:rec2")
        self.assertEqual(len(self.query("SELECT * FROM recording")),1)
        self.assertEqual(len(self.query("SELECT * FROM intake_event")),1)

    def test_admission_rollback_on_success_event_failure(self):
        self.grant()
        original=admission._event
        def fail(conn,operation,reason,**kwargs):
            if reason=="admitted":
                raise sqlite3.IntegrityError("fixture failure")
            return original(conn,operation,reason,**kwargs)
        with patch.object(admission,"_event",side_effect=fail):
            result=self.admit()
        self.assertEqual(result.reason,"persistence_failure")
        self.assertTrue(result.audit_persisted)
        for table in ("job","job_event","admission_binding","job_dependency"):
            self.assertEqual(self.query("SELECT * FROM "+table),[])
        self.assertTrue(self.admit().eligible)

    def test_audit_unavailable_does_not_claim_success(self):
        self.grant()
        with patch.object(admission,"_event",side_effect=sqlite3.OperationalError("private path")):
            result=self.admit()
        self.assertFalse(result.eligible)
        self.assertFalse(result.audit_persisted)
        self.assertFalse(self.query("SELECT * FROM job"))

    def test_dependencies_and_cancelled_jobs(self):
        self.grant()
        first=self.admit()
        second=self.admit(replace(self.request,requested_actions=RETAIN,depends_on=(first.job_id,)))
        self.assertTrue(second.eligible)
        self.assertEqual(dependencies(self.path,second.job_id),(first.job_id,))
        self.assertEqual(self.admit(replace(self.request,depends_on=(999,))).reason,"dependency_invalid")
        cancel(self.path,first.job_id)
        self.assertEqual(self.recheck(first.job_id).reason,"job_inactive")
        self.assertEqual(self.recheck(second.job_id).reason,"dependency_invalid")
        self.assertEqual(self.admit().reason,"job_inactive")

    def test_transitive_dependency_cancellation(self):
        self.grant()
        first=self.admit()
        second=self.admit(replace(self.request,requested_actions=RETAIN,depends_on=(first.job_id,)))
        third=self.admit(replace(self.request,requested_actions=RETAIN|TRANSCRIBE,depends_on=(second.job_id,)))
        self.assertTrue(third.eligible)
        cancel(self.path,first.job_id)
        self.assertEqual(self.recheck(third.job_id).reason,"dependency_invalid")
        self.assertEqual(self.admit(replace(self.request,requested_actions=RETAIN|TRANSCRIBE,
            depends_on=(second.job_id,))).reason,"dependency_invalid")

    def test_concurrent_identical_admission(self):
        self.grant()
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(lambda _:self.admit(),range(5)))
        self.assertEqual(sum(r.reason=="admitted" for r in results),1)
        self.assertEqual(sum(r.reason=="replayed" for r in results),4)
        self.assertEqual(len({r.job_id for r in results}),1)

    def test_stop_blocks_recording_admission_and_recheck(self):
        self.grant()
        result=self.admit()
        db.emergency_stop(self.path)
        self.assertEqual(self.admit().reason,"emergency_stop")
        self.assertEqual(self.recheck(result.job_id).reason,"emergency_stop")
        with self.assertRaisesRegex(AdmissionError,"emergency_stop"):
            self.register(registration_key="synthetic:new")

    def test_ordinary_db_and_schema_tamper_fail_closed(self):
        ordinary=Path(self.tmp.name)/"ordinary.sqlite"
        db.initialize(ordinary)
        result=admit_fixture(ordinary,self.root,self.request,self.limits,clock=lambda:1500,evidence={})
        self.assertFalse(result.eligible)
        self.assertFalse(result.audit_persisted)
        with self.conn() as conn:
            conn.execute("DROP TRIGGER admission_binding_no_update")
        result=self.admit()
        self.assertFalse(result.eligible)
        self.assertFalse(result.audit_persisted)

    def test_audit_and_binding_immutable(self):
        self.grant()
        self.admit()
        with self.conn() as conn:
            for table in ("admission_event","admission_binding","fixture_store"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("DELETE FROM "+table)
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("INSERT OR REPLACE INTO "+table+" SELECT * FROM "+table)

    def test_v7_migration_rollback_and_preserve(self):
        # Simulate v7 before any new admission; delete v8 tables using independent
        # pure schema fixture, not the current DB containing admission records.
        path=Path(self.tmp.name)/"legacy.sqlite"
        conn=sqlite3.connect(path)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        for migration in (db.MIGRATION_1,db.MIGRATION_2,db.MIGRATION_3,db.MIGRATION_4,
                          db.MIGRATION_5,db.MIGRATION_6,db.MIGRATION_7):
            for statement in migration:
                conn.execute(statement)
        conn.execute(f"PRAGMA application_id={db.APPLICATION_ID}")
        conn.execute("PRAGMA user_version=7")
        conn.execute("UPDATE runtime_state SET emergency_stop=1")
        conn.commit()
        with patch.object(db,"MIGRATION_8",MIGRATION_8+("INVALID SQL",)):
            with self.assertRaises(sqlite3.Error):
                db.initialize(path)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone(),(7,))
        self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='admission_event'").fetchone())
        self.assertTrue(db.initialize(path).emergency_stop)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone(),(10,))


if __name__=="__main__":
    unittest.main()
