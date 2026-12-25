"""Deterministic fixture-only rights lifecycle; NEVER an execution authority."""
from dataclasses import dataclass, asdict, field
from collections.abc import Mapping, Callable
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from .clock_guard import clock_transaction
from .database import DatabaseError, _connection, _load_state, _transaction
from .rights_schema import ALL_ACTIONS, CHANNEL_ACTIONS
from .synthetic_worker import _harness_id

MAX_TIME = 253402300799999
MAX_ID = 2**63 - 1
MAX_EVIDENCE_BYTES = 65536
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", re.ASCII)
_CHANNEL = re.compile(r"UC[A-Za-z0-9_-]{22}", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)


class RightsError(DatabaseError):
    """Fixed-code failure of a fixture rights mutation."""


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _token(value):
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def _channel(value):
    return isinstance(value, str) and _CHANNEL.fullmatch(value) is not None


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


@dataclass(frozen=True)
class FixtureClaim:
    recording_id: int
    revision: int
    lineage: int
    disposition: str
    evidence_ref: str
    reviewer_ref: str
    actor_ref: str
    correlation_id: str
    valid_from_ms: int | None
    expires_at_ms: int | None
    allowed_actions: int
    destination_channel_id: str | None
    policy_revision: int

    def valid(self):
        if not all(_integer(value, 1, MAX_ID) for value in
                   (self.recording_id, self.revision, self.lineage, self.policy_revision)):
            return False
        if not all(_token(value) for value in
                   (self.evidence_ref, self.reviewer_ref, self.actor_ref, self.correlation_id)):
            return False
        if not _integer(self.allowed_actions, 0, ALL_ACTIONS):
            return False
        if self.disposition == "revoke":
            return (self.allowed_actions == 0 and self.valid_from_ms is None
                    and self.expires_at_ms is None and self.destination_channel_id is None)
        if self.disposition != "grant":
            return False
        return (self.allowed_actions > 0
                and _integer(self.valid_from_ms, 0, MAX_TIME)
                and _integer(self.expires_at_ms, 1, MAX_TIME)
                and self.valid_from_ms < self.expires_at_ms
                and (_channel(self.destination_channel_id) if self.allowed_actions & CHANNEL_ACTIONS
                     else self.destination_channel_id is None))


@dataclass(frozen=True)
class RightsVerdict:
    eligible: bool
    reason: str
    recording_id: int | None = None
    revision: int | None = None
    policy_revision: int | None = None
    requested_actions: int | None = None
    execution_authorized: bool = field(default=False, init=False)


