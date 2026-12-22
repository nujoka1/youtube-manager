"""Isolated synthetic worker with bounded lease recovery; no external effects."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
import re

from .database import _connection, _load_state, _transaction, initialize
from .diagnostics import trace_operation
from .jobs import Job, JobState, QueueError, SYNTHETIC_KINDS, MAX_ATTEMPTS, _get, _integer

DEFAULT_LEASE_SECONDS = 30
RECOVERY_LIMIT = 100
_KIND_SQL = "('synthetic.pass','synthetic.fail','synthetic.flaky','synthetic.retry')"
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


class StaleLease(QueueError):
    """Lease expired or no longer belongs to this claim."""


@dataclass(frozen=True)
class Claim:
    job: Job
    harness_id: str


@dataclass(frozen=True)
class RecoveryReport:
    expired_claims: int
    blocked_dependencies: int


@trace_operation("synthetic_initialize")
def initialize_synthetic(path: Path) -> None:
    """Create a dedicated test DB, never convert an existing database."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    initialize(path)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        _load_state(conn)
        if conn.execute("SELECT 1 FROM job LIMIT 1").fetchone():
            raise QueueError("Synthetic database must start empty")
        conn.execute("INSERT INTO synthetic_harness(id,instance_id) VALUES(1,lower(hex(randomblob(16))))")


