#!/usr/bin/env python3
"""Run the same audited route-control command natively or in local Compose."""

import argparse
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 210


def change_route(action, report, compose):
    if compose:
        command = ["docker", "compose", "exec", "-T", "api"]
        if action == "promote":
            # The deployed image re-runs the gate in its isolated /tmp tmpfs.
            # Only the report is passed in; the host never approves it separately.
            command += [
                "sh", "-ec",
                'f=$(mktemp); trap \'rm -f "$f"\' EXIT; cat > "$f"; python -m relay promote "$f"',
            ]
        else:
            command += ["python", "-m", "relay", action]
        subprocess.run(
            command, input=report.read_bytes() if report is not None else None,
            cwd=ROOT, check=True, timeout=TIMEOUT,
        )
        return
    command = [sys.executable, "-m", "relay", action]
    if report is not None:
        command.append(str(report.resolve()))
    subprocess.run(command, cwd=ROOT, check=True, timeout=TIMEOUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["promote", "rollback"])
    parser.add_argument("--report", type=Path)
    parser.add_argument("--compose", action="store_true", help="control the running local Compose instance")
    args = parser.parse_args()
    if args.action == "promote" and args.report is None:
        parser.error("--report is required to promote")
    if args.action == "rollback" and args.report is not None:
        parser.error("--report is not used for rollback")
    try:
        change_route(args.action, args.report, args.compose)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Release command failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
