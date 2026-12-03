"""End-to-end check of the supported release and rollback commands."""

import json
import subprocess
import sys
import unittest

from evaluation.harness import ROOT, RelayProcess


class PromotionTest(unittest.TestCase):
    def test_promote_reverify_rollback_and_keep_the_jobs_original_route(self):
        def command(app, *args):
            return subprocess.run(
                [sys.executable, "-m", *args], env=app.env, cwd=ROOT,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
            )

        with RelayProcess("normal", RELAY_ROUTE_VERSION="stable-v1") as app:
            report = app.base_path / "report.json"
            original = app.enqueued("Invoice refund", "before")
            gate = command(app, "evaluation.run", "--require-pass", "--output", str(report))
            self.assertEqual(gate.returncode, 0, gate.stdout)

            modified = json.loads(report.read_bytes())
            modified["corpus_sha256"] = "0" * 64
            forged = app.base_path / "forged.json"
            forged.write_text(json.dumps(modified), encoding="utf-8")
            bad = command(app, "scripts.release", "promote", "--report", str(forged))
            self.assertNotEqual(bad.returncode, 0, bad.stdout)
            self.assertEqual(app.ticket(app.enqueued("Login issue", "rejected"))["route_version"],
                             "stable-v1")

            promote = command(app, "scripts.release", "promote", "--report", str(report))
            self.assertEqual(promote.returncode, 0, promote.stdout)
            candidate = app.enqueued("Una fattura", "candidate")
            self.assertEqual(app.ticket(candidate)["route_version"], "candidate-v2")
            self.assertEqual(app.enqueued("Invoice refund", "before"), original)
            self.assertEqual(app.ticket(original)["route_version"], "stable-v1")

            rollback = command(app, "scripts.release", "rollback")
            self.assertEqual(rollback.returncode, 0, rollback.stdout)
            self.assertEqual(app.ticket(app.enqueued("Please refund", "after"))["route_version"],
                             "stable-v1")
            self.assertEqual(app.ticket(candidate)["route_version"], "candidate-v2")
