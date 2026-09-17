import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from bom_scaffold.digikey import (
    DigiKeyClient,
    DigiKeyError,
    _load_environment_file,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.payload


def client(**overrides):
    values = {
        "client_id": "client-id",
        "client_secret": "client-secret",
        "account_id": "account-id",
        "three_legged_access_token": None,
        "sandbox": False,
        "site": "US",
        "language": "en",
        "currency": "USD",
        "timeout_seconds": 5,
    }
    values.update(overrides)
    return DigiKeyClient(**values)


class DigiKeyClientTests(unittest.TestCase):
    def test_private_file_loads_known_values_without_overriding_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".bom-obsolescence.env"
            env_file.write_text(
                "\n".join(
                    [
                        "# local credentials",
                        "DIGIKEY_CLIENT_ID=file-client",
                        "DIGIKEY_CLIENT_SECRET='file-secret'",
                        "DIGIKEY_ACCOUNT_ID=file-account",
                        "UNRELATED_VALUE=ignored",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ, {"DIGIKEY_CLIENT_ID": "environment-client"}, clear=True
            ):
                _load_environment_file(env_file)

                self.assertEqual(
                    os.environ["DIGIKEY_CLIENT_ID"], "environment-client"
                )
                self.assertEqual(os.environ["DIGIKEY_CLIENT_SECRET"], "file-secret")
                self.assertEqual(os.environ["DIGIKEY_ACCOUNT_ID"], "file-account")
                self.assertNotIn("UNRELATED_VALUE", os.environ)

    def test_two_legged_token_is_cached_and_not_used_for_pcns(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            if request.full_url.endswith("/v1/oauth2/token"):
                return FakeResponse(
                    {"access_token": "two-legged-token", "expires_in": 600}
                )
            return FakeResponse({"Product": {}})

        api = client()
        with patch("bom_scaffold.digikey.urlopen", side_effect=fake_urlopen):
            api.product_details("ABC/123")
            api.product_details("ABC/123")

        self.assertEqual(len(calls), 3)
        self.assertFalse(api.can_fetch_pcns)
        self.assertIn("ABC%2F123", calls[1].full_url)
        headers = {key.casefold(): value for key, value in calls[1].header_items()}
        self.assertEqual(headers["authorization"], "Bearer two-legged-token")
        self.assertEqual(headers["x-digikey-client-id"], "client-id")

    def test_three_legged_token_enables_pcn_endpoint(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            return FakeResponse({"ProductChangeNotifications": []})

        api = client(
            client_secret=None,
            account_id=None,
            three_legged_access_token="user-token",
        )
        with patch("bom_scaffold.digikey.urlopen", side_effect=fake_urlopen):
            api.product_change_notifications("ABC123-ND")

        self.assertTrue(api.can_fetch_pcns)
        self.assertTrue(
            calls[0].full_url.endswith(
                "/ChangeNotifications/v3/Products/ABC123-ND"
            )
        )

    def test_rate_limit_error_is_safe_and_stable(self):
        error = HTTPError(
            "https://api.digikey.com/example", 429, "limited", None, None
        )
        api = client(three_legged_access_token="secret-token")

        with patch("bom_scaffold.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyError) as caught:
                api.product_details("ABC123")

        self.assertEqual(caught.exception.code, "digikey_rate_limited")
        self.assertNotIn("secret-token", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
