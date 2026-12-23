"""Durable offline queue registration and dependency relationships."""
from dataclasses import dataclass
from enum import StrEnum
from datetime import datetime
from pathlib import Path
import re
import sqlite3

from .database import DatabaseError, _connection, _load_state, _transaction
from .diagnostics import trace_operation


class JobState(StrEnum):
    QUEUED = "queued"
    LEASED = "leased"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    RETRY_WAIT = "retry_wait"
    QUARANTINED = "quarantined"
    CANCELLED = "cancelled"


class QueueError(DatabaseError):
    """Queue operation denied."""


class IdempotencyConflict(QueueError):
    """A previously registered key identifies a different intent."""


class JobNotFound(QueueError):
    """No job with the requested ID."""


class InvalidTransition(QueueError):
    """Transition is not supported at this stage."""


SYNTHETIC_KINDS = frozenset({"synthetic.pass", "synthetic.fail", "synthetic.flaky", "synthetic.retry"})
MAX_ATTEMPTS = 3
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", re.ASCII)
_COLUMNS = ("id, kind, subject_id, idempotency_key, state, attempt, lease_until, "
            "fencing_token, next_run_at, created_at, updated_at, policy_revision, failure_reason")


def _token(value: str, field: str, maximum: int) -> None:
    if not isinstance(value, str) or len(value) > maximum or not _TOKEN.fullmatch(value):
        raise ValueError(f"Invalid {field}")


