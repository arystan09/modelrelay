"""Black-box checks of the documented API and worker entry points."""

from __future__ import annotations

import json
import sqlite3
import time
import unittest
from uuid import uuid4

from evaluation.harness import RelayProcess, request_json


class ApiTest(unittest.TestCase):
    def test_submit_deduplicate_validate_and_poll(self):
        message = "Synthetic invoice refund requested for ticket SECRET-FIXTURE-61."
        key = "test-dedup-61"
        with RelayProcess("normal", RELAY_ROUTE_VERSION="candidate-v2") as app:
            self.assertEqual(app.get("/healthz"), (200, {"status": "ok"}))
            self.assertEqual(app.post("", key)[0], 422)
            self.assertEqual(app.post(" " * 3, key)[0], 422)
            self.assertEqual(app.post("a" * 4001, key)[0], 422)
            self.assertEqual(app.post(message, None)[0], 422)
            self.assertEqual(request_json(
                app.base_url + "/v1/tickets", payload={"text": message, "extra": 1}, key=key
            )[0], 422)
            self.assertEqual(app.get(f"/v1/tickets/{uuid4()}")[0], 404)
            status, new = app.post(message, key)
            self.assertEqual(status, 202)
            self.assertEqual(new["status"], "queued")
            self.assertEqual(new["route_version"], "candidate-v2")
            self.assertEqual(app.enqueued(message, key), new["id"])
            self.assertEqual(app.post("A different billing message.", key)[0], 409)
            worker_output = app.worker()
            ticket = app.ticket(new["id"])
            self.assertEqual(ticket["status"], "done")
            self.assertEqual(ticket["result"], {
                "category": "billing", "priority": "normal", "provider": "primary",
            })
            self.assertEqual(app.enqueued(message, key), new["id"])
            trace_status, trace = app.get(f"/v1/tickets/{new['id']}/events")
            self.assertEqual(trace_status, 200)
            self.assertEqual(trace["events"][0]["kind"], "queued")
            self.assertEqual(trace["events"][-1]["kind"], "done")
            self.assertEqual({e["route_version"] for e in trace["events"]}, {"candidate-v2"})
            metrics_status, metrics = app.get("/metrics")
            self.assertEqual(metrics_status, 200)
            self.assertEqual(metrics["tickets"]["done"], 1)
            surfaced = json.dumps([ticket, trace, metrics]) + worker_output + app.logs()
            self.assertNotIn(message, surfaced)
            self.assertNotIn("SECRET-FIXTURE-61", surfaced)
            self.assertNotIn(key, surfaced)
            with sqlite3.connect(app.db_path) as db:
                self.assertIsNone(db.execute(
                    "SELECT text FROM tickets WHERE id=?", (new["id"],)
                ).fetchone()[0])

    def test_malformed_primary_falls_back_and_records_why(self):
        with RelayProcess("flaky", RELAY_ROUTE_VERSION="candidate-v2") as app:
            identifier = app.enqueued("Chiedo un rimborso per questa fattura.", "fallback")
            app.worker()
            ticket = app.ticket(identifier)
            self.assertEqual(ticket["status"], "done")
            self.assertEqual(ticket["attempts"], 1)
            self.assertEqual(ticket["result"]["category"], "billing")
            self.assertEqual(ticket["result"]["provider"], "fallback")
            _, trace = app.get(f"/v1/tickets/{identifier}/events")
            self.assertTrue(any(
                event["kind"] == "provider_error" and event["reason"] == "invalid_output"
                and event["provider"] == "primary" for event in trace["events"]
            ))

    def test_outage_retries_then_enters_review(self):
        with RelayProcess(
            "outage", RELAY_TIMEOUT_SECONDS="0.02", RELAY_RETRY_BASE_SECONDS="0.01",
            RELAY_MAX_ATTEMPTS="2",
        ) as app:
            identifier = app.enqueued("Refund requested.", "outage")
            app.worker()
            self.assertEqual(app.ticket(identifier)["status"], "queued")
            time.sleep(0.03)
            app.worker()
            ticket = app.ticket(identifier)
            self.assertEqual((ticket["status"], ticket["attempts"]), ("needs_review", 2))
            self.assertIsNone(ticket["result"])
            self.assertEqual(ticket["reason"], "providers_unavailable")
            _, trace = app.get(f"/v1/tickets/{identifier}/events")
            kinds = [event["kind"] for event in trace["events"]]
            self.assertEqual(kinds.count("retry_scheduled"), 1)
            self.assertEqual(kinds.count("claimed"), 2)
            self.assertEqual(kinds[-1], "needs_review")
            app.worker()
            self.assertEqual(app.ticket(identifier)["attempts"], 2)

    def test_two_intents_are_not_guessed(self):
        with RelayProcess("normal") as app:
            identifier = app.enqueued("Resolve my invoice and separately reset my password.", "review")
            app.worker()
            ticket = app.ticket(identifier)
            self.assertEqual(ticket["status"], "needs_review")
            self.assertIsNone(ticket["result"])
            self.assertEqual(ticket["reason"], "ambiguous_or_no_signal")
