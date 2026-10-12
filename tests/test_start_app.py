"""Offline checks for the two independent model endpoints used by the setup helper."""
import json
import unittest
from unittest import mock

from bom_scaffold.clients.model_client import DecisionModelClient
from scripts import start_app


class ModelSetupTests(unittest.TestCase):
    def tags(self, payload, model="nimble"):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        with mock.patch("scripts.start_app.urlopen", return_value=response) as opened:
            result = start_app.nimble_status(DecisionModelClient(model=model))
        self.assertEqual(opened.call_args.args[0].full_url, "http://127.0.0.1:11434/api/tags")
        return result

    def test_ollama_latest_tag_matches_the_unqualified_model_name(self):
        self.assertTrue(self.tags({"models": [{"name": "nimble:latest"}]})[0])
        self.assertTrue(self.tags({"models": [{"name": "nimble:latest"}]}, "nimble:latest")[0])

    def test_wrong_model_or_malformed_ollama_list_is_not_ready(self):
        for payload in ({"models": [{"name": "qwen:latest"}]}, {"models": []}, {}, {"models": [None]}):
            with self.subTest(payload=payload):
                self.assertFalse(self.tags(payload)[0])

    def test_unavailable_ollama_endpoint_is_not_ready(self):
        with mock.patch("scripts.start_app.urlopen", side_effect=TimeoutError):
            self.assertFalse(start_app.nimble_status(DecisionModelClient())[0])

    def test_setup_checks_both_roles(self):
        with mock.patch("scripts.start_app.check_nimble_model") as nimble, \
                mock.patch("scripts.start_app.check_alternative_model") as qwen:
            start_app.check_model()
        nimble.assert_called_once_with()
        qwen.assert_called_once_with()
