"""SQLite governance foundation. Only explicit initialization may create a DB."""
from contextlib import contextmanager, closing
from functools import lru_cache
from pathlib import Path
import sqlite3
from typing import Iterator

from .config import Mode, Policy, RuntimeState
from .rights_schema import MIGRATION_6, MIGRATION_7
from .admission_schema import MIGRATION_8
from .transcript_schema import MIGRATION_9
from .clock_schema import MIGRATION_10

APPLICATION_ID = 0x59544D31  # YTM1
SCHEMA_VERSION = 10


class DatabaseError(RuntimeError):
    """Database cannot safely be used."""


MIGRATION_1 = (
    """CREATE TABLE policy_revision (
        revision INTEGER PRIMARY KEY CHECK(revision > 0),
        language TEXT NOT NULL CHECK(language = 'en'),
        timezone TEXT,
        shorts_per_day INTEGER NOT NULL CHECK(typeof(shorts_per_day) = 'integer' AND shorts_per_day >= 0),
        long_videos_per_week INTEGER NOT NULL CHECK(typeof(long_videos_per_week) = 'integer' AND long_videos_per_week >= 0),
        daily_ai_budget_usd_cents INTEGER CHECK(daily_ai_budget_usd_cents IS NULL OR
            (typeof(daily_ai_budget_usd_cents) = 'integer' AND daily_ai_budget_usd_cents >= 0)),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    )""",
    """CREATE TABLE runtime_state (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        mode TEXT NOT NULL CHECK(mode IN ('OFF','PROCESS_ONLY','PRIVATE_TEST','SUPERVISED','AUTONOMOUS')),
        emergency_stop INTEGER NOT NULL CHECK(emergency_stop IN (0,1)),
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision)
    )""",
    """CREATE TABLE governance_event (
        id INTEGER PRIMARY KEY,
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        action TEXT NOT NULL,
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision)
    )""",
    """CREATE TRIGGER policy_no_update BEFORE UPDATE ON policy_revision
        BEGIN SELECT RAISE(ABORT, 'policy revisions are immutable'); END""",
    """CREATE TRIGGER policy_no_delete BEFORE DELETE ON policy_revision
        BEGIN SELECT RAISE(ABORT, 'policy revisions are immutable'); END""",
    """INSERT INTO policy_revision(revision, language, timezone, shorts_per_day,
        long_videos_per_week, daily_ai_budget_usd_cents)
        VALUES(1, 'en', NULL, 5, 2, NULL)""",
    "INSERT INTO runtime_state VALUES(1, 'OFF', 0, 1)",
    "INSERT INTO governance_event(action, policy_revision) VALUES('INITIALIZED', 1)",
)


MIGRATION_2 = (
    """CREATE TABLE job (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK(length(kind) BETWEEN 1 AND 64),
        subject_id TEXT NOT NULL CHECK(length(subject_id) BETWEEN 1 AND 128),
        idempotency_key TEXT NOT NULL UNIQUE CHECK(length(idempotency_key) BETWEEN 1 AND 128),
        state TEXT NOT NULL CHECK(state IN ('queued','leased','running','succeeded',
            'retry_wait','quarantined','cancelled')),
        attempt INTEGER NOT NULL DEFAULT 0 CHECK(typeof(attempt) = 'integer' AND attempt >= 0),
        lease_until TEXT,
        fencing_token INTEGER NOT NULL DEFAULT 0 CHECK(typeof(fencing_token) = 'integer' AND fencing_token >= 0),
        next_run_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision)
    )""",
    "CREATE INDEX job_queue_order ON job(state, next_run_at, id)",
    """CREATE TRIGGER job_identity_no_update
        BEFORE UPDATE OF id, kind, subject_id, idempotency_key, policy_revision, created_at ON job
        BEGIN SELECT RAISE(ABORT, 'job identity is immutable'); END""",
    """CREATE TRIGGER job_no_delete BEFORE DELETE ON job
        BEGIN SELECT RAISE(ABORT, 'job identity must be retained'); END""",
)


