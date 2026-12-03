"""Replay a frozen corpus across two routes without network providers."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import tempfile
from subprocess import TimeoutExpired
import time

from evaluation.harness import ROOT, RelayProcess, TERMINAL

CORPUS = ROOT / "evaluation" / "cases.json"
BASELINE = "stable-v1"
CANDIDATE = "candidate-v2"
MAX_COVERAGE_DROP = 0.10
MAX_CORRECT_DROP = 0.05
MIN_COVERAGE = 0.70
CATEGORIES = {"billing", "access", "technical", "general"}
PRIORITIES = {"normal", "urgent"}
REPLAY_SETTINGS = {
    "RELAY_RETRY_BASE_SECONDS": "0.01",
    "RELAY_MAX_ATTEMPTS": "2",
    "RELAY_TIMEOUT_SECONDS": "0.02",
}


def load_corpus():
    data = CORPUS.read_bytes()
    records = json.loads(data)
    if not isinstance(records, list) or not records:
        raise ValueError("Corpus must be a non-empty JSON list.")
    keys: set[str] = set()
    for record in records:
        key = record["id"]
        if not isinstance(key, str) or not key or key in keys:
            raise ValueError(f"Duplicate or invalid case ID {key!r}.")
        keys.add(key)
        if not record["text"].strip() or not record["lang"].strip():
            raise ValueError(f"Blank text or language in {key}.")
        if record.get("review") is True:
            if "category" in record or "priority" in record:
                raise ValueError(f"Multiple gold outcomes in {key}.")
        elif record["category"] not in CATEGORIES or record["priority"] not in PRIORITIES:
            raise ValueError(f"Unknown category/priority in {key}.")
    if len({r.get("review") is True for r in records}) != 2:
        raise ValueError("Corpus needs both labelled and review cases.")
    return records, hashlib.sha256(data).hexdigest()


def replay(records, route, scenario):
    with RelayProcess(
        scenario, RELAY_ROUTE_VERSION=route, **REPLAY_SETTINGS,
    ) as relay:
        ids = {c["id"]: relay.enqueued(c["text"], c["id"]) for c in records}
        worker = relay.worker(once=False)
        try:
            for _ in range(300):
                if worker.poll() is not None:
                    output = (relay.base_path / "worker.log").read_text(errors="replace")
                    raise RuntimeError(f"Worker exited during replay: {output}")
                outcomes = {key: relay.ticket(ticket_id) for key, ticket_id in ids.items()}
                if all(t["status"] in TERMINAL for t in outcomes.values()):
                    break
                time.sleep(0.1)
            else:
                waiting = [k for k, t in outcomes.items() if t["status"] not in TERMINAL]
                raise RuntimeError(f"Replay timeout; non-terminal cases: {waiting}")
            status, metrics = relay.get("/metrics")
            if status != 200:
                raise RuntimeError(f"Metrics fetch failed ({status}).")
        finally:
            if worker.poll() is None:
                worker.terminate()
            try:
                worker.communicate(timeout=5)
            except TimeoutExpired:
                worker.kill()
                worker.communicate(timeout=5)

    for key, ticket in outcomes.items():
        if ticket.get("route_version") != route:
            raise ValueError(f"Wrong or missing persisted policy version for {key}.")

    return {**score(records, outcomes), "runtime_events": metrics["events"]}


def rate(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": round(numerator / denominator, 6) if denominator else None}


def score(records, outcomes):
    cases = []
    providers = Counter()
    resolved_labelled = correct = reviewed_gold = false_auto = exact = 0
    labelled = sum(c.get("review") is not True for c in records)
    for c in records:
        o = outcomes[c["id"]]
        result = o.get("result") or {}
        review_gold = c.get("review") is True
        done = o["status"] == "done"
        matched = o["status"] == "needs_review" if review_gold else (
            done and result.get("category") == c["category"]
            and result.get("priority") == c["priority"]
        )
        exact += matched
        if done:
            provider = result["provider"]
            providers[provider] += 1
        if review_gold:
            false_auto += done
            reviewed_gold += not done
        else:
            resolved_labelled += done
            correct += matched
        cases.append({
            "id": c["id"], "language": c["lang"],
            "status": o["status"], "category": result.get("category"),
            "priority": result.get("priority"), "provider": result.get("provider"),
            "matches_annotation": matched,
        })
    languages = {}
    for language in sorted({c["lang"] for c in records}):
        section = [c for c in cases if c["language"] == language]
        languages[language] = rate(sum(c["matches_annotation"] for c in section), len(section))
    return {
        "cases": cases,
        "exact_disposition_by_language": languages,
        "providers": dict(sorted(providers.items())),
        "exact_disposition": rate(exact, len(records)),
        "labelled_coverage": rate(resolved_labelled, labelled),
        "correct_on_labelled": rate(correct, labelled),
        "accuracy_when_auto_resolved": rate(correct, resolved_labelled),
        "review_recall": rate(reviewed_gold, len(records) - labelled),
        "false_auto_resolution": rate(false_auto, len(records) - labelled),
    }


def decision(baseline, candidate):
    reasons = []
    base_coverage = baseline["labelled_coverage"]["value"]
    new_coverage = candidate["labelled_coverage"]["value"]
    base_correct = baseline["correct_on_labelled"]["value"]
    new_correct = candidate["correct_on_labelled"]["value"]
    if base_coverage < MIN_COVERAGE:
        reasons.append(f"Baseline coverage below {MIN_COVERAGE:.0%}.")
    if new_coverage < MIN_COVERAGE:
        reasons.append(f"Candidate coverage below {MIN_COVERAGE:.0%}.")
    if new_coverage + MAX_COVERAGE_DROP < base_coverage - 1e-9:
        reasons.append(f"Candidate coverage fell more than {MAX_COVERAGE_DROP * 100:.0f} percentage points.")
    if new_correct + MAX_CORRECT_DROP < base_correct - 1e-9:
        reasons.append(f"Candidate labelled correctness fell more than {MAX_CORRECT_DROP * 100:.0f} percentage points.")
    if candidate["false_auto_resolution"]["numerator"] > 0:
        reasons.append("Candidate routed labelled review cases automatically.")
    return not reasons, reasons


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-scenario", choices=("normal", "flaky", "outage"),
                        default="flaky")
    parser.add_argument("--require-pass", action="store_true", help="Exit 1 if blocked.")
    parser.add_argument("--output", type=Path, help="Also save the JSON report here.")
    args = parser.parse_args(argv)
    records, digest = load_corpus()
    baseline = replay(records, BASELINE, "normal")
    candidate = replay(records, CANDIDATE, args.candidate_scenario)
    passed, reasons = decision(baseline, candidate)
    paired = Counter()
    for before, after in zip(baseline["cases"], candidate["cases"], strict=True):
        assert before["id"] == after["id"]
        direction = ("both_correct" if after["matches_annotation"] else "regressed") if (
            before["matches_annotation"]) else (
            "improved" if after["matches_annotation"] else "both_incorrect")
        paired[direction] += 1
    if args.candidate_scenario == "flaky" and not candidate["providers"].get("fallback"):
        reasons.append("Flaky replay did not demonstrate any verified fallback work.")
        passed = False
    report = {
        "schema_version": 1,
        "scope": "synthetic fixtures; deterministic simulated providers; no live model quality",
        "corpus_path": str(CORPUS.relative_to(ROOT)),
        "corpus_sha256": digest,
        "baseline_route": BASELINE,
        "baseline_scenario": "normal",
        "candidate_route": CANDIDATE,
        "candidate_scenario": args.candidate_scenario,
        "passed": passed,
        "matched_pair_counts": {
            direction: paired[direction]
            for direction in ("both_correct", "regressed", "improved", "both_incorrect")
        },
        "replay_environment": REPLAY_SETTINGS,
        "reasons": reasons,
        "policy": {
            "min_labelled_coverage": MIN_COVERAGE,
            "max_labelled_coverage_drop": MAX_COVERAGE_DROP,
            "max_labelled_correctness_drop": MAX_CORRECT_DROP,
            "max_false_auto_resolution_cases": 0,
        },
        "baseline": baseline,
        "candidate": candidate,
    }
    output = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=args.output.parent, delete=False,
        ) as f:
            f.write(output)
            path = Path(f.name)
        path.replace(args.output)
    print(output, end="")
    return int(args.require_pass and not passed)


if __name__ == "__main__":
    raise SystemExit(main())
