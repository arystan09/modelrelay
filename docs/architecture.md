# Architecture and limits

## Request path

1. The API accepts a bounded ticket and an `Idempotency-Key`. A repeat with the same payload resolves to the same ticket ID. Reusing the key for a different payload is a conflict.
2. The API pins the route version at admission and writes to SQLite. The API and a separate worker share the same local volume.
3. The worker claims a job with an expiring lease. Finishing a job requires the current lease token; a previous worker cannot overwrite the result of a newer claim. This is at-least-once execution, not exactly-once provider calls.
4. Provider output is validated before use. The worker tries a fallback on failure; bounded retries prevent indefinite retries. An ambiguous ticket or a ticket that exhausts recovery goes to `needs_review`; the system does not reply to customers or apply any business change.
5. The status, events and metrics endpoints expose what happened. Event records omit the ticket body. SQLite stores plaintext while work is pending and clears it on a terminal result; do not treat that as secure deletion or use real personal data.

## Route control

`stable-v1` is the default. `candidate-v2` adds Italian routing vocabulary. The default adapters are deterministic and do not call a live model. Worker settings are read on start:

| Configuration | Purpose |
| --- | --- |
| `RELAY_DB` | Shared database file; defaults to `var/relay.sqlite3` outside Compose |
| `RELAY_HOST`, `RELAY_PORT` | Native API bind; defaults to `127.0.0.1:8000` |
| `RELAY_ROUTE_VERSION` | Initial route before a local promotion or rollback |
| `RELAY_SCENARIO` | `normal` deterministic providers; `flaky` invalid primary output; `outage` unavailable providers |
| `RELAY_TIMEOUT_SECONDS`, `RELAY_LEASE_SECONDS`, `RELAY_MAX_ATTEMPTS` | Time and recovery bounds |
| `RELAY_PUBLISHED_PORT` | Host-only Compose port; defaults to `8000` |

The gate compares a fixed synthetic corpus using the same API/worker entry points and emits a decision with corpus SHA-256. A local promotion only accepts a passing report that matches a fresh replay from the current checkout. The running instance replays its bundled evaluator on an isolated temporary database. The wrapper only forwards the report to that instance. Route configuration is stored in the shared SQLite database and takes effect at admission without restarting the API. `python -m relay active-route` shows the current route; existing tickets retain the route they already had at admission. This is not a signed cloud deployment artifact or a remote approval system.

## Operations

Start the stack with Docker Compose on one host. Use `GET /healthz` for liveness, `GET /v1/tickets/{id}/events` for a ticket's trace, and `GET /metrics` for aggregate counters. Run the synthetic demo to check worker progress, not just HTTP liveness. After verifying no needed tickets are in the volume, `docker compose down -v` removes local state.

GitHub Actions runs tests and the release gate, builds the container, exercises the candidate and then stable over Compose, and attaches gate reports. Tagged runs also package the tested image as a downloadable artifact; there is no registry push or hosted deployment.

## Optional local inference

The default provider does not contact a model. An already-installed local Ollama model can be exercised on the host by starting the worker with `RELAY_SCENARIO=normal`, `RELAY_OLLAMA_MODEL=<installed-model>`, `RELAY_TIMEOUT_SECONDS=15` and `RELAY_LEASE_SECONDS=45`. It connects to host loopback only; do not set this option in the default Compose stack. Model installation and live model quality are outside the benchmark. Do not send customer data.

## Before a real deployment

SQLite is for one host and is not a distributed queue. A shared production service would need authentication and tenant isolation, payload encryption and retention rules, verified backup/restore, rate limits, delivery monitoring and real provider timeouts/quotas. Production model evaluation needs representative, reviewed data and a real holdout, external provider measurements and explicit release approval. In-memory telemetry is not a replacement for a monitored metrics pipeline.