MIGRATION_3 = (
    """CREATE TABLE job_dependency (
        job_id INTEGER NOT NULL REFERENCES job(id),
        prerequisite_id INTEGER NOT NULL REFERENCES job(id),
        PRIMARY KEY(job_id, prerequisite_id),
        CHECK(prerequisite_id < job_id)
    )""",
    "CREATE INDEX job_dependency_prerequisite ON job_dependency(prerequisite_id)",
    """CREATE TRIGGER dependency_no_update BEFORE UPDATE ON job_dependency
        BEGIN SELECT RAISE(ABORT, 'job dependencies are immutable'); END""",
    """CREATE TRIGGER dependency_no_delete BEFORE DELETE ON job_dependency
        BEGIN SELECT RAISE(ABORT, 'job dependencies are immutable'); END""",
    """CREATE TABLE synthetic_harness (
        id INTEGER PRIMARY KEY CHECK(id = 1)
    )""",
)


MIGRATION_4 = (
    "ALTER TABLE synthetic_harness ADD COLUMN instance_id TEXT",
    "UPDATE synthetic_harness SET instance_id=lower(hex(randomblob(16)))",
    "ALTER TABLE job ADD COLUMN failure_reason TEXT",
    "CREATE INDEX job_lease_expiry ON job(state, lease_until, id)",
    """UPDATE job SET state='quarantined', failure_reason='legacy_unleased_claim',
        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE state IN ('leased','running') AND kind IN ('synthetic.pass','synthetic.fail')
        AND substr(subject_id,1,10)='synthetic:' AND attempt=1 AND fencing_token=1
        AND lease_until IS NULL AND EXISTS(SELECT 1 FROM synthetic_harness WHERE id=1)""",
    """UPDATE job SET failure_reason='legacy_quarantine'
        WHERE state='quarantined' AND failure_reason IS NULL
        AND kind IN ('synthetic.pass','synthetic.fail') AND substr(subject_id,1,10)='synthetic:'
        AND EXISTS(SELECT 1 FROM synthetic_harness WHERE id=1)""",
)


AUDIT_REASON_CODES = (
    "legacy_unleased_claim", "legacy_quarantine", "emergency_stop",
    "retry_exhausted:lease_expired", "retry_exhausted:synthetic_transient",
    "lease_expired", "synthetic_transient", "synthetic_permanent",
    "dependency_failed", "redacted",
)
_REASON_VALUES = ",".join("'" + code + "'" for code in AUDIT_REASON_CODES)
_STATE_VALUES = "'queued','leased','running','succeeded','retry_wait','quarantined','cancelled'"


def _audit_reason(column: str) -> str:
    # Constant SQL expressions only; no user input or free-text failure details.
    return (f"CASE WHEN {column} IS NULL THEN NULL "
            f"WHEN {column} IN ({_REASON_VALUES}) THEN {column} ELSE 'redacted' END")


