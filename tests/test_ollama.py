"""Exercise the local Ollama adapter without a running model or network."""

import json
import unittest

import httpx

from relay.models import Settings
from relay.providers import ollama_primary, route


class OllamaTest(unittest.IsolatedAsyncioTestCase):
    async def test_structured_loopback_inference(self):
        def simulate(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:11434/api/chat")
            self.assertEqual(request.method, "POST")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "test-model")
            self.assertFalse(body["stream"])
            self.assertIn("decision", body["format"]["properties"])
            self.assertIn("Italian", body["messages"][0]["content"])
            self.assertEqual(body["messages"][1], {"role": "user", "content": "Una fattura"})
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "decision": {"category": "billing", "priority": "normal"},
            })}})
        provider = ollama_primary("test-model", transport=httpx.MockTransport(simulate))
        result, winner, events, transient = await route(
            "Una fattura", Settings(), "candidate-v2", primary=provider,
        )
        self.assertEqual((result.category, winner, transient), ("billing", "primary", False))
        self.assertEqual([event.kind for event in events], ["provider_ok"])

    async def test_invalid_output_and_redirect_both_fall_back_locally(self):
        for response, reason in [
            (httpx.Response(200, json={"message": {"content": "{malformed"}}), "invalid_output"),
            (httpx.Response(307, headers={"Location": "https://example.invalid/"}), "unavailable"),
        ]:
            with self.subTest(reason=reason):
                calls = []
                def simulate(request):
                    calls.append(str(request.url))
                    return response
                provider = ollama_primary("test-model", transport=httpx.MockTransport(simulate))
                result, winner, events, _ = await route(
                    "Invoice refund", Settings(), "stable-v1", primary=provider,
                )
                self.assertEqual(calls, ["http://127.0.0.1:11434/api/chat"])
                self.assertEqual((result.category, winner), ("billing", "fallback"))
                self.assertEqual((events[0].kind, events[0].reason), ("provider_error", reason))
