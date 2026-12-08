# Local prompt comparison

Does a more explicit multilingual triage prompt improve routing on a small local model? **Not in this experiment.** Both prompts produced valid JSON but returned a null decision for every ticket: they caught all three expected reviews and failed to route all 27 actionable tickets. Neither is ready to act as the primary route.

| Metric (30 synthetic tickets) | Baseline | Explicit rubric |
| --- | ---: | ---: |
| Valid schema | 30/30 | 30/30 |
| Exact category + priority or correct review | 3/30 | 3/30 |
| Actionable tickets correctly routed | 0/27 | 0/27 |
| Routed to human review with no fallback | 30/30 | 30/30 |
| Warm HTTP latency p50 / p95 | 332 / 1031 ms | 216 / 386 ms |

A duplicate charge (`en-b01`) should route to billing, but both returned null. A ticket asking for both a refund and a password reset (`en-r02`) correctly got null. See the [per-ticket report](local_prompt_results.json).
A fresh server run reproduced all 60 decisions and schema-validation outcomes. A separate exact-copy diagnostic produced a non-null billing decision under the same schema; the schema did not force abstention. That control is not included in the score.

Same pre-existing English/Italian/Spanish corpus, Qwen2.5 0.5B Instruct Q4_K_M (~491 MB decimal), temperature 0, seed 42, 128 generated tokens max, alternating prompt order. Output was constrained to the same JSON Schema and validated with the application's Pydantic contract. Timing includes local HTTP and inference, excludes server startup and a warm-up request, and is only descriptive (one small run, shared CPU and prefix caching). This is a primary-only experiment, not the [synthetic release gate](README.md) or a test of the worker's Ollama adapter.

## Reproduce

Install the repository's pinned Python requirements. Use [llama.cpp b7353](https://github.com/ggml-org/llama.cpp/releases/tag/b7353) and [the pinned Qwen GGUF](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf). Verify the file SHA-256 against the command below. Start the server on loopback only:

```sh
llama-server -m qwen2.5-0.5b-instruct-q4_k_m.gguf \
  --alias qwen2.5-0.5b-instruct-q4_k_m --host 127.0.0.1 --port 8080 \
  -c 2048 -np 1 -t 4 -ngl 0 --no-webui
```

From the repo root, after the server is ready:

```sh
python -m evaluation.local_prompts \
  --model qwen2.5-0.5b-instruct-q4_k_m \
  --model-sha256 74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db \
  --runtime 'llama.cpp b7353; CPU; 4 threads; ctx=2048; 1 slot' \
  --output /tmp/relay-local-prompts.json
```
