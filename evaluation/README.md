# Replay and release decision

Run from the repository root with the app dependencies installed:

```sh
python -m evaluation.run --candidate-scenario flaky --require-pass --output /tmp/relay-pass.json
python -m evaluation.run --candidate-scenario outage --output /tmp/relay-block.json
```

Each command launches the actual HTTP API and worker in two isolated temporary
databases. The baseline uses `stable-v1` with a healthy primary. The candidate
uses `candidate-v2` and either a malformed primary (`flaky`) or an unavailable
primary and fallback (`outage`). Both replays use the same inputs and don't
make live inference requests. `--require-pass` exits 1 on a blocked result.
Without that switch, a successfully executed blocked evaluation still exits 0.

The report records the input SHA-256, routes, scenario, case-level outcomes,
paired changes, aggregate trace events and metric denominators. A release must
retain at least 70% coverage on the categorized cases, cannot drop coverage
by more than 10 percentage points or correctness by more than five, and must
not auto-route any annotated review case. A flaky replay must show that the
fallback resolved at least one case.

## Reference run

Synthetic corpus: 30 manually authored tickets (21 English, six Italian, three
Spanish). There are 27 categorized cases and three annotated for review.
Corpus SHA-256: `6cf0b99a05624856c8d6e15d996d2bf2a5fc552fb3480b4cb8c1c580abd50a44`.

| Route and scenario | Exact disposition | Correct on categorized | Reviewed when annotated | Trace outcome |
| --- | ---: | ---: | ---: | --- |
| Stable, healthy | 23/30 | 20/27 | 3/3 | 20 primary completions |
| Candidate, malformed primary | 26/30 | 23/27 | 3/3 | 30 primary errors; 23 fallback completions |
| Candidate, provider outage | 3/30 | 0/27 | 3/3 | 30 retries; all 30 sent to review |

Exact disposition requires both category and priority on a categorized ticket,
or a review outcome on a review ticket. In the flaky replay, three Italian cases
moved from review to correct automatic routing; no previously correct case
regressed. Four categorized cases still went to review. The outage is blocked
despite preserving annotated review behavior, because it loses all useful
automatic coverage.

These are deliberately small, development-time fixtures, not a held-out
support dataset. The candidate has a larger rule vocabulary and the simulated
providers share a similar decision policy. The outcome demonstrates a paired
quality gate and failure handling, not multilingual production performance,
live model quality, latency, throughput, or cost.

## Local model experiment

The separate [paired prompt comparison](local_prompts.md) uses real local inference, the same synthetic tickets, and no fallback. It does not affect release decisions.
