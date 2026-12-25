"""Bounded fixture transcript registration; never authorizes execution."""
from dataclasses import dataclass, field, replace
import sqlite3

from .admission import _decision_savepoint, _recheck_binding_locked
from .clock_guard import clock_transaction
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


def _event(conn, reason, *, key=None, job_id=None, operation="register"):
    accepted = reason in ("registered", "replayed", "verified")
    conn.execute("""INSERT INTO fixture_transcript_event
        (request_key, admission_job_id, operation, outcome, reason_code)
        VALUES (?, ?, ?, ?, ?)""",
        (key, job_id, operation, "accepted" if accepted else "denied", reason))
    return RegistrationResult(accepted, reason, key, True)


def _denial(path, reason, *, operation="register"):
    try:
        with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
            return _event(conn, reason, operation=operation)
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
        with _locked(root) as dirs, _connection(path, mode="rw") as conn, clock_transaction(conn, transaction=_transaction):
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
                        if _verified_row(request, existing) is None:
                            return _event(conn, "corrupt")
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


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    accepted: bool
    reason: str
    transcript: bytes | None = field(default=None, repr=False)
    audit_persisted: bool = False
    execution_authorized: bool = field(default=False, init=False)


def _verified_row(request, row):
    """Verify stored identity against the caller's independently supplied request."""
    job_id, canonical_request, payload, digest, size, synthetic = row
    if (job_id != request.admission_job_id or canonical_request != request.canonical_bytes()
            or type(payload) is not bytes or type(size) is not int
            or size != len(payload) or synthetic != 1):
        return None
    try:
        validated = validate_fixture_transcript(request, payload)
    except TranscriptionContractError:
        return None
    if validated.canonical_payload != payload or validated.content_sha256 != digest:
        return None
    return validated


def read_fixture_transcript(path, root, request, limits, *, clock, evidence):
    """Return verified fixture bytes only after a committed read audit."""
    def deny(reason):
        result = _denial(path, reason, operation="read")
        return RetrievalResult(False, reason, audit_persisted=result.audit_persisted)

    if type(request) is not FixtureTranscriptionRequest or type(limits) is not Limits:
        return deny("invalid_request")
    try:
        request = replace(request)
    except (TypeError, ValueError):
        return deny("invalid_request")
    try:
        with _locked(root) as dirs, _connection(path, mode="rw") as conn, clock_transaction(conn, transaction=_transaction):
            reason, binding = _recheck_binding_locked(
                conn, dirs, request.admission_job_id, limits, clock, evidence)
            try:
                with _decision_savepoint(conn):
                    expected = (request.recording_id, request.source_sha256,
                                request.source_byte_count, request.rights_revision,
                                request.policy_revision, request.action_mask, None)
                    verified = None
                    if reason != "fixture_eligible":
                        reason = "admission_denied"
                    elif binding != expected:
                        reason = "binding_invalid"
                    else:
                        row = conn.execute("""SELECT admission_job_id, canonical_request,
                            canonical_payload, content_sha256, byte_count, synthetic
                            FROM fixture_transcript WHERE request_key=?""",
                            (request.request_key,)).fetchone()
                        if row is None:
                            reason = "missing"
                        else:
                            verified = _verified_row(request, row)
                            reason = "verified" if verified is not None else "corrupt"
                    if verified is not None:
                        _event(conn, reason, key=request.request_key,
                               job_id=request.admission_job_id, operation="read")
                        return RetrievalResult(True, reason, verified.canonical_payload, True)
                    _event(conn, reason, operation="read")
                    return RetrievalResult(False, reason, audit_persisted=True)
            except (DatabaseError, sqlite3.Error, OSError):
                try:
                    with _decision_savepoint(conn):
                        _event(conn, "persistence_failure", operation="read")
                    return RetrievalResult(False, "persistence_failure", audit_persisted=True)
                except (DatabaseError, sqlite3.Error, OSError):
                    return RetrievalResult(False, "persistence_failure")
    except IntakeError:
        return deny("admission_denied")
    except (DatabaseError, sqlite3.Error, OSError):
        return RetrievalResult(False, "persistence_failure")