def _harness_id(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT instance_id FROM synthetic_harness WHERE id=1").fetchone()
    if row is None or not isinstance(row[0], str) or not re.fullmatch(r"[0-9a-f]{32}", row[0]):
        raise QueueError("Synthetic worker requires a dedicated test database")
    return row[0]


def _guard(conn: sqlite3.Connection) -> bool:
    state = _load_state(conn)
    _harness_id(conn)
    return not state.emergency_stop


def _now(conn: sqlite3.Connection) -> str:
    return conn.execute(f"SELECT {_NOW}").fetchone()[0]


def _later(now: str, seconds: int) -> str:
    value = datetime.strptime(now, "%Y-%m-%dT%H:%M:%S.%fZ") + timedelta(seconds=seconds)
    return value.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _retry_target(job: Job, now: str, allowed: bool, reason: str) -> tuple[JobState, str, str]:
    if not allowed:
        return JobState.QUARANTINED, now, "emergency_stop"
    if job.attempt >= MAX_ATTEMPTS:
        return JobState.QUARANTINED, now, "retry_exhausted:" + reason
    return JobState.RETRY_WAIT, _later(now, 2 ** (job.attempt - 1)), reason


def _recover(conn: sqlite3.Connection, now: str, allowed: bool) -> RecoveryReport:
    expired = conn.execute(f"""
        SELECT id FROM job WHERE state IN ('leased','running')
          AND kind IN {_KIND_SQL} AND substr(subject_id,1,10)='synthetic:'
          AND lease_until <= ? ORDER BY lease_until,id LIMIT ?
    """, (now, RECOVERY_LIMIT)).fetchall()
    for (job_id,) in expired:
        job = _get(conn, job_id)
        target, due, reason = _retry_target(job, now, allowed, "lease_expired")
        conn.execute("""UPDATE job SET state=?, next_run_at=?, lease_until=NULL,
                     failure_reason=?, updated_at=? WHERE id=?""",
                     (target.value, due, reason, now, job_id))

    # Bounded propagation. Repeated maintenance calls handle larger graphs.
    blocked = 0
    while blocked < RECOVERY_LIMIT:
        rows = conn.execute(f"""
            SELECT j.id FROM job j WHERE j.state IN ('queued','retry_wait')
              AND j.kind IN {_KIND_SQL} AND substr(j.subject_id,1,10)='synthetic:'
              AND EXISTS (
                SELECT 1 FROM job_dependency d LEFT JOIN job p ON p.id=d.prerequisite_id
                WHERE d.job_id=j.id AND (
                    p.id IS NULL OR p.state IN ('quarantined','cancelled')
                    OR p.kind NOT IN {_KIND_SQL} OR substr(p.subject_id,1,10)!='synthetic:'
                )
              ) ORDER BY j.id LIMIT ?
        """, (RECOVERY_LIMIT - blocked,)).fetchall()
        if not rows:
            break
        for (job_id,) in rows:
            _get(conn, job_id)
            conn.execute("""UPDATE job SET state='quarantined', failure_reason='dependency_failed',
                          lease_until=NULL, updated_at=? WHERE id=?""", (now, job_id))
        blocked += len(rows)
    return RecoveryReport(len(expired), blocked)


@trace_operation("synthetic_recover")
def recover(path: Path) -> RecoveryReport:
    """Run bounded maintenance; no claims or side effects outside SQLite."""
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        allowed = _guard(conn)
        return _recover(conn, _now(conn), allowed)


def _claim(path: Path, *, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> Claim | None:
    _integer(lease_seconds, "lease_seconds", 1, 300)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        allowed = _guard(conn)
        now = _now(conn)
        _recover(conn, now, allowed)
        if not allowed:
            return None
        row = conn.execute(f"""
            SELECT j.id FROM job j
            WHERE j.state IN ('queued','retry_wait') AND j.kind IN {_KIND_SQL}
              AND substr(j.subject_id,1,10)='synthetic:'
              AND j.attempt < ? AND j.attempt=j.fencing_token AND j.lease_until IS NULL
              AND j.next_run_at <= ?
              AND NOT EXISTS (
                SELECT 1 FROM job_dependency d LEFT JOIN job p ON p.id=d.prerequisite_id
                WHERE d.job_id=j.id AND (
                    p.id IS NULL OR p.state!='succeeded' OR p.kind NOT IN {_KIND_SQL}
                    OR substr(p.subject_id,1,10)!='synthetic:'
                    OR p.attempt NOT BETWEEN 1 AND ? OR p.attempt!=p.fencing_token
                    OR p.lease_until IS NOT NULL OR p.failure_reason IS NOT NULL
                )
              )
            ORDER BY j.next_run_at,j.id LIMIT 1
        """, (MAX_ATTEMPTS, now, MAX_ATTEMPTS)).fetchone()
        if row is None:
            return None
        job = _get(conn, row[0])
        result = conn.execute("""
            UPDATE job SET state='running', attempt=attempt+1, fencing_token=fencing_token+1,
              lease_until=?, failure_reason=NULL, updated_at=?
            WHERE id=? AND state=? AND attempt=? AND fencing_token=?
        """, (_later(now, lease_seconds), now, job.id, job.state.value, job.attempt, job.fencing_token))
        if result.rowcount != 1:
            raise StaleLease("Claim state changed")
        return Claim(_get(conn, job.id), _harness_id(conn))


def _lease(conn: sqlite3.Connection, claim: Claim, now: str) -> Job:
    if claim.harness_id != _harness_id(conn):
        raise StaleLease("Claim belongs to a different synthetic database")
    current = _get(conn, claim.job.id)
    if (current.state is not JobState.RUNNING or current.attempt != claim.job.attempt
            or current.fencing_token != claim.job.fencing_token
            or current.idempotency_key != claim.job.idempotency_key
            or current.kind not in SYNTHETIC_KINDS or current.lease_until is None
            or current.lease_until <= now):
        raise StaleLease("Claim is stale or expired")
    return current


@trace_operation("synthetic_heartbeat")
def heartbeat(path: Path, claim: Claim, *, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> Claim:
    _integer(lease_seconds, "lease_seconds", 1, 300)
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        if not _guard(conn):
            raise QueueError("Emergency stop blocks lease renewal")
        now = _now(conn)
        current = _lease(conn, claim, now)
        deadline = max(current.lease_until, _later(now, lease_seconds))
        result = conn.execute("""UPDATE job SET lease_until=?, updated_at=?
                              WHERE id=? AND state='running' AND fencing_token=?""",
                              (deadline, now, current.id, current.fencing_token))
        if result.rowcount != 1:
            raise StaleLease("Claim changed")
        return Claim(_get(conn, current.id), claim.harness_id)


def _execute(job: Job) -> JobState:
    # Fixed synthetic outcomes only. No dynamic callable or external effects.
    if job.kind not in SYNTHETIC_KINDS or not job.subject_id.startswith("synthetic:"):
        raise QueueError("Unrecognized synthetic intent")
    if job.kind == "synthetic.fail":
        return JobState.QUARANTINED
    if job.kind == "synthetic.retry" or (job.kind == "synthetic.flaky" and job.attempt == 1):
        return JobState.RETRY_WAIT
    return JobState.SUCCEEDED


def _complete(path: Path, claim: Claim, outcome: JobState) -> Job:
    if outcome not in (JobState.SUCCEEDED, JobState.QUARANTINED, JobState.RETRY_WAIT):
        raise QueueError("Invalid synthetic outcome")
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        allowed = _guard(conn)
        now = _now(conn)
        job = _lease(conn, claim, now)
        if not allowed:
            target, due, reason = JobState.QUARANTINED, now, "emergency_stop"
        elif outcome is JobState.RETRY_WAIT:
            target, due, reason = _retry_target(job, now, True, "synthetic_transient")
        elif outcome is JobState.QUARANTINED:
            target, due, reason = outcome, now, "synthetic_permanent"
        else:
            target, due, reason = outcome, now, None
        result = conn.execute("""UPDATE job SET state=?, lease_until=NULL, next_run_at=?,
                             failure_reason=?, updated_at=?
                             WHERE id=? AND state='running' AND attempt=? AND fencing_token=?""",
                             (target.value, due, reason, now, job.id, job.attempt, job.fencing_token))
        if result.rowcount != 1:
            raise StaleLease("Claim changed")
        return _get(conn, job.id)


@trace_operation("synthetic_run_one")
def run_one(path: Path, *, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> Job | None:
    """Run at most one fixed synthetic intent. A killed worker expires safely."""
    claim = _claim(path, lease_seconds=lease_seconds)
    if claim is None:
        return None
    return _complete(path, claim, _execute(claim.job))
