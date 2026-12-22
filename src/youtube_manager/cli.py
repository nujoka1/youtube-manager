"""Offline application entry point."""
import argparse
import json

def main() -> int:
    parser = argparse.ArgumentParser(description="YouTube Manager offline foundation")
    parser.add_argument("command", choices=["status"])
    parser.parse_args()
    print(json.dumps({"stage": "foundation", "mode": "OFF", "publishing_enabled": False, "paid_calls_enabled": False}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
