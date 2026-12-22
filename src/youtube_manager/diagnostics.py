"""Structured, allowlisted operational diagnostics; never log raw arguments/errors."""
from datetime import datetime, timezone
from functools import wraps
import json
import logging
from uuid import uuid4

from .database import AUDIT_REASON_CODES

LOGGER = logging.getLogger("youtube_manager.operations")
LOGGER.addHandler(logging.NullHandler())

_OPERATIONS = frozenset({
    "enqueue", "cancel", "synthetic_initialize", "synthetic_run_one",
    "synthetic_recover", "synthetic_heartbeat",
})
_ERRORS = {
    "StaleLease": "stale_lease",
    "QueueError": "queue_denied",
    "IdempotencyConflict": "idempotency_conflict",
    "JobNotFound": "job_not_found",
    "InvalidTransition": "invalid_transition",
    "DatabaseError": "database_unavailable_or_invalid",
    "ConfigurationError": "configuration_invalid",
    "IntegrityError": "integrity_error",
    "OperationalError": "database_operation_failed",
    "ValueError": "invalid_input",
    "FileExistsError": "file_exists",
    "OSError": "filesystem_error",
}


def _emit(operation: str, correlation: str, outcome: str, *, error: Exception | None = None,
          job_id: int | None = None, attempt: int | None = None,
          job_state: str | None = None, reason_code: str | None = None) -> None:
    # A best-effort diagnostic must not change a committed transaction's outcome.
    try:
        data = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "operation": operation, "correlation_id": correlation, "outcome": outcome}
        if error is not None:
            data["error_code"] = _ERRORS.get(type(error).__name__, "unexpected_error")
        if type(job_id) is int and job_id > 0:
            data["job_id"] = job_id
            data["job_correlation_id"] = f"job:{job_id}"
        if type(attempt) is int and attempt >= 0:
            data["attempt"] = attempt
        if job_state in ("queued", "leased", "running", "succeeded", "retry_wait", "quarantined", "cancelled"):
            data["job_state"] = str(job_state)
        if reason_code is not None:
            data["reason_code"] = reason_code if reason_code in AUDIT_REASON_CODES else "redacted"
        LOGGER.log(logging.WARNING if error is not None else logging.INFO,
                   json.dumps(data, separators=(",", ":")))
    except Exception:
        pass


def trace_operation(operation: str):
    """Log a fixed operation label and outcome; omit all invocation arguments."""
    if operation not in _OPERATIONS:
        raise ValueError("Unknown diagnostic operation")

    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            correlation = uuid4().hex
            try:
                result = function(*args, **kwargs)
            except Exception as exc:
                _emit(operation, correlation, "failed", error=exc)
                raise
            job = getattr(result, "job", result)
            _emit(operation, correlation, "no_work" if result is None and operation == "synthetic_run_one" else "completed",
                  job_id=getattr(job, "id", None), attempt=getattr(job, "attempt", None),
                  job_state=getattr(job, "state", None), reason_code=getattr(job, "failure_reason", None))
            return result
        return wrapped
    return decorate
