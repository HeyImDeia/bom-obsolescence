"""Shared Qwen transport tests; every response is an offline fake."""
import json
import os
import unittest
from unittest import mock

from bom_scaffold.clients.model_client import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    DecisionModelClient,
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


class DecisionModelClientTests(unittest.TestCase):
    QUESTIONS = {"category": {"type": "choice", "instructions": "Which?", "criteria": {"a": None, "b": None}}}

    def test_environment_settings_are_independent_of_qwen(self):
        settings = {"NIMBLE_BASE_URL": "https://decisions.example/", "NIMBLE_MODEL": "nimble-test",
                    "NIMBLE_TIMEOUT_SECONDS": "9.5", "VLLM_MODEL": "qwen-test"}
        with mock.patch.dict(os.environ, settings, clear=True), \
                mock.patch("bom_scaffold.clients.model_client.load_environment"):
            client = DecisionModelClient.from_environment()
        self.assertEqual((client.base_url, client.model, client.timeout_seconds),
                         ("https://decisions.example", "nimble-test", 9.5))

    def test_missing_settings_use_defaults_and_invalid_settings_are_safe_errors(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("bom_scaffold.clients.model_client.load_environment"):
            self.assertEqual(DecisionModelClient.from_environment(), DecisionModelClient())
        for settings in ({"NIMBLE_TIMEOUT_SECONDS": "later"}, {"NIMBLE_TIMEOUT_SECONDS": "0"},
                         {"NIMBLE_TIMEOUT_SECONDS": "nan"}, {"NIMBLE_BASE_URL": "http://10.0.0.5:11434"}):
            with self.subTest(settings=settings), mock.patch.dict(os.environ, settings, clear=True), \
                    mock.patch("bom_scaffold.clients.model_client.load_environment"):
                with self.assertRaises(ModelClientError) as caught:
                    DecisionModelClient.from_environment()
                self.assertEqual(caught.exception.code, "model_configuration_invalid")

    def call(self, payload):
        opener = _Opener(payload)
        with mock.patch("bom_scaffold.clients.model_client.build_opener", return_value=opener):
            try:
                return DecisionModelClient()({"text": "notice"}, self.QUESTIONS), opener
            except ModelClientError as error:
                return error.code, opener

    def test_one_request_returns_the_answers_by_question_name(self):
        answer = {"type": "choice", "choice": "a", "probabilities": {"a": 0.9, "b": 0.1}, "confidence": 0.5}
        answers, opener = self.call({"model": "nimble", "answers": {"category": answer}, "usage": {}})
        self.assertEqual(answers, {"category": answer})
        request, timeout = opener.calls[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/v1/systemone")
        self.assertEqual(json.loads(request.data), {"model": "nimble", "state": {"text": "notice"},
                                                    "questions": self.QUESTIONS, "keep_alive": "30m"})
        self.assertEqual(timeout, 60.0)

    def test_qwen_client_keeps_its_own_default_timeout(self):
        self.assertEqual(OpenAICompatibleClient().timeout_seconds, 120.0)
        self.assertEqual(DEFAULT_TIMEOUT_SECONDS, 120.0)

    def test_a_longer_timeout_for_the_first_load_is_passed_through(self):
        opener = _Opener({"answers": {"category": {"type": "choice", "choice": "a"}}})
        with mock.patch("bom_scaffold.clients.model_client.build_opener", return_value=opener):
            DecisionModelClient(timeout_seconds=600)({"text": "notice"}, self.QUESTIONS)
        self.assertEqual(opener.calls[0][1], 600)

    def test_extra_request_fields_are_sent_but_cannot_replace_the_request(self):
        opener = _Opener({"answers": {"category": {"type": "choice", "choice": "a"}}})
        extra = {"options": {"num_ctx": 8192}, "state": "replaced"}
        with mock.patch("bom_scaffold.clients.model_client.build_opener", return_value=opener):
            DecisionModelClient(extra_body=extra)({"text": "notice"}, self.QUESTIONS)
        self.assertEqual(json.loads(opener.calls[0][0].data), {
            "model": "nimble", "state": {"text": "notice"}, "questions": self.QUESTIONS, "keep_alive": "30m",
            "options": {"num_ctx": 8192}})

    def test_missing_or_extra_answers_are_an_invalid_response(self):
        for payload in ({"answers": {}}, {"answers": {"category": {}, "other": {}}}, {"answers": []}, {}):
            self.assertEqual(self.call(payload)[0], "model_response_invalid", payload)
        self.assertEqual(self.call(TimeoutError())[0], "model_timeout")

    def test_only_loopback_or_https_endpoints(self):
        DecisionModelClient("https://decisions.example")
        for url in ("http://10.0.0.5:11434", "http://user@127.0.0.1:11434", "ftp://127.0.0.1"):
            with self.assertRaises(ValueError):
                DecisionModelClient(url)


if __name__ == "__main__":
    unittest.main()