def fixture_evidence(claim: FixtureClaim, *, source_sha256: str) -> bytes:
    """Canonical synthetic attestation; explicitly NOT proof of actual rights."""
    if type(claim) is not FixtureClaim or not claim.valid() or not _digest(source_sha256):
        raise RightsError("invalid_claim")
    return json.dumps({"format": "ytm-synthetic-evidence-v1", "reviewed_fixture": True,
                       "third_party_fixture_coverage": True, "source_sha256": source_sha256,
                       "claim": asdict(claim)}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("ascii")


def _evidence_hash(claim, source_sha256, evidence: Mapping[str, bytes]) -> str | None:
    try:
        value = evidence[claim.evidence_ref]
        if type(value) is not bytes or not 0 < len(value) <= MAX_EVIDENCE_BYTES:
            return None
        if value != fixture_evidence(claim, source_sha256=source_sha256):
            return None
        return hashlib.sha256(value).hexdigest()
    except Exception:
        # Resolver failure, missing evidence, invalid content all deny; no raw error.
        return None


def _recording(conn, recording_id):
    row = conn.execute("""SELECT r.registration_key,r.source_sha256 FROM recording r
        JOIN source_blob b ON b.sha256=r.source_sha256 WHERE r.id=?""", (recording_id,)).fetchone()
    if row is None or not row[0].startswith("synthetic:") or not _digest(row[1]):
        return None
    return row[1]


_FIELDS = ("recording_id,revision,lineage,disposition,evidence_ref,reviewer_ref,"
           "actor_ref,correlation_id,valid_from_ms,expires_at_ms,allowed_actions,"
           "destination_channel_id,policy_revision")


def _latest(conn, recording_id):
    row = conn.execute(f"""SELECT {_FIELDS},evidence_sha256 FROM rights_revision
        WHERE recording_id=? ORDER BY revision DESC LIMIT 1""", (recording_id,)).fetchone()
    return None if row is None else (FixtureClaim(*row[:-1]), row[-1])


def append_fixture_revision(path: Path, claim: FixtureClaim, *,
                            expected_revision: int, evidence: Mapping[str, bytes]) -> int:
    """CAS append to an explicitly initialized synthetic DB, never production."""
    if (type(claim) is not FixtureClaim or not claim.valid()
            or not _integer(expected_revision, 0, MAX_ID) or claim.revision != expected_revision + 1):
        raise RightsError("invalid_claim")
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        state = _load_state(conn)
        _harness_id(conn)
        if state.emergency_stop and claim.disposition != "revoke":
            raise RightsError("emergency_stop")
        if claim.policy_revision != state.policy.revision:
            raise RightsError("stale_policy")
        source = _recording(conn, claim.recording_id)
        if source is None:
            raise RightsError("unknown_fixture_recording")
        previous = _latest(conn, claim.recording_id)
        if previous is not None and (not previous[0].valid() or not _digest(previous[1])):
            raise RightsError("invalid_history")
        if (0 if previous is None else previous[0].revision) != expected_revision:
            raise RightsError("stale_revision")
        if previous is None:
            if claim.lineage != 1 or claim.disposition != "grant":
                raise RightsError("invalid_lineage")
        elif previous[0].disposition == "revoke":
            if claim.disposition != "grant" or claim.lineage != previous[0].lineage + 1:
                raise RightsError("invalid_lineage")
        elif claim.lineage != previous[0].lineage:
            raise RightsError("invalid_lineage")
        if conn.execute("""SELECT 1 FROM rights_revision WHERE recording_id=?
                        AND evidence_ref=? LIMIT 1""", (claim.recording_id,claim.evidence_ref)).fetchone():
            raise RightsError("evidence_reused")
        digest = _evidence_hash(claim, source, evidence)
        if digest is None:
            raise RightsError("evidence_invalid")
        conn.execute(f"INSERT INTO rights_revision({_FIELDS},evidence_sha256) VALUES("
                     + ",".join("?" for _ in range(14)) + ")",
                     (*(getattr(claim, name) for name in _FIELDS.split(",")), digest))
        return claim.revision


def _valid_request(recording_id, requested_actions, expected_rights_revision,
                   expected_policy_revision, destination_channel_id):
    return not (not _integer(recording_id, 1, MAX_ID)
            or not _integer(requested_actions, 1, ALL_ACTIONS)
            or not _integer(expected_rights_revision, 1, MAX_ID)
            or not _integer(expected_policy_revision, 1, MAX_ID)
            or (not _channel(destination_channel_id) if
                isinstance(requested_actions, int) and requested_actions & CHANNEL_ACTIONS
                else destination_channel_id is not None))



def _evaluate_locked(conn, *, recording_id, requested_actions,
                     expected_rights_revision, expected_policy_revision,
                     destination_channel_id, clock, evidence):
    """Internal decision in caller's BEGIN IMMEDIATE transaction."""
    def verdict(reason, revision=None, policy=None):
        return RightsVerdict(reason == "fixture_eligible", reason, recording_id,
                             revision, policy, requested_actions)

    state = _load_state(conn)
    _harness_id(conn)
    policy = state.policy.revision
    try:
        now = clock()
    except Exception:
        return verdict("clock_invalid", policy=policy)
    row = conn.execute("SELECT high_water_ms FROM rights_clock WHERE id=1").fetchone()
    if row is None or not _integer(row[0], 0, MAX_TIME) or not _integer(now, 0, MAX_TIME):
        return verdict("clock_invalid", policy=policy)
    if now < row[0]:
        return verdict("clock_rollback", policy=policy)
    conn.execute("UPDATE rights_clock SET high_water_ms=? WHERE id=1", (now,))
    if state.emergency_stop:
        return verdict("emergency_stop", policy=policy)
    if expected_policy_revision != policy:
        return verdict("stale_policy", policy=policy)
    source = _recording(conn, recording_id)
    if source is None:
        return verdict("unknown_fixture_recording", policy=policy)
    latest = _latest(conn, recording_id)
    if latest is None:
        return verdict("rights_missing", policy=policy)
    claim, digest = latest
    if not claim.valid() or not _digest(digest):
        return verdict("invalid_history", policy=policy)
    rev = claim.revision
    if claim.disposition == "revoke":
        return verdict("rights_revoked", rev, policy)
    if expected_rights_revision != rev:
        return verdict("stale_revision", rev, policy)
    if claim.policy_revision != policy:
        return verdict("stale_policy", rev, policy)
    if now < claim.valid_from_ms:
        return verdict("rights_not_yet_valid", rev, policy)
    if now >= claim.expires_at_ms:
        return verdict("rights_expired", rev, policy)
    if requested_actions & claim.allowed_actions != requested_actions:
        return verdict("actions_not_granted", rev, policy)
    if requested_actions & CHANNEL_ACTIONS and destination_channel_id != claim.destination_channel_id:
        return verdict("channel_mismatch", rev, policy)
    if _evidence_hash(claim, source, evidence) != digest:
        return verdict("evidence_invalid", rev, policy)
    return verdict("fixture_eligible", rev, policy)


def evaluate(path: Path, *, recording_id: int, requested_actions: int,
             expected_rights_revision: int, expected_policy_revision: int,
             destination_channel_id: str | None, clock: Callable[[], int],
             evidence: Mapping[str, bytes]) -> RightsVerdict:
    """Evaluate fixture eligibility in one serialized snapshot; no execution."""
    if not _valid_request(recording_id, requested_actions, expected_rights_revision,
                          expected_policy_revision, destination_channel_id):
        return RightsVerdict(False, "invalid_request")
    try:
        with _connection(path, mode="rw") as conn, clock_transaction(conn, transaction=_transaction):
            return _evaluate_locked(conn, recording_id=recording_id, requested_actions=requested_actions,
                expected_rights_revision=expected_rights_revision, expected_policy_revision=expected_policy_revision,
                destination_channel_id=destination_channel_id, clock=clock, evidence=evidence)
    except (DatabaseError, sqlite3.Error, OSError):
        return RightsVerdict(False, "database_or_harness_invalid")
