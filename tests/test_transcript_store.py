"""Integrated fixture transcript registration tests."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from youtube_manager import database as db, transcript_store as store
from youtube_manager.admission import AdmissionRequest, admit_fixture, register_fixture_recording
from youtube_manager.intake import Completion, Limits, ingest_fixture, initialize_fixture_root
from youtube_manager.rights import FixtureClaim, append_fixture_revision, fixture_evidence
from youtube_manager.rights_schema import TRANSCRIBE
from youtube_manager.synthetic_worker import initialize_synthetic
from youtube_manager.transcription import FixtureTranscriptionRequest, validate_fixture_transcript


class TranscriptStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic.sqlite"
        self.root = Path(tmp.name) / "synthetic-root"
        initialize_synthetic(self.path)
        initialize_fixture_root(self.root)
        data = b"synthetic source"
        name = "synthetic-test.mp4"
        (self.root / "ready" / name).write_bytes(data)
        self.limits = Limits(100000, 0)
        source = ingest_fixture(self.root, Completion(name, len(data), hashlib.sha256(data).hexdigest()),
                                self.limits)
        self.source = source
        rec = register_fixture_recording(self.path, self.root, source, self.limits,
            registration_key="synthetic:rec", provenance_ref="fixture:prov",
            actor_ref="actor", correlation_id="corr")
        self.claim = FixtureClaim(rec, 1, 1, "grant", "fixture:evidence", "reviewer",
                                  "actor", "corr", 1000, 2000, TRANSCRIBE, None, 1)
        self.evidence = {self.claim.evidence_ref: fixture_evidence(self.claim, source_sha256=source.sha256)}
        append_fixture_revision(self.path, self.claim, expected_revision=0, evidence=self.evidence)
        admission = admit_fixture(self.path, self.root, AdmissionRequest(rec, TRANSCRIBE, 1, 1),
                                  self.limits, clock=lambda: 1500, evidence=self.evidence)
        self.assertTrue(admission.eligible)
        self.request = FixtureTranscriptionRequest(
            admission.job_id, rec, source.sha256, source.byte_count, 1, 1, 1000,
            "fixture-adapter", "fixture-engine", "fixture-model", "b"*64, "c"*64, "v1", "segment")

    def payload(self, request=None, text="Hello"):
        request = request or self.request
        return json.dumps({"request_key": request.request_key, "schema_version": 1,
            "synthetic": True, "outcome": "transcript_candidate",
            "coverage": [{"start_ms": 0, "end_ms": 1000, "kind": "speech"}],
            "segments": [{"index": 0, "start_ms": 0, "end_ms": 1000,
                          "language": "en", "text": text, "status": "clear", "words": None}]}).encode()

    def register(self, request=None, payload=None):
        request = request or self.request
        result = store.register_fixture_transcript(self.path, self.root, request,
            self.payload(request) if payload is None else payload, self.limits,
            clock=lambda: 1500, evidence=self.evidence)
        self.assertFalse(result.execution_authorized)
        return result

    def query(self, sql):
        with db._connection(self.path, mode="ro") as conn:
            return conn.execute(sql).fetchall()

    def test_register_and_replay(self):
        first = self.register()
        second = self.register()
        self.assertTrue(first.accepted and second.accepted)
        self.assertTrue(first.audit_persisted and second.audit_persisted)
        self.assertEqual((first.reason, second.reason), ("registered", "replayed"))
        validated = validate_fixture_transcript(self.request, self.payload())
        self.assertEqual(self.query("SELECT canonical_payload,content_sha256 FROM fixture_transcript"),
                         [(validated.canonical_payload, validated.content_sha256)])
        self.assertEqual(self.query("SELECT reason_code FROM fixture_transcript_event ORDER BY id"),
                         [("registered",), ("replayed",)])

    def test_conflict_preserves_original(self):
        self.assertTrue(self.register().accepted)
        before = self.query("SELECT * FROM fixture_transcript")
        result = self.register(payload=self.payload(text="Different"))
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "conflict")
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), before)

    def test_wrong_source_denied(self):
        result = self.register(replace(self.request, source_sha256="d"*64))
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "binding_invalid")
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), [])

    def test_invalid_payload_denied(self):
        result = self.register(payload=b"{}")
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "invalid_request")
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), [])

    def test_stop_denies_replay(self):
        self.assertTrue(self.register().accepted)
        db.emergency_stop(self.path)
        self.assertFalse(self.register().accepted)
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])

    def test_revocation_denies_registration(self):
        claim = replace(self.claim, revision=2, disposition="revoke", evidence_ref="fixture:revoke",
                        allowed_actions=0, valid_from_ms=None, expires_at_ms=None, destination_channel_id=None)
        append_fixture_revision(self.path, claim, expected_revision=1,
            evidence={claim.evidence_ref: fixture_evidence(claim, source_sha256=self.source.sha256)})
        self.assertFalse(self.register().accepted)
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), [])

    def test_audit_failure_rolls_back_candidate(self):
        original = store._event
        def fail(conn, reason, **kwargs):
            if reason == "registered":
                raise sqlite3.OperationalError("fixture failure")
            return original(conn, reason, **kwargs)
        with patch.object(store, "_event", side_effect=fail):
            result = self.register()
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), [])
        self.assertTrue(self.register().accepted)
