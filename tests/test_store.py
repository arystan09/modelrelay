"""Lease expiry, stale-writer fencing and atomic idempotent submission."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from relay.store import Event, IdempotencyConflict, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(Path(workspace.name) / "relay.db")

    def test_expired_claim_is_fenced_even_after_reclaim(self):
        with patch("relay.store.time.time", return_value=100.0) as now:
            job = self.store.submit("retry", "Please reset my login", "candidate-v2")
            first = self.store.claim(10, 2)
            self.assertIsNone(self.store.claim(10, 2))
            self.assertEqual(first.route_version, "candidate-v2")
            now.return_value = 110.0
            second = self.store.claim(10, 2)
            self.assertEqual((second.id, second.attempt), (job["id"], 2))
            self.assertNotEqual(first.token, second.token)
            self.assertFalse(self.store.complete(first, "done", [Event("stale")], result={
                "category": "billing", "priority": "normal", "provider": "primary",
            }))
            self.assertTrue(self.store.complete(second, "done", [], result={
                "category": "access", "priority": "normal", "provider": "primary",
            }))
            self.assertEqual(self.store.get(job["id"])["result"]["category"], "access")
            events = [event["kind"] for event in self.store.events(job["id"])]
            self.assertEqual(events, ["queued", "claimed", "lease_expired", "claimed", "done"])

    def test_lease_at_final_attempt_goes_to_review(self):
        with patch("relay.store.time.time", return_value=100.0) as now:
            job = self.store.submit("final", "An invoice")
            claim = self.store.claim(2, 1)
            now.return_value = 102.0
            self.assertFalse(self.store.complete(claim, "done", []))
            self.assertIsNone(self.store.claim(2, 1))
            ticket = self.store.get(job["id"])
            self.assertEqual(ticket["status"], "needs_review")
            self.assertEqual(ticket["reason"], "attempts_exhausted")

    def test_concurrent_submission_and_route_immutability(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(
                lambda _: self.store.submit("same", "Please refund", "stable-v1"), range(16)
            ))
        self.assertEqual(len({job["id"] for job in jobs}), 1)
        self.assertEqual(self.store.metrics()["tickets"]["queued"], 1)
        later = self.store.submit("same", "Please refund", "candidate-v2")
        self.assertEqual(later["route_version"], "stable-v1")
        with self.assertRaises(IdempotencyConflict):
            self.store.submit("same", "Different text", "candidate-v2")
