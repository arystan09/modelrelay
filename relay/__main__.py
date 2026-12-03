"""ModelRelay's process entry points."""

import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from os import environ
from pathlib import Path

import uvicorn

from .api import create_app
from .models import Settings
from .store import Store
from .worker import run_worker


def promote_route(store: Store, path: Path) -> dict[str, object]:
    """Recompute the synthetic gate in this checkout before a local transition."""
    with path.open("rb") as f:
        content = f.read(1024 * 1024 + 1)
    if len(content) > 1024 * 1024:
        raise ValueError("Oversized gate report")
    report = json.loads(content)
    if (
        not isinstance(report, dict)
        or type(report.get("schema_version")) is not int
        or report["schema_version"] != 1
        or report.get("passed") is not True
        or report.get("reasons") != []
        or report.get("baseline_route") != "stable-v1"
        or report.get("candidate_route") != "candidate-v2"
        or report.get("baseline_scenario") != "normal"
        or report.get("candidate_scenario") != "flaky"
        or not isinstance(report.get("corpus_sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", report["corpus_sha256"])
    ):
        raise ValueError("Unexpected or blocked gate report")
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="modelrelay-promote-") as directory:
        fresh = Path(directory) / "gate.json"
        # Run the same paired process-level test that CI uses. It creates private
        # temporary databases; neither the active DB nor any Ollama configuration
        # participates in evaluating a promotion.
        subprocess.run(
            [
                sys.executable, "-m", "evaluation.run",
                "--candidate-scenario", "flaky", "--require-pass", "--output", str(fresh),
            ],
            cwd=root,
            env={key: value for key, value in environ.items()
                 if not key.startswith("RELAY_") and key != "PYTHONPATH"},
            stdout=subprocess.DEVNULL,
            check=True,
            timeout=180,
        )
        expected = json.loads(fresh.read_bytes())
        if json.dumps(report, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError("Report differs from a fresh release-gate run for this checkout")
    return store.update_route("candidate-v2", "promotion", hashlib.sha256(content).hexdigest())


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m relay")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("api", help="Run the HTTP API")
    worker = subcommands.add_parser("worker", help="Run the ticket worker")
    worker.add_argument("--once", action="store_true", help="Process at most one available ticket")
    promote = subcommands.add_parser("promote", help="Activate candidate-v2 using a passing local report")
    promote.add_argument("report", type=Path)
    subcommands.add_parser("rollback", help="Route new tickets to stable-v1")
    subcommands.add_parser("active-route", help="Show the local route used for new tickets")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.command == "api":
        uvicorn.run(
            create_app(settings),
            host=environ.get("RELAY_HOST", environ.get("HOST", "127.0.0.1")),
            port=int(environ.get("RELAY_PORT", environ.get("PORT", "8000"))),
            access_log=False,
        )
    elif args.command == "worker":
        try:
            asyncio.run(run_worker(Store(settings.db), settings, args.once))
        except KeyboardInterrupt:
            pass
    elif args.command == "promote":
        if settings.ollama_model:
            parser.error("The synthetic gate cannot promote a live Ollama configuration")
        try:
            result = promote_route(Store(settings.db), args.report)
        except subprocess.SubprocessError:
            parser.error("Fresh keyless replay did not pass; active route left unchanged")
        except (OSError, ValueError) as exc:
            parser.error(f"Cannot promote: {exc}; active route left unchanged")
        print(json.dumps(result, sort_keys=True))
    elif args.command == "rollback":
        result = Store(settings.db).update_route("stable-v1", "rollback", None)
        print(json.dumps(result, sort_keys=True))
    else:
        result = Store(settings.db).active_route(settings.route_version)
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
