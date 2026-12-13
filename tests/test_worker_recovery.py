"""Crash and late-completion checks across real worker processes and the HTTP API."""

from contextlib import contextmanager
import sqlite3
import subprocess
import sys
import time
import unittest

from evaluation.harness import ROOT, RelayProcess


# Run the real worker CLI with a test-only barrier after the deterministic
# provider returns, but before process_once can write its result to SQLite.
PAUSED_WORKER = """
import asyncio
from pathlib import Path
import runpy
import sys

from relay import worker

ready, release = map(Path, sys.argv[1:])
original_route = worker.route

async def pause_before_commit(*args, **kwargs):
    result = await original_route(*args, **kwargs)
    ready.touch()
    while not release.exists():
        await asyncio.sleep(0.01)
    return result

worker.route = pause_before_commit
sys.argv = ["relay", "worker", "--once"]
runpy.run_module("relay", run_name="__main__")
"""
TICKET = "Please refund my invoice."
KEY = "recovery-fixture"


@contextmanager
def paused_worker(app, name="first"):
    ready = app.base_path / f"{name}-provider-returned"
    release = app.base_path / f"{name}-release-worker"
    output = app.base_path / f"{name}-worker.log"
    with output.open("w") as log:
        process = subprocess.Popen(
            [sys.executable, "-c", PAUSED_WORKER, str(ready), str(release)],
            cwd=ROOT,
            env=app.env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 10
            while not ready.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError(f"Worker never reached the barrier:\n{output.read_text()}")
                time.sleep(0.01)
            yield process, release
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


class WorkerRecoveryTest(unittest.TestCase):
    def expire_lease(self, app, identifier):
        # Advance only this fixture's lease, rather than sleeping until it
        # expires. All reclamation and completion still run in real workers.
        with sqlite3.connect(app.db_path, timeout=5) as db:
            changed = db.execute(
                "UPDATE tickets SET lease_until=? WHERE id=? AND status='running'",
                (time.time() - 1, identifier),
            ).rowcount
        self.assertEqual(changed, 1)

    def trace(self, app, identifier):
        status, payload = app.get(f"/v1/tickets/{identifier}/events")
        self.assertEqual(status, 200)
        return payload["events"]

    def assert_claimed_once(self, app, identifier):
        ticket = app.ticket(identifier)
        self.assertEqual((ticket["status"], ticket["attempts"]), ("running", 1))
        self.assertIsNone(ticket["result"])
        self.assertEqual([event["kind"] for event in self.trace(app, identifier)],
                         ["queued", "claimed"])

    def assert_recovered(self, app, identifier):
        ticket = app.ticket(identifier)
        self.assertEqual((ticket["status"], ticket["attempts"]), ("done", 2))
        self.assertEqual(ticket["result"], {
            "category": "billing", "priority": "normal", "provider": "primary",
        })
        events = self.trace(app, identifier)
        self.assertEqual([event["kind"] for event in events],
                         ["queued", "claimed", "lease_expired", "claimed", "provider_ok", "done"])
        self.assertEqual([event["attempt"] for event in events if event["kind"] == "claimed"],
                         [1, 2])
        self.assertEqual({event["route_version"] for event in events}, {"candidate-v2"})
        return ticket, events

    def test_killed_worker_does_not_lose_the_ticket_or_allow_an_early_reclaim(self):
        with RelayProcess(
            "normal", RELAY_LEASE_SECONDS="300", RELAY_ROUTE_VERSION="candidate-v2",
        ) as app:
            identifier = app.enqueued(TICKET, KEY)
            with paused_worker(app) as (process, _):
                self.assert_claimed_once(app, identifier)
                process.kill()
                self.assertNotEqual(process.wait(timeout=5), 0)

            app.worker()
            self.assert_claimed_once(app, identifier)
            self.assertEqual(app.enqueued(TICKET, KEY), identifier)

            self.expire_lease(app, identifier)
            app.worker()
            recovered = self.assert_recovered(app, identifier)
            self.assertEqual(app.enqueued(TICKET, KEY), identifier)
            app.worker()
            self.assertEqual(self.assert_recovered(app, identifier), recovered)
            status, payload = app.get("/metrics")
            self.assertEqual(status, 200)
            self.assertEqual(payload["tickets"]["done"], 1)

    def test_late_worker_cannot_append_events_or_overwrite_the_result(self):
        with RelayProcess(
            "normal", RELAY_LEASE_SECONDS="300", RELAY_ROUTE_VERSION="candidate-v2",
        ) as app:
            identifier = app.enqueued(TICKET, KEY)
            with paused_worker(app) as (first, release_first):
                self.assert_claimed_once(app, identifier)
                self.expire_lease(app, identifier)
                with paused_worker(app, "replacement") as (second, release_second):
                    ticket = app.ticket(identifier)
                    self.assertEqual((ticket["status"], ticket["attempts"]), ("running", 2))
                    self.assertIsNone(ticket["result"])
                    events = self.trace(app, identifier)

                    release_first.touch()
                    self.assertEqual(first.wait(timeout=5), 0)
                    self.assertEqual(app.ticket(identifier), ticket)
                    self.assertEqual(self.trace(app, identifier), events)

                    release_second.touch()
                    self.assertEqual(second.wait(timeout=5), 0)

            self.assert_recovered(app, identifier)

    def test_crash_on_the_final_attempt_leaves_one_review_record(self):
        with RelayProcess("normal", RELAY_LEASE_SECONDS="300", RELAY_MAX_ATTEMPTS="1") as app:
            identifier = app.enqueued(TICKET, KEY)
            with paused_worker(app) as (process, _):
                self.assert_claimed_once(app, identifier)
                process.kill()
                self.assertNotEqual(process.wait(timeout=5), 0)

            self.expire_lease(app, identifier)
            app.worker()
            ticket = app.ticket(identifier)
            self.assertEqual((ticket["status"], ticket["attempts"]), ("needs_review", 1))
            self.assertEqual(ticket["reason"], "attempts_exhausted")
            self.assertIsNone(ticket["result"])
            events = self.trace(app, identifier)
            self.assertEqual([event["kind"] for event in events],
                             ["queued", "claimed", "needs_review"])
            app.worker()
            self.assertEqual((app.ticket(identifier), self.trace(app, identifier)), (ticket, events))
