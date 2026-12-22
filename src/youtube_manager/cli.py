"""Offline application entry point."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .database import DatabaseError, emergency_stop, initialize, read_state


def main() -> int:
    parser = argparse.ArgumentParser(description="YouTube Manager offline foundation")
    parser.add_argument("command", choices=["status", "init-db", "emergency-stop"])
    parser.add_argument("--db", type=Path, help="Explicit path to local SQLite database")
    args = parser.parse_args()
    if args.db is None:
        if args.command != "status":
            parser.error("--db is required for database operations")
        print(json.dumps({"stage": "foundation", "mode": "OFF",
                          "publishing_enabled": False, "paid_calls_enabled": False,
                          "database_configured": False}))
        return 0
    actions = {"status": read_state, "init-db": initialize, "emergency-stop": emergency_stop}
    try:
        state = actions[args.command](args.db)
    except (DatabaseError, sqlite3.Error, OSError, ValueError):
        print(json.dumps({"error": "database_unavailable_or_invalid",
                          "mode": "OFF", "publishing_enabled": False,
                          "paid_calls_enabled": False, "processing_enabled": False}), file=sys.stderr)
        return 1
    print(json.dumps(state.status()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
