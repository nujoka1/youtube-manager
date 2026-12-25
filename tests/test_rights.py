"""Fixture-only rights lifecycle, fail-closed decisions and revision races."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_manager import database as db
from youtube_manager.rights import FixtureClaim, RightsError, append_fixture_revision, evaluate, fixture_evidence
from youtube_manager.rights_schema import RETAIN, TRANSCRIBE, DERIVE, PRIVATE_UPLOAD, MONETIZE, MIGRATION_7
from youtube_manager.synthetic_worker import initialize_synthetic

CHANNEL = "UC"+"x"*22
SOURCE = "a"*64


class RightsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"fixture.sqlite"
        initialize_synthetic(self.path)
        with self.conn() as conn:
            conn.execute("INSERT INTO source_blob(sha256,byte_count,storage_ref) VALUES(?,?,?)",
                         (SOURCE,10,"sha256/"+SOURCE))
            for recording_id,key in ((1,"synthetic:one"),(2,"synthetic:two"),(3,"not-synthetic")):
                conn.execute("""INSERT INTO recording(id,registration_key,source_sha256,language,
                    provenance_ref,origin_kind,actor_ref,correlation_id)
                    VALUES(?,?,?,'en','fixture','local_original','actor','corr')""",
                    (recording_id,key,SOURCE))
        self.claim = FixtureClaim(1,1,1,"grant","fixture:ev1","reviewer","actor","corr",
                                  1000,2000,RETAIN|TRANSCRIBE|PRIVATE_UPLOAD,CHANNEL,1)
        self.evidence = self.store(self.claim)

    def conn(self):
        conn=sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        return conn

    def store(self, claim):
        return {claim.evidence_ref:fixture_evidence(claim,source_sha256=SOURCE)}

    def append(self, claim=None, expected=0, evidence=None):
        claim = self.claim if claim is None else claim
        return append_fixture_revision(self.path,claim,expected_revision=expected,
                                       evidence=self.store(claim) if evidence is None else evidence)

    def check(self, **kwargs):
        args=dict(recording_id=1,requested_actions=TRANSCRIBE,expected_rights_revision=1,
                  expected_policy_revision=1,destination_channel_id=None,clock=lambda:1500,
                  evidence=self.evidence)
        args.update(kwargs)
        verdict=evaluate(self.path,**args)
        self.assertFalse(verdict.execution_authorized)
        return verdict

    def assertReason(self, reason, **kwargs):
        verdict=self.check(**kwargs)
        self.assertEqual(verdict.reason,reason)
        self.assertEqual(verdict.eligible,reason=="fixture_eligible")

    def test_missing_and_valid_fixture(self):
        self.assertReason("rights_missing")
        self.assertEqual(self.append(),1)
        self.assertReason("fixture_eligible")
        self.assertReason("rights_missing",recording_id=2)
        self.assertReason("unknown_fixture_recording",recording_id=3)
        self.assertFalse(db.read_state(self.path).status()["processing_enabled"])

    def test_validity_half_open(self):
        self.append()
        self.assertReason("rights_not_yet_valid",clock=lambda:999)
        self.assertReason("fixture_eligible",clock=lambda:1000)
        self.assertReason("fixture_eligible",clock=lambda:1999)
        self.assertReason("rights_expired",clock=lambda:2000)

    def test_clock_rollback_after_expiry_persists(self):
        self.append()
        self.assertReason("rights_expired",clock=lambda:2200)
        db.initialize(self.path)
        self.assertReason("clock_rollback",clock=lambda:1500)
        self.assertReason("rights_expired",clock=lambda:2201)
        with self.conn() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE rights_clock SET high_water_ms=0")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT OR REPLACE INTO rights_clock VALUES(1,0)")

    def test_invalid_clock(self):
        self.append()
        for value in (None,True,-1,1.5,253402300800000):
            with self.subTest(value=value):
                self.assertReason("clock_invalid",clock=lambda:value)
        def fail():
            raise RuntimeError("untrusted clock")
        self.assertReason("clock_invalid",clock=fail)

    def test_action_scope_and_channel(self):
        self.append()
        self.assertReason("fixture_eligible",requested_actions=RETAIN|TRANSCRIBE)
        self.assertReason("actions_not_granted",requested_actions=RETAIN|DERIVE)
        self.assertReason("fixture_eligible",requested_actions=PRIVATE_UPLOAD,destination_channel_id=CHANNEL)
        self.assertReason("channel_mismatch",requested_actions=PRIVATE_UPLOAD,destination_channel_id="UC"+"y"*22)
        self.assertReason("actions_not_granted",requested_actions=MONETIZE,destination_channel_id=CHANNEL)
        self.assertReason("invalid_request",requested_actions=PRIVATE_UPLOAD)
        self.assertReason("invalid_request",destination_channel_id=CHANNEL)

    def test_invalid_inputs(self):
        for value in (0,64,True,1.5,"1",None):
            self.assertReason("invalid_request",requested_actions=value)
        self.assertReason("invalid_request",recording_id=True)
        self.assertReason("invalid_request",expected_policy_revision=-1)
        self.assertReason("invalid_request",expected_rights_revision=0)

    def test_missing_mismatched_and_unavailable_evidence(self):
        with self.assertRaisesRegex(RightsError,"evidence_invalid"):
            self.append(evidence={})
        self.append()
        for store in ({},{self.claim.evidence_ref:b"unreviewed"},
                      {self.claim.evidence_ref:b"x"*65537},
                      {self.claim.evidence_ref:fixture_evidence(self.claim,source_sha256="b"*64)}):
            self.assertReason("evidence_invalid",evidence=store)
        class Broken(dict):
            def __getitem__(self,key):
                raise OSError("private path")
        self.assertReason("evidence_invalid",evidence=Broken())

    def test_revision_latest_only_no_fallback(self):
        self.append()
        nxt=replace(self.claim,revision=2,evidence_ref="fixture:ev2",allowed_actions=RETAIN,
                    destination_channel_id=None)
        self.append(nxt,1)
        self.assertReason("stale_revision")
        self.assertReason("actions_not_granted",expected_rights_revision=2,evidence=self.store(nxt))
        self.assertReason("fixture_eligible",expected_rights_revision=2,requested_actions=RETAIN,
                          evidence=self.store(nxt))

    def test_revoke_then_fresh_lineage(self):
        self.append()
        revoke=replace(self.claim,revision=2,disposition="revoke",evidence_ref="fixture:rev",
                       valid_from_ms=None,expires_at_ms=None,allowed_actions=0,destination_channel_id=None)
        self.append(revoke,1)
        self.assertReason("rights_revoked")
        bad=replace(self.claim,revision=3,evidence_ref="fixture:ev3")
        with self.assertRaisesRegex(RightsError,"invalid_lineage"):
            self.append(bad,2)
        fresh=replace(bad,lineage=2)
        self.append(fresh,2)
        self.assertReason("stale_revision")
        self.assertReason("fixture_eligible",expected_rights_revision=3,evidence=self.store(fresh))
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT event_type FROM rights_event ORDER BY id").fetchall(),
                             [("grant",),("revoke",),("grant",)])

    def test_stop_denies_grant_but_permits_revocation(self):
        self.append()
        db.emergency_stop(self.path)
        self.assertReason("emergency_stop")
        nxt=replace(self.claim,revision=2,evidence_ref="fixture:ev2")
        with self.assertRaisesRegex(RightsError,"emergency_stop"):
            self.append(nxt,1)
        revoke=replace(nxt,disposition="revoke",valid_from_ms=None,expires_at_ms=None,
                       allowed_actions=0,destination_channel_id=None)
        self.assertEqual(self.append(revoke,1),2)

    def test_policy_binding(self):
        self.append()
        self.assertReason("stale_policy",expected_policy_revision=2)
        with self.conn() as conn:
            conn.execute("""INSERT INTO policy_revision(revision,language,shorts_per_day,long_videos_per_week)
                VALUES(2,'en',5,2)""")
            conn.execute("UPDATE runtime_state SET policy_revision=2")
        self.assertReason("stale_policy",expected_policy_revision=2)
        with self.assertRaisesRegex(RightsError,"stale_policy"):
            self.append(replace(self.claim,revision=2,evidence_ref="fixture:ev2"),1)

    def test_evidence_reuse_and_cas_race(self):
        self.append()
        with self.assertRaisesRegex(RightsError,"evidence_reused"):
            self.append(replace(self.claim,revision=2),1)
        def write(i):
            try:
                return self.append(replace(self.claim,revision=2,evidence_ref=f"fixture:ev{i}"),1)
            except RightsError as exc:
                return str(exc)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(write,range(2,6)))
        self.assertEqual(results.count(2),1)
        self.assertEqual(results.count("stale_revision"),3)
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rights_event").fetchone(),(2,))

    def test_nonsynthetic_database_and_recording(self):
        other=Path(self.tmp.name)/"ordinary.sqlite"
        db.initialize(other)
        verdict=evaluate(other,recording_id=1,requested_actions=RETAIN,expected_rights_revision=1,
                         expected_policy_revision=1,destination_channel_id=None,clock=lambda:1500,evidence={})
        self.assertEqual(verdict.reason,"database_or_harness_invalid")
        with self.assertRaises(db.DatabaseError):
            append_fixture_revision(other,self.claim,expected_revision=0,evidence=self.evidence)
        with self.assertRaisesRegex(RightsError,"unknown_fixture_recording"):
            self.append(replace(self.claim,recording_id=3))
        self.assertReason("unknown_fixture_recording",recording_id=3)

    def test_schema_drift_and_database_missing(self):
        self.append()
        with self.conn() as conn:
            conn.execute("DROP TRIGGER rights_clock_monotonic")
        self.assertReason("database_or_harness_invalid")
        self.path.unlink()
        self.assertReason("database_or_harness_invalid")
        self.assertFalse(self.path.exists())

    def test_v6_to_v7_and_migration_rollback(self):
        with self.conn() as conn:
            conn.execute("DROP TABLE clock_intent")
            for table in ("fixture_transcript_event","fixture_transcript",
                          "admission_event","admission_binding","fixture_store"):
                conn.execute("DROP TABLE "+table)
            for name in ("rights_clock_monotonic","rights_clock_no_delete"):
                conn.execute("DROP TRIGGER "+name)
            conn.execute("DROP TABLE rights_clock")
            conn.execute("PRAGMA user_version=6")
        with patch.object(db,"MIGRATION_7",MIGRATION_7+("INVALID SQL",)):
            with self.assertRaises(sqlite3.Error):
                db.initialize(self.path)
        with self.conn() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(),(6,))
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='rights_clock'").fetchone())
        db.initialize(self.path)
        self.append()
        self.assertReason("fixture_eligible")


if __name__ == "__main__":
    unittest.main()

