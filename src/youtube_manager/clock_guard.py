"""Fixture clock intent primitive; pending observations are never auto-cleared."""
from contextlib import contextmanager
import secrets

from .database import DatabaseError, _load_state, _transaction


@contextmanager
def clock_transaction(conn, *, transaction=_transaction):
    """Commit intent before observation; clear only with the decision commit.

    Concurrent callers encountering a pending intent fail closed. The caller
    must keep the same connection open throughout both transactions.
    """
    token = secrets.token_hex(16)
    with transaction(conn, write=True):
        _load_state(conn)
        if conn.execute("SELECT 1 FROM clock_intent").fetchone() is not None:
            raise DatabaseError("Clock continuity pending")
        conn.execute("INSERT INTO clock_intent(id,token) VALUES(1,?)", (token,))
    with transaction(conn, write=True):
        _load_state(conn)
        if conn.execute("SELECT id,token FROM clock_intent").fetchall() != [(1, token)]:
            raise DatabaseError("Clock intent identity mismatch")
        yield
        if conn.execute("DELETE FROM clock_intent WHERE id=1 AND token=?", (token,)).rowcount != 1:
            raise DatabaseError("Clock intent clearance failed")
