"""Keep metric denominators and gate invariants stable."""

import unittest

from evaluation.run import decision, load_corpus, rate, score


class ReleaseGateTest(unittest.TestCase):
    def test_corpus_hash_and_labelled_cases(self):
        records, digest = load_corpus()
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertGreaterEqual(len(records), 25)
        self.assertEqual({r["lang"] for r in records}, {"en", "it", "es"})

    def test_empty_denominator_is_not_fabricated_zero_accuracy(self):
        self.assertIsNone(rate(0, 0)["value"])

    def test_outage_not_mistaken_for_safe_release(self):
        records, _ = load_corpus()
        healthy = {r["id"]: (
            {"status": "needs_review"} if r.get("review") else {
                "status": "done", "result": {
                    "category": r["category"], "priority": r["priority"], "provider": "primary",
                }
            }
        ) for r in records}
        outage = {r["id"]: {"status": "needs_review"} for r in records}
        healthy_score, outage_score = score(records, healthy), score(records, outage)
        self.assertTrue(decision(healthy_score, healthy_score)[0])
        self.assertFalse(decision(healthy_score, outage_score)[0])
        self.assertEqual(outage_score["review_recall"]["value"], 1.0)
        self.assertIsNone(outage_score["accuracy_when_auto_resolved"]["value"])

    def test_candidate_cannot_increase_false_auto_resolutions(self):
        cases = [
            {"id": "ok", "lang": "en", "category": "access", "priority": "normal"},
            {"id": "review", "lang": "en", "review": True},
        ]
        done = {"status": "done", "result": {
            "category": "access", "priority": "normal", "provider": "primary",
        }}
        baseline = score(cases, {"ok": done, "review": {"status": "needs_review"}})
        candidate = score(cases, {"ok": done, "review": done})
        passed, reasons = decision(baseline, candidate)
        self.assertFalse(passed)
        self.assertTrue(any("review cases" in reason for reason in reasons))
