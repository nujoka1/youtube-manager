"""Development-only worker. No media, handler injection, subprocesses or network."""
import os
from pathlib import Path
import sqlite3

from .database import _connection, _load_state, _transaction, initialize
from .jobs import Job, JobState, QueueError, SYNTHETIC_KINDS, _get


def initialize_synthetic(path: Path) -> None:
    """Create a dedicated test DB, never convert an existing database."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    initialize(path)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        _load_state(conn)
        if conn.execute("SELECT 1 FROM job LIMIT 1").fetchone():
            raise QueueError("Synthetic database must start empty")
        conn.execute("INSERT INTO synthetic_harness VALUES(1)")


def _guard(conn: sqlite3.Connection) -> bool:
    state = _load_state(conn)
    if conn.execute("SELECT id FROM synthetic_harness").fetchall() != [(1,)]:
        raise QueueError("Synthetic worker requires a dedicated test database")
    return not state.emergency_stop


def _transition(conn: sqlite3.Connection, job_id: int, before: JobState,
                after: JobState) -> Job:
    updated = conn.execute(
        "UPDATE job SET state=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
        "WHERE id=? AND state=? AND attempt=1 AND fencing_token=1",
        (after.value, job_id, before.value),
    )
    if updated.rowcount != 1:
        raise QueueError("Unexpected job state transition")
    return _get(conn, job_id)


def _claim(path: Path) -> Job | None:
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        if not _guard(conn):
            return None
        row = conn.execute("""
            SELECT j.id FROM job j
            WHERE j.state='queued' AND j.kind IN ('synthetic.pass','synthetic.fail')
              AND substr(j.subject_id,1,10)='synthetic:'
              AND j.attempt=0 AND j.fencing_token=0 AND j.lease_until IS NULL
              AND j.next_run_at <= strftime('%Y-%m-%dT%H:%M:%fZ','now')
              AND NOT EXISTS (
                SELECT 1 FROM job_dependency d
                LEFT JOIN job p ON p.id=d.prerequisite_id
                WHERE d.job_id=j.id AND (
                    p.id IS NULL OR p.state!='succeeded' OR p.kind NOT IN ('synthetic.pass','synthetic.fail')
                    OR substr(p.subject_id,1,10)!='synthetic:'
                    OR p.attempt!=1 OR p.fencing_token!=1 OR p.lease_until IS NOT NULL
                )
              )
            ORDER BY j.next_run_at, j.id LIMIT 1
        """).fetchone()
        if row is None:
            return None
        job_id = row[0]
        conn.execute("""
            UPDATE job SET state='leased', attempt=1, fencing_token=1,
              updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND state='queued'
        """, (job_id,))
        return _transition(conn, job_id, JobState.LEASED, JobState.RUNNING)


def _execute(job: Job) -> JobState:
    # Deliberately fixed synthetic outcomes, not user-supplied callable code.
    if job.kind not in SYNTHETIC_KINDS or not job.subject_id.startswith("synthetic:"):
        raise QueueError("Unrecognized synthetic intent")
    return JobState.SUCCEEDED if job.kind == "synthetic.pass" else JobState.QUARANTINED


def run_one(path: Path) -> Job | None:
    """Claim at most one eligible synthetic job and persist its outcome.

    A crash after claim leaves RUNNING; no retry, lease recovery or operator
    requeue is supported yet. This intentionally cannot process real jobs.
    """
    job = _claim(path)
    if job is None:
        return None
    outcome = _execute(job)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        if not _guard(conn):
            outcome = JobState.QUARANTINED
        return _transition(conn, job.id, JobState.RUNNING, outcome)
