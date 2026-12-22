"""Read-only, bounded access to durable audit records and operational counters."""
from dataclasses import asdict, dataclass
from pathlib import Path

from .database import AUDIT_REASON_CODES, SCHEMA_VERSION, _connection, _load_state, _transaction
from .jobs import JobState, _integer


@dataclass(frozen=True)
class JobEvent:
    id: int
    timestamp_utc: str
    job_id: int
    event_type: str
    from_state: str | None
    to_state: str
    attempt: int
    fencing_token: int
    policy_revision: int
    reason_code: str | None

    def public(self) -> dict:
        data = asdict(self)
        data["job_correlation_id"] = f"job:{self.job_id}"
        data["attempt_correlation_id"] = f"job:{self.job_id}:attempt:{self.attempt}"
        if self.reason_code is not None and self.reason_code not in AUDIT_REASON_CODES:
            data["reason_code"] = "redacted"
        return data


def list_events(path: Path, *, after_id: int = 0, limit: int = 100,
                job_id: int | None = None) -> tuple[JobEvent, ...]:
    _integer(after_id, "after_id", 0, 2**63-1)
    _integer(limit, "limit", 1, 1000)
    if job_id is not None:
        _integer(job_id, "job_id", 1, 2**63-1)
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        _load_state(conn)
        rows = conn.execute("""
            SELECT id,timestamp_utc,job_id,event_type,from_state,to_state,attempt,
                   fencing_token,policy_revision,reason_code FROM job_event
            WHERE id>? AND (? IS NULL OR job_id=?) ORDER BY id LIMIT ?
        """, (after_id, job_id, job_id, limit))
        return tuple(JobEvent(*row) for row in rows)


def list_governance_events(path: Path, *, after_id: int = 0, limit: int = 100) -> tuple[dict, ...]:
    _integer(after_id, "after_id", 0, 2**63-1)
    _integer(limit, "limit", 1, 1000)
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        _load_state(conn)
        rows = conn.execute("""SELECT id,timestamp_utc,action,policy_revision FROM governance_event
                            WHERE id>? ORDER BY id LIMIT ?""", (after_id, limit))
        return tuple({"id": event_id, "timestamp_utc": timestamp,
                      "action": action if action in ("INITIALIZED", "EMERGENCY_STOP") else "redacted",
                      "policy_revision": revision}
                     for event_id, timestamp, action, revision in rows)


def operational_summary(path: Path) -> dict:
    """Snapshot counters, not evidence of a functioning production service."""
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        state = _load_state(conn)
        now = conn.execute("SELECT strftime('%Y-%m-%dT%H:%M:%fZ','now')").fetchone()[0]
        counts = {job_state.value: 0 for job_state in JobState}
        for name, count in conn.execute("SELECT state,count(*) FROM job GROUP BY state"):
            counts[JobState(name).value] = count
        expired = conn.execute("""SELECT count(*) FROM job WHERE state IN ('leased','running')
                               AND lease_until<=?""", (now,)).fetchone()[0]
        due_retries = conn.execute("SELECT count(*) FROM job WHERE state='retry_wait' AND next_run_at<=?",
                                   (now,)).fetchone()[0]
        return {**state.status(), "schema_version": SCHEMA_VERSION, "timestamp_utc": now,
                "synthetic_database": bool(conn.execute("SELECT 1 FROM synthetic_harness WHERE id=1").fetchone()),
                "job_counts": counts, "total_jobs": sum(counts.values()),
                "expired_claims": expired, "due_retries": due_retries,
                "job_event_count": conn.execute("SELECT count(*) FROM job_event").fetchone()[0],
                "governance_event_count": conn.execute("SELECT count(*) FROM governance_event").fetchone()[0]}
