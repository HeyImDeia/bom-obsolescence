"""Shared Qwen transport tests; every response is an offline fake."""
import json
import os
import unittest
from unittest import mock

from bom_scaffold.clients.model_client import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    ModelClientError,
    OpenAICompatibleClient,
)
from bom_scaffold.alternatives.model import VLLMClient


class _Response:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def read(self, limit=-1):
        return self.payload if limit < 0 else self.payload[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _Opener:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if isinstance(self.payload, Exception):
            raise self.payload
        return _Response(self.payload)


class ModelClientTests(unittest.TestCase):
    def test_both_role_names_resolve_to_the_one_client(self):
        self.assertIs(VLLMClient, OpenAICompatibleClient)

    def test_raw_call_flattens_vllm_options_and_keeps_auth_private(self):
        opener = _Opener({"choices": []})
        client = OpenAICompatibleClient(
            "http://127.0.0.1:8000/v1",
            model="qwen-test",
            api_key="PRIVATE",
            timeout_seconds=12,
        )

        with mock.patch("bom_scaffold.clients.model_client.build_opener", return_value=opener):
            result = client({
                "messages": [{"role": "user", "content": "hello"}],
                "extra_body": {"top_k": 20},
            })

        request, timeout = opener.calls[0]
        body = json.loads(request.data)
        self.assertEqual(result, {"choices": []})
        self.assertEqual(request.full_url, "http://127.0.0.1:8000/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer PRIVATE")
        self.assertEqual(timeout, 12)
        self.assertEqual(body["model"], "qwen-test")
        self.assertEqual(body["top_k"], 20)
        self.assertNotIn("extra_body", body)
        self.assertNotIn("PRIVATE", repr(client))

    def test_structured_call_uses_the_same_transport_and_decodes_json(self):
        opener = _Opener({
            "choices": [{
                "finish_reason": "stop",
                "message": {"content": '<think>hidden</think>\n{"answer": "ok"}'},
            }]
        })
        client = OpenAICompatibleClient(model="qwen-test")

        with mock.patch("bom_scaffold.clients.model_client.build_opener", return_value=opener):
            result = client.complete_json(
                [{"role": "user", "content": "answer"}],
                schema={"type": "object"},
                schema_name="answer",
                max_tokens=50,
            )

        body = json.loads(opener.calls[0][0].data)
        self.assertEqual(result, {"answer": "ok"})
        self.assertEqual(body["response_format"]["json_schema"]["name"], "answer")
        self.assertEqual(body["max_tokens"], 50)
        self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])

    def test_one_environment_contract_configures_every_call_style(self):
        configured = {
            "VLLM_BASE_URL": "https://model.example/v1",
            "VLLM_MODEL": "qwen-configured",
            "VLLM_API_KEY": "secret",
            "VLLM_TIMEOUT_SECONDS": "9.5",
        }
        with mock.patch.dict(os.environ, configured, clear=True), mock.patch(
            "bom_scaffold.clients.model_client.load_environment"
        ):
            client = OpenAICompatibleClient.from_environment()

        self.assertEqual(client.base_url, "https://model.example/v1")
        self.assertEqual(client.model, "qwen-configured")
        self.assertEqual(client.timeout_seconds, 9.5)
        self.assertNotIn("secret", repr(client))

    def test_defaults_are_shared_and_bad_timeout_has_a_stable_error(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "bom_scaffold.clients.model_client.load_environment"
        ):
            client = OpenAICompatibleClient.from_environment()
        self.assertEqual(
            (client.base_url, client.model, client.timeout_seconds),
            (DEFAULT_BASE_URL, DEFAULT_MODEL, DEFAULT_TIMEOUT_SECONDS),
        )

        with mock.patch.dict(os.environ, {"VLLM_TIMEOUT_SECONDS": "later"}, clear=True), mock.patch(
            "bom_scaffold.clients.model_client.load_environment"
        ):
            with self.assertRaises(ModelClientError) as caught:
                OpenAICompatibleClient.from_environment()
        self.assertEqual(caught.exception.code, "model_configuration_invalid")


if __name__ == "__main__":
    unittest.main()
