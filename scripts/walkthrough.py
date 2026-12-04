"""Reproduce the release workflow against a clean local demo stack."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

from demo import ticket
from release import ROOT, change_route


def replay(scenario, path):
    subprocess.run(
        [sys.executable, "-m", "evaluation.run", "--candidate-scenario", scenario,
         "--output", str(path)],
        cwd=ROOT, stdout=subprocess.DEVNULL, check=True, timeout=180,
    )
    return json.loads(path.read_text(encoding="utf-8"))


def probe(url, route):
    job, _ = ticket(url, "I need a refund for a duplicate invoice.", str(uuid4()))
    if (job["status"], job["route_version"], (job["result"] or {}).get("category")) != (
        "done", route, "billing"
    ):
        raise RuntimeError(f"Expected a completed billing ticket on {route}; got {job['status']}")
    return job["route_version"]


def walkthrough(compose, url):
    print(f"Start: new tickets use {probe(url, 'stable-v1')}", flush=True)
    with tempfile.TemporaryDirectory(prefix="modelrelay-walkthrough-") as directory:
        blocked_path = Path(directory) / "blocked.json"
        blocked = replay("outage", blocked_path)
        if blocked["passed"] is not False:
            raise RuntimeError("The synthetic outage unexpectedly passed the gate")
        try:
            change_route("promote", blocked_path, compose)
        except subprocess.CalledProcessError as error:
            if error.returncode != 2:
                raise
            print(f"Outage blocked: new tickets still use {probe(url, 'stable-v1')}", flush=True)
        else:
            change_route("rollback", None, compose)
            raise RuntimeError("The running stack accepted a rejected report")

        passing_path = Path(directory) / "passing.json"
        passing = replay("flaky", passing_path)
        if passing["passed"] is not True:
            raise RuntimeError(f"Candidate failed the gate: {passing['reasons']}")
        pairs = passing["matched_pair_counts"]
        print(f"Candidate passed: {pairs['improved']} improved, {pairs['regressed']} regressed"
              f" across {sum(pairs.values())} synthetic cases", flush=True)
        try:
            change_route("promote", passing_path, compose)
            print(f"Promoted: new tickets use {probe(url, 'candidate-v2')}", flush=True)
        finally:
            change_route("rollback", None, compose)

    print(f"Rolled back: new tickets use {probe(url, 'stable-v1')}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose", action="store_true", help="control the running local Compose stack")
    parser.add_argument("--port", type=int, default=8000, help="local demo API port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    walkthrough(args.compose, f"http://127.0.0.1:{args.port}")


if __name__ == "__main__":
    main()
