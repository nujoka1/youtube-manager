"""Integrated fixture transcript registration tests."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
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

    def read(self, request=None):
        result = store.read_fixture_transcript(self.path, self.root, request or self.request,
            self.limits, clock=lambda: 1500, evidence=self.evidence)
        self.assertFalse(result.execution_authorized)
        if not result.accepted:
            self.assertIsNone(result.transcript)
        return result

    def test_read_verified(self):
        self.assertTrue(self.register().accepted)
        result = self.read()
        self.assertTrue(result.accepted and result.audit_persisted)
        self.assertEqual(result.reason, "verified")
        self.assertEqual(result.transcript,
                         validate_fixture_transcript(self.request, self.payload()).canonical_payload)
        self.assertEqual(self.query("SELECT operation,reason_code FROM fixture_transcript_event ORDER BY id"),
                         [("register", "registered"), ("read", "verified")])

    def test_read_missing(self):
        result = self.read()
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "missing")
        self.assertTrue(result.audit_persisted)

    def test_read_stop(self):
        self.assertTrue(self.register().accepted)
        db.emergency_stop(self.path)
        self.assertEqual(self.read().reason, "admission_denied")

    def test_read_revocation(self):
        self.assertTrue(self.register().accepted)
        claim = replace(self.claim, revision=2, disposition="revoke", evidence_ref="fixture:revoke",
                        allowed_actions=0, valid_from_ms=None, expires_at_ms=None, destination_channel_id=None)
        append_fixture_revision(self.path, claim, expected_revision=1,
            evidence={claim.evidence_ref: fixture_evidence(claim, source_sha256=self.source.sha256)})
        self.assertEqual(self.read().reason, "admission_denied")

    def test_read_wrong_binding(self):
        self.assertTrue(self.register().accepted)
        self.assertEqual(self.read(replace(self.request, source_sha256="d"*64)).reason,
                         "binding_invalid")

    def test_read_audit_failure_withholds_bytes(self):
        self.assertTrue(self.register().accepted)
        original = store._event
        def fail(conn, reason, **kwargs):
            if reason == "verified":
                raise sqlite3.OperationalError("fixture failure")
            return original(conn, reason, **kwargs)
        with patch.object(store, "_event", side_effect=fail):
            result = self.read()
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertTrue(self.read().accepted)

    def test_corrupt_row_verifier(self):
        self.assertTrue(self.register().accepted)
        row = self.query("""SELECT admission_job_id, canonical_request, canonical_payload,
            content_sha256, byte_count, synthetic FROM fixture_transcript""")[0]
        self.assertIsNotNone(store._verified_row(self.request, row))
        for index, value in ((0, row[0]+1), (1, b"{}"), (2, b"{}"),
                             (3, "d"*64), (4, row[4]+1), (5, 0)):
            with self.subTest(index=index):
                altered = list(row)
                altered[index] = value
                self.assertIsNone(store._verified_row(self.request, tuple(altered)))

    def concurrent_register(self, payloads):
        barrier = Barrier(len(payloads), timeout=10)
        def submit(payload):
            barrier.wait()
            return self.register(payload=payload)
        with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
            futures = [pool.submit(submit, payload) for payload in payloads]
            return [future.result(timeout=30) for future in futures]

    def test_concurrent_identical_registration(self):
        results = self.concurrent_register([self.payload()] * 4)
        self.assertTrue(all(result.accepted and result.audit_persisted for result in results))
        self.assertCountEqual([result.reason for result in results],
                              ["registered", "replayed", "replayed", "replayed"])
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])
        self.assertCountEqual(self.query("SELECT reason_code FROM fixture_transcript_event"),
                              [("registered",), ("replayed",), ("replayed",), ("replayed",)])
        self.assertTrue(self.read().accepted)

    def test_concurrent_conflicting_registration(self):
        payloads = [self.payload(text="First"), self.payload(text="Second")]
        results = self.concurrent_register(payloads)
        self.assertCountEqual([result.reason for result in results], ["registered", "conflict"])
        self.assertTrue(all(result.audit_persisted for result in results))
        winner = next(i for i, result in enumerate(results) if result.accepted)
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])
        self.assertEqual(self.read().transcript,
                         validate_fixture_transcript(self.request, payloads[winner]).canonical_payload)
        self.assertCountEqual(self.query("SELECT reason_code FROM fixture_transcript_event WHERE operation='register'"),
                              [("registered",), ("conflict",)])

    def test_cross_process_registration_contention(self):
        import multiprocessing
        import sys
        ctx = multiprocessing.get_context("fork")
        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                request = replace(self.request, model_id=f"fixture-process-{conflict}")
                payloads = [self.payload(request, text="First"),
                            self.payload(request, text="Second" if conflict else "First")]
                last_event = self.query("SELECT coalesce(max(id),0) FROM fixture_transcript_event")[0][0]
                barrier = ctx.Barrier(2, timeout=10)
                results = ctx.Queue()

                def child(payload):
                    try:
                        barrier.wait()
                        result = store.register_fixture_transcript(
                            self.path, self.root, request, payload, self.limits,
                            clock=lambda: 1500, evidence=self.evidence)
                        results.put((result.accepted, result.reason, result.audit_persisted,
                                     result.execution_authorized))
                    except Exception as exc:
                        results.put((False, type(exc).__name__, False, False))

                processes = [ctx.Process(target=child, args=(payload,)) for payload in payloads]
                sys.stdout.flush()
                sys.stderr.flush()
                try:
                    for process in processes:
                        process.start()
                    outcomes = [results.get(timeout=20) for _ in processes]
                    for process in processes:
                        process.join(20)
                        self.assertEqual(process.exitcode, 0)
                finally:
                    for process in processes:
                        if process.is_alive():
                            process.terminate()
                            process.join(5)
                        process.close()
                    results.close()
                    results.join_thread()

                self.assertCountEqual([outcome[1] for outcome in outcomes],
                                      ["registered", "conflict" if conflict else "replayed"])
                self.assertTrue(all(outcome[2] and not outcome[3] for outcome in outcomes))
                self.assertEqual(sum(outcome[0] for outcome in outcomes), 1 if conflict else 2)
                with db._connection(self.path, mode="ro") as conn:
                    self.assertEqual(conn.execute(
                        "SELECT count(*) FROM fixture_transcript WHERE request_key=?",
                        (request.request_key,)).fetchone(), (1,))
                    self.assertCountEqual(conn.execute(
                        "SELECT reason_code FROM fixture_transcript_event WHERE id>? AND operation='register'",
                        (last_event,)).fetchall(),
                        [("registered",), ("conflict" if conflict else "replayed",)])
                    self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                    self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertIn(self.read(request).transcript,
                              [validate_fixture_transcript(request, payload).canonical_payload
                               for payload in payloads])

    def test_corrupt_storage_denies_read_and_replay(self):
        self.assertTrue(self.register().accepted)
        # Simulate privileged storage damage, restoring the exact schema before access.
        with db._connection(self.path, mode="rw") as conn, db._transaction(conn, write=True):
            trigger = conn.execute("SELECT sql FROM sqlite_schema WHERE name=?",
                                   ("fixture_transcript_no_update",)).fetchone()[0]
            conn.execute("DROP TRIGGER fixture_transcript_no_update")
            conn.execute("UPDATE fixture_transcript SET content_sha256=?", ("d"*64,))
            conn.execute(trigger)
        before = self.query("SELECT * FROM fixture_transcript")
        self.assertEqual(self.read().reason, "corrupt")
        result = self.register()
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "corrupt")
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), before)
        self.assertEqual(self.query("SELECT operation,reason_code FROM fixture_transcript_event ORDER BY id"),
                         [("register", "registered"), ("read", "corrupt"), ("register", "corrupt")])

    def test_read_commit_failure_withholds_bytes(self):
        from contextlib import contextmanager
        self.assertTrue(self.register().accepted)
        calls = 0
        @contextmanager
        def fail_commit(conn, *, write):
            nonlocal calls
            calls += 1
            with db._transaction(conn, write=write):
                yield
                if calls == 2:
                    raise sqlite3.OperationalError("injected pre-commit failure")
        with patch.object(store, "_transaction", fail_commit):
            result = self.read()
        self.assertFalse(result.accepted)
        self.assertFalse(result.audit_persisted)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertEqual(self.query("SELECT operation FROM fixture_transcript_event"), [("register",)])
        self.assertFalse(self.read().accepted)
        self.assertEqual(self.query("SELECT count(*) FROM clock_intent"), [(1,)])

    def test_process_termination_registration(self):
        import multiprocessing
        import os
        from contextlib import contextmanager
        ctx = multiprocessing.get_context("fork")
        for phase in ("after", "before"):
            with self.subTest(phase=phase):
                request = replace(self.request, model_id="fixture-model-" + phase)
                payload = self.payload(request)
                def child():
                    original = store._transaction
                    calls = 0
                    @contextmanager
                    def terminate(conn, *, write):
                        nonlocal calls
                        calls += 1
                        with original(conn, write=write):
                            yield
                            if calls == 2 and phase == "before":
                                os._exit(71)
                        if calls == 2:
                            os._exit(72)
                    with patch.object(store, "_transaction", terminate):
                        self.register(request, payload)
                    os._exit(73)
                process = ctx.Process(target=child)
                # Flush inherited unittest streams before fork to prevent duplicate
                # verbose test prefixes from child-process stream handling.
                import sys
                sys.stdout.flush()
                sys.stderr.flush()
                process.start()
                try:
                    process.join(15)
                    self.assertEqual(process.exitcode, 71 if phase == "before" else 72)
                finally:
                    if process.is_alive():
                        process.kill()
                        process.join(5)
                    process.close()
                if phase == "before":
                    self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])
                    self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript_event"), [(2,)])
                    self.assertEqual(self.query("SELECT count(*) FROM clock_intent"), [(1,)])
                    self.assertFalse(self.register(request, payload).accepted)
                else:
                    self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])
                    self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript_event"), [(1,)])
                    self.assertEqual(self.register(request, payload).reason, "replayed")
                self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])
                self.assertEqual(self.query("PRAGMA foreign_key_check"), [])

    def test_clock_high_water_survives_registration_audit_failure(self):
        original = store._event
        def fail(conn, reason, **kwargs):
            if reason == "registered":
                raise sqlite3.OperationalError("fixture audit failure")
            return original(conn, reason, **kwargs)
        with patch.object(store, "_event", side_effect=fail):
            result = store.register_fixture_transcript(self.path, self.root, self.request,
                self.payload(), self.limits, clock=lambda: 1900, evidence=self.evidence)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertTrue(result.audit_persisted)
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(0,)])
        self.assertEqual(self.register().reason, "admission_denied")

    def test_clock_high_water_survives_retrieval_audit_failure(self):
        self.assertTrue(self.register().accepted)
        original = store._event
        def fail(conn, reason, **kwargs):
            if reason == "verified":
                raise sqlite3.OperationalError("fixture audit failure")
            return original(conn, reason, **kwargs)
        with patch.object(store, "_event", side_effect=fail):
            result = store.read_fixture_transcript(self.path, self.root, self.request,
                self.limits, clock=lambda: 1900, evidence=self.evidence)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertIsNone(result.transcript)
        self.assertTrue(result.audit_persisted)
        self.assertEqual(self.read().reason, "admission_denied")
        self.assertEqual(self.register().reason, "admission_denied")
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(1,)])

    def test_full_transaction_failure_loses_clock_observation(self):
        # A failed decision leaves its separately committed intent pending.
        from contextlib import contextmanager
        before = self.query("SELECT high_water_ms FROM rights_clock WHERE id=1")
        calls = 0
        @contextmanager
        def fail_commit(conn, *, write):
            nonlocal calls
            calls += 1
            with db._transaction(conn, write=write):
                yield
                if calls == 2:
                    raise sqlite3.OperationalError("injected full transaction failure")
        with patch.object(store, "_transaction", fail_commit):
            result = store.register_fixture_transcript(self.path, self.root, self.request,
                self.payload(), self.limits, clock=lambda: 1900, evidence=self.evidence)
        self.assertFalse(result.accepted)
        self.assertFalse(result.audit_persisted)
        self.assertFalse(result.execution_authorized)
        self.assertEqual(result.reason, "persistence_failure")
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(0,)])
        self.assertEqual(self.query("SELECT high_water_ms FROM rights_clock WHERE id=1"), before)
        # Earlier clock observations must remain blocked after rollback.
        self.assertFalse(self.register().accepted)
        self.assertEqual(self.query("SELECT count(*) FROM clock_intent"), [(1,)])


    def test_pending_intent_blocks_all_decision_paths(self):
        from youtube_manager.rights import evaluate
        from youtube_manager.admission import recheck_fixture_admission
        self.assertTrue(self.register().accepted)
        before = self.query("SELECT * FROM fixture_transcript")
        with db._connection(self.path, mode="rw") as conn:
            conn.execute("INSERT INTO clock_intent(id,token) VALUES(1,?)", ("a"*32,))
        db.initialize(self.path)
        observations = []
        def clock():
            observations.append(1500)
            return 1500
        r = self.request
        rights = evaluate(self.path, recording_id=r.recording_id,
            requested_actions=TRANSCRIBE, expected_rights_revision=1,
            expected_policy_revision=1, destination_channel_id=None,
            clock=clock, evidence=self.evidence)
        admission = admit_fixture(self.path, self.root,
            AdmissionRequest(r.recording_id, TRANSCRIBE, 1, 1), self.limits,
            clock=clock, evidence=self.evidence)
        recheck = recheck_fixture_admission(self.path, self.root, r.admission_job_id,
            self.limits, clock=clock, evidence=self.evidence)
        registration = store.register_fixture_transcript(self.path, self.root, r,
            self.payload(), self.limits, clock=clock, evidence=self.evidence)
        retrieval = store.read_fixture_transcript(self.path, self.root, r,
            self.limits, clock=clock, evidence=self.evidence)
        for verdict in (rights, admission, recheck):
            self.assertFalse(verdict.eligible)
            self.assertFalse(verdict.execution_authorized)
        for verdict in (registration, retrieval):
            self.assertFalse(verdict.accepted)
            self.assertFalse(verdict.execution_authorized)
        self.assertIsNone(retrieval.transcript)
        self.assertEqual(observations, [])
        self.assertEqual(self.query("SELECT token FROM clock_intent"), [("a"*32,)])
        self.assertEqual(self.query("SELECT * FROM fixture_transcript"), before)

    def test_active_rights_intent_blocks_competing_transcript(self):
        from contextlib import contextmanager
        from youtube_manager import rights
        calls = 0
        observed = []
        @contextmanager
        def interleave(conn, *, write):
            nonlocal calls
            calls += 1
            with db._transaction(conn, write=write):
                yield
            if calls == 1:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    competing = pool.submit(self.register).result(timeout=10)
                observed.append(competing.accepted)
                self.assertEqual(self.query("SELECT count(*) FROM clock_intent"), [(1,)])
        with patch.object(rights, "_transaction", interleave):
            verdict = rights.evaluate(self.path, recording_id=self.request.recording_id,
                requested_actions=TRANSCRIBE, expected_rights_revision=1,
                expected_policy_revision=1, destination_channel_id=None,
                clock=lambda: 1500, evidence=self.evidence)
        self.assertTrue(verdict.eligible)
        self.assertFalse(verdict.execution_authorized)
        self.assertEqual(observed, [False])
        self.assertEqual(self.query("SELECT count(*) FROM clock_intent"), [(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM fixture_transcript"), [(0,)])
        self.assertTrue(self.register().accepted)
