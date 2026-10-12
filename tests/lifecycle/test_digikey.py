from email.message import Message
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from bom_scaffold.clients.digikey import (
    DigiKeyClient,
    DigiKeyDuplicateProducts,
    DigiKeyError,
    DigiKeyNoRecord,
)
from bom_scaffold.settings import load_environment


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
    def test_shared_settings_loader_configures_the_client(self):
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
            ), patch(
                "bom_scaffold.clients.digikey.load_environment",
                side_effect=lambda: load_environment(env_file),
            ):
                api = DigiKeyClient.from_environment()

                self.assertEqual(
                    api.client_id, "environment-client"
                )
                self.assertEqual(api.client_secret, "file-secret")
                self.assertEqual(api.account_id, "file-account")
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
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            api.product_details("ABC/123")
            api.product_details("ABC/123")

        self.assertEqual(len(calls), 3)
        self.assertFalse(api.can_fetch_pcns)
        self.assertIn("ABC%2F123", calls[1].full_url)
        headers = {key.casefold(): value for key, value in calls[1].header_items()}
        self.assertEqual(headers["authorization"], "Bearer two-legged-token")
        self.assertEqual(headers["x-digikey-client-id"], "client-id")

    def test_product_details_use_app_login_even_with_user_token(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            if request.full_url.endswith("/v1/oauth2/token"):
                return FakeResponse(
                    {"access_token": "two-legged-token", "expires_in": 600}
                )
            return FakeResponse({"Product": {}})

        api = client(three_legged_access_token="expired-user-token")
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            api.product_details("ABC123")

        self.assertTrue(api.can_fetch_pcns)
        headers = {key.casefold(): value for key, value in calls[-1].header_items()}
        self.assertEqual(headers["authorization"], "Bearer two-legged-token")

    def test_user_token_does_not_replace_app_credentials(self):
        for missing in ("DIGIKEY_CLIENT_SECRET", "DIGIKEY_ACCOUNT_ID"):
            environment = {
                "DIGIKEY_CLIENT_ID": "client-id",
                "DIGIKEY_CLIENT_SECRET": "client-secret",
                "DIGIKEY_ACCOUNT_ID": "account-id",
                "DIGIKEY_THREE_LEGGED_ACCESS_TOKEN": "user-token",
            }
            del environment[missing]
            with patch.dict(os.environ, environment, clear=True), patch(
                "bom_scaffold.clients.digikey.load_environment"
            ):
                with self.assertRaises(DigiKeyError) as caught:
                    DigiKeyClient.from_environment()
            self.assertEqual(caught.exception.code, "digikey_configuration_missing")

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
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            api.product_change_notifications("ABC123-ND")

        self.assertTrue(api.can_fetch_pcns)
        self.assertTrue(
            calls[0].full_url.endswith(
                "/ChangeNotifications/v3/Products/ABC123-ND"
            )
        )

    def test_pcn_400_with_no_notices_is_no_record(self):
        # Response body observed live from DigiKey on 2026-09-18.
        body = io.BytesIO(json.dumps({
            "StatusCode": 400,
            "ErrorMessage": "There are no change notifications for this product",
        }).encode("utf-8"))
        error = HTTPError("https://api.digikey.com/example", 400, "bad", None, body)
        api = client(three_legged_access_token="user-token")

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyNoRecord):
                api.product_change_notifications("ABC123-ND")

    def test_pcn_answers_are_reused_so_each_product_costs_one_call(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            return FakeResponse({"ProductChangeNotifications": []})

        api = client(three_legged_access_token="user-token")
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            first = api.product_change_notifications("ABC123-ND")
            second = api.product_change_notifications("ABC123-ND")
            api.product_change_notifications("XYZ789-ND")

        self.assertIs(first, second)
        self.assertEqual(len(calls), 2)

    def test_pcn_no_record_is_reused_but_failures_are_retried(self):
        no_notices = io.BytesIO(json.dumps({
            "StatusCode": 400,
            "ErrorMessage": "There are no change notifications for this product",
        }).encode("utf-8"))
        api = client(three_legged_access_token="user-token")
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=HTTPError(
                "https://api.digikey.com/example", 400, "bad", None, no_notices)) as opened:
            for _ in range(2):
                with self.assertRaises(DigiKeyNoRecord):
                    api.product_change_notifications("ABC123-ND")
        self.assertEqual(opened.call_count, 1)

        failing = HTTPError("https://api.digikey.com/example", 500, "boom", None, io.BytesIO(b"{}"))
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=failing) as opened:
            for _ in range(2):
                with self.assertRaises(DigiKeyError):
                    api.product_change_notifications("DEF456-ND")
        self.assertEqual(opened.call_count, 2)

    def test_other_400_remains_request_failure(self):
        body = io.BytesIO(b'{"ErrorMessage": "Invalid product number"}')
        error = HTTPError("https://api.digikey.com/example", 400, "bad", None, body)
        api = client(three_legged_access_token="user-token")

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyError) as caught:
                api.product_change_notifications("ABC123-ND")

        self.assertNotIsInstance(caught.exception, DigiKeyNoRecord)
        self.assertEqual(caught.exception.code, "digikey_request_failed")

    def test_duplicate_products_404_is_not_no_record(self):
        # Response body observed live from DigiKey for LM358DR on 2026-09-18.
        body = io.BytesIO(json.dumps({
            "title": "Not Found",
            "status": 404,
            "detail": "Duplicate Products found for lm358dr. Please narrow your "
            "search or provide manufacturerId",
        }).encode("utf-8"))
        error = HTTPError("https://api.digikey.com/example", 404, "nf", None, body)
        api = client()
        api._two_legged_token = lambda: "two-legged-token"

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyDuplicateProducts) as caught:
                api.product_details("LM358DR")

        self.assertNotIsInstance(caught.exception, DigiKeyNoRecord)
        self.assertEqual(caught.exception.code, "digikey_duplicate_products")

    def test_plain_404_remains_no_record(self):
        body = io.BytesIO(b'{"status": 404, "detail": "Product not found"}')
        error = HTTPError("https://api.digikey.com/example", 404, "nf", None, body)
        api = client()
        api._two_legged_token = lambda: "two-legged-token"

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyNoRecord) as caught:
                api.product_details("ABC123")

        self.assertNotIsInstance(caught.exception, DigiKeyDuplicateProducts)

    def test_manufacturer_id_and_keyword_search_use_app_login(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            if request.full_url.endswith("/v1/oauth2/token"):
                return FakeResponse(
                    {"access_token": "two-legged-token", "expires_in": 600}
                )
            return FakeResponse({"Product": {}})

        api = client(three_legged_access_token="user-token")
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            api.product_details("LM358DR", manufacturer_id=296)
            api.keyword_search("LM358DR")

        self.assertTrue(
            calls[1].full_url.endswith(
                "/products/v4/search/LM358DR/productdetails?manufacturerId=296"
            )
        )
        search = calls[2]
        self.assertTrue(search.full_url.endswith("/products/v4/search/keyword"))
        self.assertEqual(json.loads(search.data)["Keywords"], "LM358DR")
        headers = {key.casefold(): value for key, value in search.header_items()}
        self.assertEqual(headers["authorization"], "Bearer two-legged-token")
        self.assertEqual(headers["content-type"], "application/json")

    def test_rate_limit_error_is_safe_and_stable(self):
        error = HTTPError(
            "https://api.digikey.com/example", 429, "limited", None, None
        )
        api = client(three_legged_access_token="secret-token")

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=error):
            with self.assertRaises(DigiKeyError) as caught:
                api.product_details("ABC123")

        self.assertEqual(caught.exception.code, "digikey_rate_limited")
        self.assertNotIn("secret-token", str(caught.exception))

    def test_response_observer_sees_the_headers_of_answers_and_refusals(self):
        answer = FakeResponse({"ProductChangeNotifications": []})
        answer.headers = Message()
        answer.headers["X-RateLimit-Remaining"] = "49"
        refused = Message()
        refused["Retry-After"] = "30"
        limited = HTTPError("https://api.digikey.com/example", 429, "limited", refused, None)
        seen = []
        api = client(three_legged_access_token="user-token")
        api.response_observer = lambda url, headers: seen.append((url, dict(headers)))

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=[answer, limited]):
            api.product_change_notifications("ABC123-ND")
            with self.assertRaises(DigiKeyError):
                api.product_change_notifications("XYZ9-ND")

        self.assertEqual(seen, [
            ("https://api.digikey.com/ChangeNotifications/v3/Products/ABC123-ND", {"X-RateLimit-Remaining": "49"}),
            ("https://api.digikey.com/ChangeNotifications/v3/Products/XYZ9-ND", {"Retry-After": "30"}),
        ])


if __name__ == "__main__":
    unittest.main()
