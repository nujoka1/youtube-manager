"""Fixture-only registration and atomic inert admission; never dispatch work."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .admission_schema import ADMISSION_KIND, KEY_PREFIX
from .clock_guard import clock_transaction
from .database import DatabaseError, _connection, _load_state, _transaction
from .intake import IntakeError, Limits, StoredObject, _existing, _locked
from .jobs import JobState, _get, _dependency_ids
from .rights import _digest, _integer, _token, MAX_ID, _valid_request, _evaluate_locked
from .synthetic_worker import _harness_id


class AdmissionError(DatabaseError):
    """Fixed-code fixture registration failure."""


@dataclass(frozen=True)
class AdmissionRequest:
    recording_id: int
    requested_actions: int
    expected_rights_revision: int
    expected_policy_revision: int
    destination_channel_id: str | None = None
    depends_on: tuple[int, ...] = ()

    def valid(self):
        return (_valid_request(self.recording_id, self.requested_actions,
                               self.expected_rights_revision, self.expected_policy_revision,
                               self.destination_channel_id)
                and type(self.depends_on) is tuple and len(self.depends_on) <= 64
                and all(_integer(i, 1, MAX_ID) for i in self.depends_on)
                and len(self.depends_on) == len(set(self.depends_on)))


@dataclass(frozen=True)
class AdmissionResult:
    eligible: bool
    reason: str
    job_id: int | None = None
    audit_persisted: bool = False
    execution_authorized: bool = field(default=False, init=False)


def _event(conn, operation, reason, *, eligible=False, recording_id=None, job_id=None):
    conn.execute("""INSERT INTO admission_event(operation,recording_id,job_id,outcome,reason_code)
                 VALUES(?,?,?,?,?)""", (operation, recording_id, job_id,
                                       "eligible" if eligible else "denied", reason))
    return AdmissionResult(eligible, reason, job_id, True)


@contextmanager
def _decision_savepoint(conn):
    """Isolate recoverable decision writes from the prior clock observation."""
    conn.execute("SAVEPOINT fixture_decision")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO fixture_decision")
        conn.execute("RELEASE fixture_decision")
        raise
    else:
        conn.execute("RELEASE fixture_decision")


def _persist_decision(conn, operation, recording_id, action):
    # Keep a successful high-water update in the outer transaction even if a
    # later recoverable job/binding/audit statement fails. A failed outer
    # commit still denies and cannot certify durability.
    try:
        with _decision_savepoint(conn):
            return action()
    except (DatabaseError, sqlite3.Error, OSError):
        try:
            with _decision_savepoint(conn):
                return _event(conn, operation, "persistence_failure", recording_id=recording_id)
        except (DatabaseError, sqlite3.Error, OSError):
            return AdmissionResult(False, "persistence_failure")


def _denial(path, operation, reason, recording_id=None):
    # Use a separate safe transaction after filesystem/transaction failure.
    # If the DB cannot be trusted/written, never claim audit persistence.
    try:
        with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
            _load_state(conn)
            _harness_id(conn)
            return _event(conn, operation, reason, recording_id=recording_id)
    except (DatabaseError, sqlite3.Error, OSError):
        return AdmissionResult(False, reason)


def _store_identity(dirs):
    info = os.fstat(dirs["sha256"])
    return info.st_dev, info.st_ino


def _store_matches(conn, dirs, *, bind=False):
    identity = _store_identity(dirs)
    row = conn.execute("SELECT device,inode FROM fixture_store WHERE id=1").fetchone()
    if row is None and bind:
        conn.execute("INSERT INTO fixture_store VALUES(1,?,?)", identity)
        return True
    return row == identity


def _storage_ok(dirs, sha, size, limits):
    if not _digest(sha) or not _integer(size, 1, limits.max_bytes):
        return False
    try:
        return _existing(dirs, size, sha, limits.scan_limit)
    except (IntakeError, OSError):
        return False


def register_fixture_recording(path: Path, root: Path, stored: StoredObject, limits: Limits,
                               *, registration_key: str, provenance_ref: str,
                               actor_ref: str, correlation_id: str) -> int:
    """Bind independently verified bytes to inert recording; no rights granted."""
    if (type(stored) is not StoredObject or type(limits) is not Limits
            or not all(_token(x) for x in (registration_key, provenance_ref, actor_ref, correlation_id))
            or not registration_key.startswith("synthetic:")
            or not _digest(stored.sha256) or stored.storage_ref != "sha256/"+stored.sha256
            or not _integer(stored.byte_count, 1, limits.max_bytes)):
        _denial(path, "register", "invalid_request")
        raise AdmissionError("invalid_request")
    try:
        with _locked(root) as dirs, _connection(path, mode="rw") as conn, _transaction(conn, write=True):
            state = _load_state(conn)
            _harness_id(conn)
            if state.emergency_stop:
                raise AdmissionError("emergency_stop")
            if not _storage_ok(dirs, stored.sha256, stored.byte_count, limits):
                raise AdmissionError("storage_invalid")
            if not _store_matches(conn, dirs, bind=True):
                raise AdmissionError("store_mismatch")
            row = conn.execute("SELECT byte_count,storage_ref FROM source_blob WHERE sha256=?",
                               (stored.sha256,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO source_blob(sha256,byte_count,storage_ref) VALUES(?,?,?)",
                             (stored.sha256, stored.byte_count, stored.storage_ref))
            elif row != (stored.byte_count, stored.storage_ref):
                raise AdmissionError("registration_conflict")
            row = conn.execute("""SELECT id,source_sha256,provenance_ref,actor_ref,correlation_id,
                                  language,origin_kind FROM recording WHERE registration_key=?""",
                               (registration_key,)).fetchone()
            if row is not None:
                if row[1:] != (stored.sha256, provenance_ref, actor_ref, correlation_id, "en", "local_original"):
                    raise AdmissionError("registration_conflict")
                _event(conn, "register", "registration_replayed", eligible=True, recording_id=row[0])
                return row[0]
            cursor = conn.execute("""INSERT INTO recording(registration_key,source_sha256,language,provenance_ref,
                 origin_kind,actor_ref,correlation_id) VALUES(?,?,'en',?,'local_original',?,?)""",
                 (registration_key, stored.sha256, provenance_ref, actor_ref, correlation_id))
            _event(conn, "register", "registered", eligible=True, recording_id=cursor.lastrowid)
            return cursor.lastrowid
    except AdmissionError as exc:
        reason = str(exc)
    except IntakeError:
        reason = "storage_invalid"
    except (DatabaseError, sqlite3.Error, OSError):
        reason = "database_or_harness_invalid"
    _denial(path, "register", reason)
    raise AdmissionError(reason)


def _key(request, sha, size):
    payload = [request.recording_id, sha, size, request.requested_actions,
               request.expected_rights_revision, request.expected_policy_revision,
               request.destination_channel_id, sorted(request.depends_on)]
    return KEY_PREFIX+hashlib.sha256(json.dumps(payload,separators=(",",":")).encode("ascii")).hexdigest()


_BIND_COLUMNS = ("recording_id,source_sha256,byte_count,rights_revision,policy_revision,"
                 "requested_actions,destination_channel_id")


def _bind_values(request, sha, size):
    return (request.recording_id, sha, size, request.expected_rights_revision,
            request.expected_policy_revision, request.requested_actions, request.destination_channel_id)


def _binding(conn, job_id):
    return conn.execute(f"SELECT {_BIND_COLUMNS} FROM admission_binding WHERE job_id=?",(job_id,)).fetchone()


def _dependencies_valid(conn, request, sha, size):
    # Check the entire reachable inert dependency graph, not just direct parents.
    # Cap both unique jobs and pending edges to bound the serialized transaction.
    pending = list(request.depends_on)
    seen = set()
    expected = _bind_values(request, sha, size)[:5]
    while pending:
        dep = pending.pop()
        if dep in seen:
            continue
        if len(seen) >= 256:
            return False
        seen.add(dep)
        row = _binding(conn, dep)
        if row is None or row[:5] != expected:
            return False
        job = _get(conn, dep)
        ancestors = _dependency_ids(conn, dep)
        rec, _, _, rev, policy, actions, channel = row
        prior = AdmissionRequest(rec, actions, rev, policy, channel, ancestors)
        if (not prior.valid() or job.kind != ADMISSION_KIND or job.state is not JobState.QUEUED
                or job.subject_id != f"synthetic:recording:{rec}" or job.policy_revision != policy
                or job.idempotency_key != _key(prior, sha, size)):
            return False
        pending.extend(i for i in ancestors if i not in seen)
        if len(pending) > 16384:
            return False
    return True


def _decide(conn, dirs, request, limits, clock, evidence):
    if not _store_matches(conn, dirs):
        return "store_mismatch", None, None
    verdict = _evaluate_locked(conn, recording_id=request.recording_id,
                requested_actions=request.requested_actions,
                expected_rights_revision=request.expected_rights_revision,
                expected_policy_revision=request.expected_policy_revision,
                destination_channel_id=request.destination_channel_id,clock=clock,evidence=evidence)
    if not verdict.eligible:
        return verdict.reason, None, None
    row = conn.execute("""SELECT b.sha256,b.byte_count,b.storage_ref FROM recording r
                          JOIN source_blob b ON b.sha256=r.source_sha256 WHERE r.id=?""",
                       (request.recording_id,)).fetchone()
    if row is None or not _digest(row[0]) or row[2] != "sha256/"+row[0] or not _storage_ok(dirs,row[0],row[1],limits):
        return "storage_invalid", None, None
    if not _dependencies_valid(conn,request,row[0],row[1]):
        return "dependency_invalid", None, None
    return "fixture_eligible", row[0], row[1]


def _admit_decided(conn, request, reason, sha, size):
    rec = request.recording_id
    if reason != "fixture_eligible":
        return _event(conn,"admit",reason,recording_id=rec)
    key = _key(request,sha,size)
    row = conn.execute("SELECT id FROM job WHERE idempotency_key=?",(key,)).fetchone()
    if row is not None:
        job = _get(conn,row[0])
        if (job.kind != ADMISSION_KIND or job.subject_id != f"synthetic:recording:{rec}"
                or job.policy_revision != request.expected_policy_revision
                or _binding(conn,job.id) != _bind_values(request,sha,size)
                or _dependency_ids(conn,job.id) != tuple(sorted(request.depends_on))):
            return _event(conn,"admit","binding_invalid",recording_id=rec,job_id=job.id)
        if job.state is not JobState.QUEUED:
            return _event(conn,"admit","job_inactive",recording_id=rec,job_id=job.id)
        return _event(conn,"admit","replayed",eligible=True,recording_id=rec,job_id=job.id)
    cursor = conn.execute("""INSERT INTO job(kind,subject_id,idempotency_key,state,policy_revision)
        VALUES(?,?,?,'queued',?)""",(ADMISSION_KIND,f"synthetic:recording:{rec}",key,
                                    request.expected_policy_revision))
    job_id = cursor.lastrowid
    conn.executemany("INSERT INTO job_dependency(job_id,prerequisite_id) VALUES(?,?)",
                     ((job_id,dep) for dep in sorted(request.depends_on)))
    conn.execute(f"INSERT INTO admission_binding(job_id,{_BIND_COLUMNS}) VALUES(?,?,?,?,?,?,?,?)",
                 (job_id,*_bind_values(request,sha,size)))
    return _event(conn,"admit","admitted",eligible=True,recording_id=rec,job_id=job_id)


def admit_fixture(path: Path, root: Path, request: AdmissionRequest, limits: Limits, *, clock, evidence):
    """Recheck current rights/bytes and atomically create inert job+binding+audit."""
    if type(request) is not AdmissionRequest or not request.valid() or type(limits) is not Limits:
        return _denial(path,"admit","invalid_request")
    rec = request.recording_id
    try:
        with _locked(root) as dirs, _connection(path,mode="rw") as conn, clock_transaction(conn, transaction=_transaction):
            _load_state(conn)
            _harness_id(conn)
            reason, sha, size = _decide(conn,dirs,request,limits,clock,evidence)
            return _persist_decision(conn,"admit",rec,
                                     lambda: _admit_decided(conn,request,reason,sha,size))
    except IntakeError:
        return _denial(path,"admit","storage_invalid",rec)
    except (DatabaseError,sqlite3.Error,OSError):
        return _denial(path,"admit","persistence_failure",rec)


def _recheck_binding_locked(conn, dirs, job_id, limits, clock, evidence):
    """Return reason and stored binding under the caller's lock and transaction."""
    _load_state(conn)
    _harness_id(conn)
    if conn.execute("SELECT 1 FROM job WHERE id=?", (job_id,)).fetchone() is None:
        return "job_missing", None
    job = _get(conn, job_id)
    row = _binding(conn, job_id)
    if row is None or job.kind != ADMISSION_KIND:
        return "binding_invalid", None
    rec, sha, size, rev, policy, actions, channel = row
    request = AdmissionRequest(rec, actions, rev, policy, channel, _dependency_ids(conn, job_id))
    if (not request.valid() or job.subject_id != f"synthetic:recording:{rec}"
            or job.policy_revision != policy or job.idempotency_key != _key(request, sha, size)):
        return "binding_invalid", row
    if job.state is not JobState.QUEUED:
        return "job_inactive", row
    reason, current_sha, current_size = _decide(conn, dirs, request, limits, clock, evidence)
    if reason == "fixture_eligible" and (sha, size) != (current_sha, current_size):
        reason = "binding_invalid"
    return reason, row


def recheck_fixture_admission(path: Path, root: Path, job_id: int, limits: Limits, *, clock, evidence):
    """Re-evaluate stored binding; never claim, execute, cancel or renew."""
    if not _integer(job_id,1,MAX_ID) or type(limits) is not Limits:
        return _denial(path,"recheck","invalid_request")
    try:
        with _locked(root) as dirs, _connection(path,mode="rw") as conn, clock_transaction(conn, transaction=_transaction):
            reason, row = _recheck_binding_locked(conn, dirs, job_id, limits, clock, evidence)
            if reason == "job_missing":
                return _event(conn,"recheck",reason)
            if row is None:
                return _event(conn,"recheck",reason,job_id=job_id)
            rec = row[0]
            return _persist_decision(conn,"recheck",rec,
                lambda: _event(conn,"recheck",reason,eligible=reason=="fixture_eligible",
                               recording_id=rec,job_id=job_id))
    except IntakeError:
        return _denial(path,"recheck","storage_invalid")
    except (DatabaseError,sqlite3.Error,OSError):
        return _denial(path,"recheck","persistence_failure")
