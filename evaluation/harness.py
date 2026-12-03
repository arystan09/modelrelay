"""Run the real API and worker entry points in an isolated temporary database."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib import error, request

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = frozenset({"done", "needs_review"})


def request_json(url: str, *, payload: dict | None = None, key: str | None = None):
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if key is not None:
        headers["Idempotency-Key"] = key
    body = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(url, data=body, headers=headers)
    try:
        response = request.urlopen(req, timeout=5)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read().decode()
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        return response.status, value


class RelayProcess:
    def __init__(self, scenario: str, **overrides: str):
        self.scenario = scenario
        self.overrides = overrides
        self.workspace = tempfile.TemporaryDirectory(prefix="modelrelay-eval-")
        self.base_path = Path(self.workspace.name)
        self.db_path = self.base_path / "relay.sqlite3"
        self.process: subprocess.Popen | None = None
        self.base_url = ""
        self.env: dict[str, str] = {}

    def __enter__(self):
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            self.base_url = f"http://127.0.0.1:{port}"
            self.env = {
                **{k: v for k, v in os.environ.items() if not k.startswith("RELAY_")},
                "RELAY_DB": str(self.db_path),
                "RELAY_HOST": "127.0.0.1",
                "RELAY_PORT": str(port),
                "RELAY_SCENARIO": self.scenario,
                **self.overrides,
            }
            with (self.base_path / "api.log").open("w") as log:
                self.process = subprocess.Popen(
                    [sys.executable, "-m", "relay", "api"],
                    cwd=ROOT, env=self.env, stdout=log, stderr=subprocess.STDOUT,
                )
            end = time.monotonic() + 10
            while time.monotonic() < end and self.process.poll() is None:
                try:
                    if self.get("/healthz")[0] == 200:
                        return self
                except (error.URLError, OSError):
                    pass
                time.sleep(0.05)
            raise RuntimeError(f"API failed to start:\n{self.logs()}")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.workspace.cleanup()

    def logs(self):
        return (self.base_path / "api.log").read_text(errors="replace")

    def get(self, path: str):
        return request_json(self.base_url + path)

    def post(self, text: str, key: str | None):
        return request_json(self.base_url + "/v1/tickets", payload={"text": text}, key=key)

    def worker(self, *, once: bool = True):
        suffix = ["--once"] if once else []
        args = [sys.executable, "-m", "relay", "worker", *suffix]
        kwargs = dict(cwd=ROOT, env=self.env, stderr=subprocess.STDOUT)
        if once:
            result = subprocess.run(
                args, **kwargs, stdout=subprocess.PIPE, text=True, timeout=15, check=False,
            )
            if result.returncode:
                raise RuntimeError(f"Worker exited {result.returncode}:\n{result.stdout}")
            return result.stdout
        with (self.base_path / "worker.log").open("w") as log:
            return subprocess.Popen(args, **kwargs, stdout=log)

    def ticket(self, ticket_id: str):
        status, ticket = self.get(f"/v1/tickets/{ticket_id}")
        if status != 200:
            raise RuntimeError(f"Ticket fetch failed ({status}): {ticket!r}")
        return ticket

    def enqueued(self, text: str, key: str):
        status, ticket = self.post(text, key)
        if status != 202:
            raise RuntimeError(f"Ticket submission failed ({status}): {ticket!r}")
        return ticket["id"]
