# Why ModelRelay

A common requirement in this small European role sample is operating LLM systems after the prototype works: version a change, prove it with evaluation, observe failures, and recover without losing work. This is a qualitative sample, not a hiring-frequency estimate. Listings checked 3 December 2026.

| Source | Explicit signal | What ModelRelay demonstrates |
| --- | --- | --- |
| [TextYess, AI engineering](https://jobs.ashbyhq.com/textyess/d69a6429-67e9-4168-9970-75d4891df62a) | Golden-set harness and conversation tracing | Labelled synthetic cases and ticket event history |
| [bunch, Berlin](https://jobs.ashbyhq.com/bunch/dd2bc557-fe33-48a6-9bee-f63d0801a51d) | Versioned rollout, provider fallback, and operational telemetry | Route pinned at admission, fallback, metrics, and rollback |
| [Cortea, Berlin](https://jobs.ashbyhq.com/cortea/5ce1640d-2e8a-4c5e-a34c-3d434f54cbec) | Evaluation and observability for production agents | CI checks both quality preservation and provider failure behaviour |
| [Mistral AI](https://jobs.ashbyhq.com/mistral.ai/5e6f3efd-36a5-48ab-8643-843edaeee578) | Comparative evaluation of systems | Reproducible stable-vs-candidate report on the same fixtures |

ModelRelay deliberately does not implement document retrieval, chat, or an approval engine for tools. The portfolio already contains examples of those. It focuses instead on getting a controlled service change through tests, promotion, and rollback. A local deterministic provider keeps that demo reproducible and free; it is not evidence that a commercial LLM works better on real customers.