MIGRATION_5 = (
    f"""CREATE TABLE job_event (
        id INTEGER PRIMARY KEY,
        timestamp_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        job_id INTEGER NOT NULL REFERENCES job(id),
        event_type TEXT NOT NULL CHECK(event_type IN
            ('baseline_snapshot','registered','state_changed','lease_changed','execution_metadata_changed')),
        from_state TEXT CHECK(from_state IN ({_STATE_VALUES})),
        to_state TEXT NOT NULL CHECK(to_state IN ({_STATE_VALUES})),
        attempt INTEGER NOT NULL CHECK(typeof(attempt)='integer' AND attempt>=0),
        fencing_token INTEGER NOT NULL CHECK(typeof(fencing_token)='integer' AND fencing_token>=0),
        policy_revision INTEGER NOT NULL REFERENCES policy_revision(revision),
        reason_code TEXT CHECK(reason_code IN ({_REASON_VALUES}))
    )""",
    "CREATE INDEX job_event_by_job ON job_event(job_id,id)",
    f"""INSERT INTO job_event(job_id,event_type,from_state,to_state,attempt,fencing_token,policy_revision,reason_code)
        SELECT id,'baseline_snapshot',NULL,state,attempt,fencing_token,policy_revision,
               {_audit_reason("failure_reason")} FROM job ORDER BY id""",
    f"""CREATE TRIGGER job_event_insert AFTER INSERT ON job BEGIN
        INSERT INTO job_event(job_id,event_type,from_state,to_state,attempt,fencing_token,policy_revision,reason_code)
        VALUES(NEW.id,'registered',NULL,NEW.state,NEW.attempt,NEW.fencing_token,NEW.policy_revision,
               {_audit_reason("NEW.failure_reason")});
    END""",
    f"""CREATE TRIGGER job_event_update AFTER UPDATE OF state,attempt,fencing_token,lease_until,next_run_at,failure_reason ON job
        WHEN OLD.state IS NOT NEW.state OR OLD.attempt IS NOT NEW.attempt
          OR OLD.fencing_token IS NOT NEW.fencing_token OR OLD.lease_until IS NOT NEW.lease_until
          OR OLD.next_run_at IS NOT NEW.next_run_at OR OLD.failure_reason IS NOT NEW.failure_reason
        BEGIN
        INSERT INTO job_event(job_id,event_type,from_state,to_state,attempt,fencing_token,policy_revision,reason_code)
        VALUES(NEW.id, CASE WHEN OLD.state IS NOT NEW.state THEN 'state_changed'
                            WHEN OLD.lease_until IS NOT NEW.lease_until THEN 'lease_changed'
                            ELSE 'execution_metadata_changed' END,
               OLD.state,NEW.state,NEW.attempt,NEW.fencing_token,NEW.policy_revision,
               {_audit_reason("NEW.failure_reason")});
        END""",
    """CREATE TRIGGER job_event_no_update BEFORE UPDATE ON job_event
        BEGIN SELECT RAISE(ABORT,'job audit history is append-only'); END""",
    """CREATE TRIGGER job_event_no_delete BEFORE DELETE ON job_event
        BEGIN SELECT RAISE(ABORT,'job audit history is append-only'); END""",
    """CREATE TRIGGER governance_event_no_update BEFORE UPDATE ON governance_event
        BEGIN SELECT RAISE(ABORT,'governance audit history is append-only'); END""",
    """CREATE TRIGGER governance_event_no_delete BEFORE DELETE ON governance_event
        BEGIN SELECT RAISE(ABORT,'governance audit history is append-only'); END""",
)


@contextmanager
def _connection(path: Path, *, mode: str) -> Iterator[sqlite3.Connection]:
    # URI modes prevent accidental creation during reads or stop requests.
    uri = path.resolve().as_uri() + "?mode=" + mode
    with _closing_connection(uri) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA recursive_triggers = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if mode != "ro":
            conn.execute("PRAGMA synchronous = FULL")
        yield conn


@contextmanager
def _closing_connection(uri: str) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=5)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _transaction(conn: sqlite3.Connection, *, write: bool) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


_SCHEMA_QUERY = ("SELECT type,name,tbl_name,sql FROM sqlite_schema "
                 "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'")


@lru_cache(maxsize=SCHEMA_VERSION)
def _expected_schema(version: int) -> dict[tuple[str, str], tuple[str, str]]:
    """Build a trusted reference from shipped migrations, never from a user DB."""
    migrations = (MIGRATION_1, MIGRATION_2, MIGRATION_3, MIGRATION_4, MIGRATION_5, MIGRATION_6, MIGRATION_7, MIGRATION_8, MIGRATION_9, MIGRATION_10)
    if not 1 <= version <= len(migrations):
        raise DatabaseError("Unsupported reference schema")
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.execute("PRAGMA foreign_keys = ON")
        reference.execute("PRAGMA recursive_triggers = ON")
        for migration in migrations[:version]:
            for statement in migration:
                reference.execute(statement)
        return {(kind, name): (table, sql)
                for kind, name, table, sql in reference.execute(_SCHEMA_QUERY)}


def _verify_schema(conn: sqlite3.Connection, version: int) -> None:
    if (conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1
            or conn.execute("PRAGMA recursive_triggers").fetchone()[0] != 1):
        raise DatabaseError("Required database safeguards are disabled")
    actual = {(kind, name): (table, sql)
              for kind, name, table, sql in conn.execute(_SCHEMA_QUERY)}
    expected = _expected_schema(version)
    if any(actual.get(key) != definition for key, definition in expected.items()):
        raise DatabaseError("Required database schema object missing or changed")