def _integer(value: int, field: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Invalid {field}")


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    subject_id: str
    idempotency_key: str
    state: JobState
    attempt: int
    lease_until: str | None
    fencing_token: int
    next_run_at: str
    created_at: str
    updated_at: str
    policy_revision: int
    failure_reason: str | None

    @classmethod
    def from_row(cls, row: tuple) -> "Job":
        values = list(row)
        try:
            values[4] = JobState(values[4])
        except ValueError as exc:
            raise QueueError("Unrecognized job state") from exc
        job = cls(*values)
        inert = (job.state in (JobState.QUEUED, JobState.CANCELLED)
                 and job.attempt == 0 and job.fencing_token == 0
                 and job.lease_until is None and job.failure_reason is None)
        synthetic = (job.kind in SYNTHETIC_KINDS
                     and job.subject_id.startswith("synthetic:")
                     and type(job.attempt) is int and 0 <= job.attempt <= MAX_ATTEMPTS
                     and job.fencing_token == job.attempt)
        valid = inert
        if synthetic:
            if job.state in (JobState.LEASED, JobState.RUNNING):
                try:
                    deadline = datetime.strptime(job.lease_until, "%Y-%m-%dT%H:%M:%S.%fZ")
                    valid = (job.attempt >= 1 and job.failure_reason is None
                             and deadline.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" == job.lease_until)
                except (ValueError, TypeError):
                    valid = False
            elif job.state is JobState.RETRY_WAIT:
                valid = (0 < job.attempt < MAX_ATTEMPTS and job.lease_until is None
                         and bool(job.failure_reason))
            elif job.state is JobState.SUCCEEDED:
                valid = job.attempt >= 1 and job.lease_until is None and job.failure_reason is None
            elif job.state is JobState.QUARANTINED:
                valid = job.lease_until is None and bool(job.failure_reason)
            elif job.state is JobState.CANCELLED and job.attempt > 0:
                valid = job.lease_until is None and bool(job.failure_reason)
        if not valid:
            raise QueueError("Unsupported job execution state")
        return job


def _get(conn: sqlite3.Connection, job_id: int) -> Job:
    row = conn.execute(f"SELECT {_COLUMNS} FROM job WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise JobNotFound("Job not found")
    return Job.from_row(row)


def _dependency_ids(conn: sqlite3.Connection, job_id: int) -> tuple[int, ...]:
    return tuple(row[0] for row in conn.execute(
        "SELECT prerequisite_id FROM job_dependency WHERE job_id=? ORDER BY prerequisite_id",
        (job_id,),
    ))


def dependencies(path: Path, job_id: int) -> tuple[int, ...]:
    _integer(job_id, "job_id", 1, 2**63 - 1)
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        _load_state(conn)
        _get(conn, job_id)
        return _dependency_ids(conn, job_id)


@trace_operation("enqueue")
def enqueue(path: Path, *, kind: str, subject_id: str, idempotency_key: str,
            depends_on: tuple[int, ...] = ()) -> Job:
    """Stage an inert intent, or return the existing job for an exact replay.

    The caller supplies the stable key; it identifies one kind/subject for the
    lifetime of this database. Dependencies are part of the immutable intent.
    Reusing a key for another intent is an error.
    No media processing, execution, scheduling or external calls occur.
    """
    _token(kind, "kind", 64)
    _token(subject_id, "subject_id", 128)
    _token(idempotency_key, "idempotency_key", 128)
    if kind == "fixture.admission" or idempotency_key.startswith("fixture.admission:"):
        raise QueueError("Reserved fixture admission namespace")
    if not isinstance(depends_on, tuple) or len(depends_on) > 64:
        raise ValueError("Invalid dependency list")
    for prerequisite_id in depends_on:
        _integer(prerequisite_id, "prerequisite_id", 1, 2**63 - 1)
    if len(set(depends_on)) != len(depends_on):
        raise ValueError("Duplicate dependency")
    dependency_ids = tuple(sorted(depends_on))
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        state = _load_state(conn)
        row = conn.execute(f"SELECT {_COLUMNS} FROM job WHERE idempotency_key = ?",
                           (idempotency_key,)).fetchone()
        if row is not None:
            job = Job.from_row(row)
            if ((job.kind, job.subject_id) != (kind, subject_id)
                    or _dependency_ids(conn, job.id) != dependency_ids):
                raise IdempotencyConflict("Idempotency key already identifies a different intent")
            return job
        if state.emergency_stop:
            raise QueueError("Emergency stop blocks new job registration")
        for prerequisite_id in dependency_ids:
            _get(conn, prerequisite_id)
        cursor = conn.execute(
            "INSERT INTO job(kind, subject_id, idempotency_key, state, policy_revision) "
            "VALUES(?, ?, ?, 'queued', ?)",
            (kind, subject_id, idempotency_key, state.policy.revision),
        )
        conn.executemany(
            "INSERT INTO job_dependency(job_id, prerequisite_id) VALUES(?,?)",
            ((cursor.lastrowid, prerequisite_id) for prerequisite_id in dependency_ids),
        )
        return _get(conn, cursor.lastrowid)


def get_job(path: Path, job_id: int) -> Job:
    _integer(job_id, "job_id", 1, 2**63 - 1)
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        _load_state(conn)
        return _get(conn, job_id)


def list_jobs(path: Path, *, after_id: int = 0, limit: int = 100) -> tuple[Job, ...]:
    """Bounded ID-ordered pagination; each call is a separate snapshot."""
    _integer(after_id, "after_id", 0, 2**63 - 1)
    _integer(limit, "limit", 1, 1000)
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        _load_state(conn)
        rows = conn.execute(f"SELECT {_COLUMNS} FROM job WHERE id > ? ORDER BY id LIMIT ?",
                            (after_id, limit))
        return tuple(Job.from_row(row) for row in rows)


@trace_operation("cancel")
def cancel(path: Path, job_id: int) -> Job:
    """Cancel queued work atomically; keep its key reserved permanently."""
    _integer(job_id, "job_id", 1, 2**63 - 1)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        _load_state(conn)
        job = _get(conn, job_id)
        if job.state is JobState.CANCELLED:
            return job
        if job.state not in (JobState.QUEUED, JobState.RETRY_WAIT):
            raise InvalidTransition("Only queued or retry-wait jobs can be cancelled")
        conn.execute("UPDATE job SET state = 'cancelled', "
                     "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                     "WHERE id = ? AND state IN ('queued','retry_wait')", (job_id,))
        return _get(conn, job_id)
