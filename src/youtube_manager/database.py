"""SQLite governance foundation. Only explicit initialization may create a DB."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

from .config import Mode, Policy, RuntimeState

APPLICATION_ID = 0x59544D31  # YTM1
SCHEMA_VERSION = 1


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


@contextmanager
def _connection(path: Path, *, mode: str) -> Iterator[sqlite3.Connection]:
    # URI modes prevent accidental creation during reads or stop requests.
    uri = path.resolve().as_uri() + "?mode=" + mode
    with _closing_connection(uri) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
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


def _load_state(conn: sqlite3.Connection) -> RuntimeState:
    if (conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
            or conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION):
        raise DatabaseError("Unrecognized or unsupported database schema")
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
    """Create version one atomically; existing installations are never reset."""
    with _connection(path, mode="rwc") as conn, _transaction(conn, write=True):
        app_id = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if app_id == 0 and version == 0:
            if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise DatabaseError("Refusing to migrate an unrelated database")
            for statement in MIGRATION_1:
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return _load_state(conn)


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
