"""Fresh-snapshot acceptance: clock fault, actual process death and restore."""
from pathlib import Path
import hashlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager import admission, database as db
from youtube_manager.admission import AdmissionRequest, admit_fixture, register_fixture_recording, recheck_fixture_admission
from youtube_manager.intake import Completion, Limits, ingest_fixture, initialize_fixture_root
from youtube_manager.rights import FixtureClaim, append_fixture_revision, fixture_evidence
from youtube_manager.rights_schema import RETAIN
from youtube_manager.synthetic_worker import initialize_synthetic, run_one


class AdmissionAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"fixture.sqlite"
        self.root = Path(self.tmp.name)/"synthetic-fixture"
        initialize_synthetic(self.path)
        initialize_fixture_root(self.root)
        self.limits = Limits(10000,0)
        data = b"independent fixture bytes"
        name = "synthetic-acceptance.mp4"
        (self.root/"ready"/name).write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        stored = ingest_fixture(self.root,Completion(name,len(data),self.sha),self.limits)
        self.rec = register_fixture_recording(self.path,self.root,stored,self.limits,
            registration_key="synthetic:acceptance",provenance_ref="origin",
            actor_ref="actor",correlation_id="corr")
        self.claim = FixtureClaim(self.rec,1,1,"grant","ev","reviewer","actor","corr",1000,2000,RETAIN,None,1)
        self.evidence = {"ev":fixture_evidence(self.claim,source_sha256=self.sha)}
        append_fixture_revision(self.path,self.claim,expected_revision=0,evidence=self.evidence)
        self.request = AdmissionRequest(self.rec,RETAIN,1,1)

    def query(self,sql):
        conn=sqlite3.connect(self.path)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def admit(self,now=1500):
        return admit_fixture(self.path,self.root,self.request,self.limits,clock=lambda:now,evidence=self.evidence)

    def recheck(self,job,now=1500):
        return recheck_fixture_admission(self.path,self.root,job,self.limits,clock=lambda:now,evidence=self.evidence)

    def test_admission_expiry_audit_failure_cannot_reopen_clock(self):
        real=admission._event
        def fail(conn,operation,reason,**kwargs):
            if reason=="rights_expired":
                raise sqlite3.IntegrityError("injected event write failure")
            return real(conn,operation,reason,**kwargs)
        with patch.object(admission,"_event",side_effect=fail):
            self.assertFalse(self.admit(2100).eligible)
        self.assertEqual(self.admit(1500).reason,"clock_rollback")
        self.assertEqual(self.query("SELECT * FROM job"),[])

    def test_recheck_expiry_audit_failure_cannot_reopen_clock(self):
        result=self.admit()
        with patch.object(admission,"_event",side_effect=sqlite3.OperationalError("injected event failure")):
            denial=self.recheck(result.job_id,2100)
        self.assertFalse(denial.eligible)
        self.assertFalse(denial.audit_persisted)
        self.assertEqual(self.recheck(result.job_id,1500).reason,"clock_rollback")

    def test_process_death_before_and_after_admission_commit(self):
        script="""import os,sys
from pathlib import Path
from youtube_manager import admission
from youtube_manager.admission import AdmissionRequest,admit_fixture
from youtube_manager.intake import Limits
from youtube_manager.rights import FixtureClaim,fixture_evidence
from youtube_manager.rights_schema import RETAIN
path,root=map(Path,sys.argv[1:3])
rec=int(sys.argv[3])
claim=FixtureClaim(rec,1,1,'grant','ev','reviewer','actor','corr',1000,2000,RETAIN,None,1)
evidence={'ev':fixture_evidence(claim,source_sha256=sys.argv[4])}
if sys.argv[5]=='before':
    real=admission._event
    def die(conn,operation,reason,**kwargs):
        if reason=='admitted':
            os._exit(81)
        return real(conn,operation,reason,**kwargs)
    admission._event=die
result=admit_fixture(path,root,AdmissionRequest(rec,RETAIN,1,1),Limits(10000,0),clock=lambda:1500,evidence=evidence)
os._exit(82 if result.eligible else 83)
"""
        args=[sys.executable,"-c",script,str(self.path),str(self.root),str(self.rec),self.sha]
        after=subprocess.run(args+["after"],capture_output=True,timeout=10)
        self.assertEqual(after.returncode,82,after.stderr)
        result=self.admit()
        self.assertEqual(result.reason,"replayed")
        self.assertEqual(len(self.query("SELECT * FROM job")),1)
        self.assertEqual(len(self.query("SELECT * FROM admission_binding")),1)
        self.assertEqual(len(self.query("SELECT * FROM job_event")),1)
        # Use a separate fresh fixture for the pre-commit crash.
        other=AdmissionAcceptanceTests()
        other.setUp()
        self.addCleanup(other.doCleanups)
        args=[sys.executable,"-c",script,str(other.path),str(other.root),str(other.rec),other.sha]
        before=subprocess.run(args+["before"],capture_output=True,timeout=10)
        self.assertEqual(before.returncode,81,before.stderr)
        for table in ("job","job_event","admission_binding","job_dependency"):
            self.assertEqual(other.query("SELECT * FROM "+table),[])
        self.assertEqual(other.query("PRAGMA integrity_check"),[("ok",)])
        self.assertEqual(other.query("SELECT count(*) FROM clock_intent"),[(1,)])
        self.assertFalse(other.admit().eligible)
        self.assertIsNone(run_one(self.path))

    def test_restored_stopped_database_preserves_binding_and_denial(self):
        result=self.admit()
        db.emergency_stop(self.path)
        restored=Path(self.tmp.name)/"restored.sqlite"
        src=sqlite3.connect(self.path)
        dest=sqlite3.connect(restored)
        try:
            src.backup(dest)
        finally:
            dest.close()
            src.close()
        self.assertTrue(db.initialize(restored).emergency_stop)
        verdict=recheck_fixture_admission(restored,self.root,result.job_id,self.limits,
                                          clock=lambda:1500,evidence=self.evidence)
        self.assertEqual(verdict.reason,"emergency_stop")
        self.assertFalse(verdict.execution_authorized)
        self.assertIsNone(run_one(restored))


if __name__=="__main__":
    unittest.main()
