"""Offline application entry point."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .database import DatabaseError, emergency_stop, initialize, read_state
from .audit import list_events, list_governance_events, operational_summary


def main() -> int:
    parser = argparse.ArgumentParser(description="YouTube Manager offline foundation")
    parser.add_argument("command", choices=["status", "init-db", "emergency-stop", "diagnostics", "audit-events", "governance-events"])
    parser.add_argument("--db", type=Path, help="Explicit path to local SQLite database")
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--job-id", type=int)
    args = parser.parse_args()
    if args.command not in ("audit-events", "governance-events") and (args.after_id != 0 or args.limit != 100 or args.job_id is not None):
        parser.error("Pagination options apply to audit commands")
    if args.command != "audit-events" and args.job_id is not None:
        parser.error("--job-id applies only to audit-events")
    if args.db is None:
        if args.command != "status":
            parser.error("--db is required for database operations")
        print(json.dumps({"stage": "foundation", "mode": "OFF",
                          "publishing_enabled": False, "paid_calls_enabled": False,
                          "database_configured": False}))
        return 0
    actions = {"status": read_state, "init-db": initialize, "emergency-stop": emergency_stop}
    try:
        if args.command == "diagnostics":
            output = operational_summary(args.db)
        elif args.command == "audit-events":
            output = [event.public() for event in list_events(
                args.db, after_id=args.after_id, limit=args.limit, job_id=args.job_id)]
        elif args.command == "governance-events":
            output = list_governance_events(args.db, after_id=args.after_id, limit=args.limit)
        else:
            output = actions[args.command](args.db).status()
    except (DatabaseError, sqlite3.Error, OSError, ValueError):
        print(json.dumps({"error": "database_unavailable_or_invalid",
                          "mode": "OFF", "publishing_enabled": False,
                          "paid_calls_enabled": False, "processing_enabled": False}), file=sys.stderr)
        return 1
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
