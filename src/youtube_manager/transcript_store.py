"""Bounded fixture transcript registration; never authorizes execution."""
from dataclasses import dataclass, field, replace
import sqlite3

from .admission import _decision_savepoint, _recheck_binding_locked
from .database import DatabaseError, _connection, _transaction
from .intake import IntakeError, Limits, _locked
from .transcription import (FixtureTranscriptionRequest, TranscriptionContractError,
                            validate_fixture_transcript)


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    accepted: bool
    reason: str
    request_key: str | None = None
    audit_persisted: bool = False
    execution_authorized: bool = field(default=False, init=False)


def _event(conn, reason, *, key=None, job_id=None):
    accepted = reason in ("registered", "replayed")
    conn.execute("""INSERT INTO fixture_transcript_event
        (request_key, admission_job_id, operation, outcome, reason_code)
        VALUES (?, ?, 'register', ?, ?)""",
        (key, job_id, "accepted" if accepted else "denied", reason))
    return RegistrationResult(accepted, reason, key, True)


def _denial(path, reason):
    try:
        with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
            return _event(conn, reason)
    except (DatabaseError, sqlite3.Error, OSError):
        return RegistrationResult(False, reason)


def register_fixture_transcript(path, root, request, payload, limits, *, clock, evidence):
    """Validate and persist a candidate, with authorization and audit in one transaction."""
    if type(request) is not FixtureTranscriptionRequest or type(limits) is not Limits:
        return _denial(path, "invalid_request")
    try:
        request = replace(request)
        validated = validate_fixture_transcript(request, payload)
        canonical_request = request.canonical_bytes()
    except (TranscriptionContractError, TypeError, ValueError):
        return _denial(path, "invalid_request")
    try:
        with _locked(root) as dirs, _connection(path, mode="rw") as conn, _transaction(conn, write=True):
            reason, binding = _recheck_binding_locked(
                conn, dirs, request.admission_job_id, limits, clock, evidence)
            try:
                with _decision_savepoint(conn):
                    if reason != "fixture_eligible":
                        return _event(conn, "admission_denied")
                    expected = (request.recording_id, request.source_sha256,
                                request.source_byte_count, request.rights_revision,
                                request.policy_revision, request.action_mask, None)
                    if binding != expected:
                        return _event(conn, "binding_invalid")
                    key = validated.request_key
                    job_id = request.admission_job_id
                    values = (job_id, canonical_request, validated.canonical_payload,
                              validated.content_sha256, len(validated.canonical_payload), 1)
                    existing = conn.execute("""SELECT admission_job_id, canonical_request,
                        canonical_payload, content_sha256, byte_count, synthetic
                        FROM fixture_transcript WHERE request_key=?""", (key,)).fetchone()
                    if existing is not None:
                        if existing != values:
                            return _event(conn, "conflict")
                        return _event(conn, "replayed", key=key, job_id=job_id)
                    conn.execute("""INSERT INTO fixture_transcript
                        (request_key, admission_job_id, canonical_request, canonical_payload,
                         content_sha256, byte_count, synthetic) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (key, *values))
                    return _event(conn, "registered", key=key, job_id=job_id)
            except (DatabaseError, sqlite3.Error, OSError):
                # Preserve the outer clock observation even when candidate writes fail.
                try:
                    with _decision_savepoint(conn):
                        return _event(conn, "persistence_failure")
                except (DatabaseError, sqlite3.Error, OSError):
                    return RegistrationResult(False, "persistence_failure")
    except IntakeError:
        return _denial(path, "admission_denied")
    except (DatabaseError, sqlite3.Error, OSError):
        return RegistrationResult(False, "persistence_failure")
