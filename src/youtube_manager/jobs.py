"""Durable offline queue registration; no job handler or worker is enabled."""
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
import re
import sqlite3

from .database import DatabaseError, _connection, _load_state, _transaction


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


_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", re.ASCII)
_COLUMNS = ("id, kind, subject_id, idempotency_key, state, attempt, lease_until, "
            "fencing_token, next_run_at, created_at, updated_at, policy_revision")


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

    @classmethod
    def from_row(cls, row: tuple) -> "Job":
        values = list(row)
        try:
            values[4] = JobState(values[4])
        except ValueError as exc:
            raise QueueError("Unrecognized job state") from exc
        job = cls(*values)
        # The later worker states are reserved in the schema but unsupported now.
        if (job.state not in (JobState.QUEUED, JobState.CANCELLED)
                or job.attempt != 0 or job.lease_until is not None
                or job.fencing_token != 0):
            raise QueueError("Unsupported job execution state")
        return job


def _get(conn: sqlite3.Connection, job_id: int) -> Job:
    row = conn.execute(f"SELECT {_COLUMNS} FROM job WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise JobNotFound("Job not found")
    return Job.from_row(row)


def enqueue(path: Path, *, kind: str, subject_id: str, idempotency_key: str) -> Job:
    """Stage an inert intent, or return the existing job for an exact replay.

    The caller supplies the stable key; it identifies one kind/subject for the
    lifetime of this database. Reusing a key for another intent is an error.
    No media processing, execution, scheduling or external calls occur.
    """
    _token(kind, "kind", 64)
    _token(subject_id, "subject_id", 128)
    _token(idempotency_key, "idempotency_key", 128)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        state = _load_state(conn)
        row = conn.execute(f"SELECT {_COLUMNS} FROM job WHERE idempotency_key = ?",
                           (idempotency_key,)).fetchone()
        if row is not None:
            job = Job.from_row(row)
            if (job.kind, job.subject_id) != (kind, subject_id):
                raise IdempotencyConflict("Idempotency key already identifies a different intent")
            return job
        if state.emergency_stop:
            raise QueueError("Emergency stop blocks new job registration")
        cursor = conn.execute(
            "INSERT INTO job(kind, subject_id, idempotency_key, state, policy_revision) "
            "VALUES(?, ?, ?, 'queued', ?)",
            (kind, subject_id, idempotency_key, state.policy.revision),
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


def cancel(path: Path, job_id: int) -> Job:
    """Cancel queued work atomically; keep its key reserved permanently."""
    _integer(job_id, "job_id", 1, 2**63 - 1)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        _load_state(conn)
        job = _get(conn, job_id)
        if job.state is JobState.CANCELLED:
            return job
        if job.state is not JobState.QUEUED:
            raise InvalidTransition("Only queued jobs can be cancelled")
        conn.execute("UPDATE job SET state = 'cancelled', "
                     "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                     "WHERE id = ? AND state = 'queued'", (job_id,))
        return _get(conn, job_id)
