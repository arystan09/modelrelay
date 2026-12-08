# ModelRelay

A support-triage API and worker that keep processing tickets when a model route misbehaves. It deduplicates submissions, validates provider output, falls back on failures, and sends unresolved tickets to human review. A release gate compares a candidate with the stable route before new tickets can use it.

## Release walkthrough

Here's what happens when two candidates go through the same gate. Each route below is verified by submitting a new ticket to the running API.

```text
Start: new tickets use stable-v1
Outage blocked: new tickets still use stable-v1
Candidate passed: 3 improved, 0 regressed across 30 synthetic cases
Promoted: new tickets use candidate-v2
Rolled back: new tickets use stable-v1
```

Reproduce this on a **clean local demo stack** with the pinned Python dependencies installed. No keys or paid services:

```sh
docker compose up --build --wait
python scripts/walkthrough.py --compose
docker compose down
```

The example uses deterministic providers and synthetic tickets, not a live model benchmark. See the [CI run for v0.1.0](https://github.com/arystan09/modelrelay/actions/runs/47189049353) for the original Docker checks and release-gate evidence.

## Try it locally

Requires Docker Compose and Python 3 for the client. No API key, account, or cloud service is needed.

```sh
docker compose up --build --wait
python scripts/demo.py
docker compose down
```

The demo submits two synthetic tickets, retries each with the same idempotency key and prints the final routing decisions and events. API documentation: [localhost:8000/docs](http://127.0.0.1:8000/docs). The demo binds to loopback; the named volume persists after stopping. Use synthetic input only.

Without Docker, install `requirements.txt` in a Python 3.12 virtual environment. Run `python -m relay api` and `python -m relay worker` from the same directory in separate terminals, then run the same demo.

## Check a release

With the dependencies installed locally:

```sh
python -m unittest discover -s tests -v
python -m evaluation.run --candidate-scenario flaky --require-pass --output gate.json
docker compose up --build --wait
python scripts/release.py promote --compose --report gate.json
python scripts/demo.py --route candidate-v2
```

Promotion re-runs the gate and changes the active route on the running instance. Roll back with `python scripts/release.py rollback --compose`. Omit `--compose` when running the API and worker on the host. A route change applies only to new tickets. Use `--candidate-scenario outage` to see a blocked candidate. The fixtures and providers are synthetic; results measure this routing and release workflow, not live LLM quality, token cost, or production performance.

[Local model evaluation](evaluation/local_prompts.md): two prompts, one real 0.5B model, 30 synthetic tickets, no fallback. Both abstained on all 30.

[Architecture and limits](docs/architecture.md) · [Why this project](docs/market.md)