def _load_state(conn: sqlite3.Connection, *, schema_version: int = SCHEMA_VERSION) -> RuntimeState:
    if (conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
            or conn.execute("PRAGMA user_version").fetchone()[0] != schema_version):
        raise DatabaseError("Unrecognized or unsupported database schema")
    _verify_schema(conn, schema_version)
    rows = conn.execute("""
        SELECT s.mode, s.emergency_stop, p.revision, p.language, p.timezone,
               p.shorts_per_day, p.long_videos_per_week, p.daily_ai_budget_usd_cents
        FROM runtime_state s JOIN policy_revision p ON s.policy_revision = p.revision
        WHERE s.id = 1
    """).fetchall()
    if len(rows) != 1:
        raise DatabaseError("Missing or invalid governance state")
    mode, stopped, *policy = rows[0]
    if type(stopped) is not int or stopped not in (0, 1):
        raise DatabaseError("Invalid emergency-stop state")
    try:
        return RuntimeState(Mode(mode), bool(stopped), Policy(*policy))
    except ValueError as exc:
        raise DatabaseError("Invalid or unsupported governance configuration") from exc


def initialize(path: Path) -> RuntimeState:
    """Apply supported migrations atomically; never reset existing state."""
    with _connection(path, mode="rwc") as conn, _transaction(conn, write=True):
        app_id = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if app_id == 0 and version == 0:
            if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise DatabaseError("Refusing to migrate an unrelated database")
            for statement in MIGRATION_1:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute("PRAGMA user_version = 1")
            app_id, version = APPLICATION_ID, 1
        if app_id == APPLICATION_ID and version == 1:
            _load_state(conn, schema_version=1)
            for statement in MIGRATION_2:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 2")
            version = 2
        if app_id == APPLICATION_ID and version == 2:
            _load_state(conn, schema_version=2)
            for statement in MIGRATION_3:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 3")
            version = 3
        if app_id == APPLICATION_ID and version == 3:
            _load_state(conn, schema_version=3)
            for statement in MIGRATION_4:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 4")
            version = 4
        if app_id == APPLICATION_ID and version == 4:
            _load_state(conn, schema_version=4)
            for statement in MIGRATION_5:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 5")
            version = 5
        if app_id == APPLICATION_ID and version == 5:
            _load_state(conn, schema_version=5)
            for statement in MIGRATION_6:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 6")
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise DatabaseError("Foreign key integrity check failed during migration")
            version = 6
        if app_id == APPLICATION_ID and version == 6:
            _load_state(conn, schema_version=6)
            for statement in MIGRATION_7:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 7")
            version = 7
        if app_id == APPLICATION_ID and version == 7:
            _load_state(conn, schema_version=7)
            for statement in MIGRATION_8:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 8")
            version = 8
        if app_id == APPLICATION_ID and version == 8:
            _load_state(conn, schema_version=8)
            for statement in MIGRATION_9:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 9")
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise DatabaseError("Foreign key integrity check failed during migration")
            version = 9
        if app_id == APPLICATION_ID and version == 9:
            _load_state(conn, schema_version=9)
            for statement in MIGRATION_10:
                conn.execute(statement)
            conn.execute("PRAGMA user_version = 10")
        state = _load_state(conn)
        conn.execute("SELECT id, kind, subject_id, idempotency_key, state, attempt, "
                     "lease_until, fencing_token, next_run_at, created_at, updated_at, "
                     "policy_revision, failure_reason FROM job LIMIT 0")
        conn.execute("SELECT job_id, prerequisite_id FROM job_dependency LIMIT 0")
        conn.execute("SELECT id, instance_id FROM synthetic_harness LIMIT 0")
        conn.execute("SELECT id,timestamp_utc,job_id,event_type,from_state,to_state,attempt,"
                     "fencing_token,policy_revision,reason_code FROM job_event LIMIT 0")
        return state


def read_state(path: Path) -> RuntimeState:
    with _connection(path, mode="ro") as conn, _transaction(conn, write=False):
        return _load_state(conn)


def emergency_stop(path: Path) -> RuntimeState:
    """Latch stop and journal the transition in a single transaction."""
    with _connection(path, mode="rw") as conn, _transaction(conn, write=True):
        state = _load_state(conn)
        if not state.emergency_stop:
            conn.execute("UPDATE runtime_state SET emergency_stop = 1 WHERE id = 1")
            conn.execute(
                "INSERT INTO governance_event(action, policy_revision) VALUES(?, ?)",
                ("EMERGENCY_STOP", state.policy.revision),
            )
        return _load_state(conn)

