import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs

from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError
from bom_scaffold.clients.digikey_tokens import DigiKeyTokenStore, TokenStoreError

NOW = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.payload


def stored(obtained_minutes_ago, *, access="old-access", refresh="old-refresh"):
    return {"access_token": access, "refresh_token": refresh, "expires_in": 1800,
            "refresh_token_expires_in": 7776000, "token_type": "Bearer",
            "obtained_at": (NOW - timedelta(minutes=obtained_minutes_ago)).isoformat()}


class TokenRefreshTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "tokens.json"
        self.store = DigiKeyTokenStore(self.path, clock=lambda: NOW)
        self.api = DigiKeyClient(
            client_id="client-id", client_secret="client-secret", account_id="account-id",
            three_legged_access_token=None, sandbox=False, site="US", language="en",
            currency="USD", timeout_seconds=5, token_store=self.store)
        self.calls = []

    def tearDown(self):
        self.directory.cleanup()

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def fetch_pcns(self, token_response=None, token_error=None, number="ABC123-ND"):
        def fake_urlopen(request, timeout):
            self.calls.append(request)
            if request.full_url.endswith("/v1/oauth2/token"):
                if token_error:
                    raise token_error
                return FakeResponse(token_response)
            return FakeResponse({"ProductChangeNotifications": []})

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
            return self.api.product_change_notifications(number)

    def bearer(self, request):
        return {k.casefold(): v for k, v in request.header_items()}["authorization"]

    def test_current_access_token_is_used_without_refresh(self):
        self.write(stored(10))
        self.fetch_pcns()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.bearer(self.calls[0]), "Bearer old-access")

    def test_expired_access_token_refreshes_and_saves_rotated_pair(self):
        self.write(stored(45))
        self.fetch_pcns({"access_token": "new-access", "refresh_token": "new-refresh",
                         "expires_in": 1800, "refresh_token_expires_in": 7776000,
                         "token_type": "Bearer"})

        form = parse_qs(self.calls[0].data.decode("ascii"))
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["old-refresh"])
        self.assertEqual(self.bearer(self.calls[1]), "Bearer new-access")
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["refresh_token"], "new-refresh")
        self.assertEqual(saved["obtained_at"], NOW.isoformat())
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["tokens.json"])

        self.calls.clear()
        self.fetch_pcns(number="XYZ789-ND")  # a new product, so not answered from the cache
        self.assertEqual(len(self.calls), 1)

    def test_expired_refresh_token_asks_for_login_without_calling_digikey(self):
        self.write(stored(60 * 24 * 91))
        with self.assertRaises(DigiKeyError) as caught:
            self.fetch_pcns()
        self.assertEqual(caught.exception.code, "digikey_pcn_login_expired")
        self.assertEqual(self.calls, [])

    def test_rejected_refresh_asks_for_login_and_keeps_file(self):
        self.write(stored(45))
        before = self.path.read_text(encoding="utf-8")
        error = HTTPError("https://api.digikey.com/v1/oauth2/token", 400, "bad", None,
                          io.BytesIO(b'{"error": "invalid_grant"}'))
        with self.assertRaises(DigiKeyError) as caught:
            self.fetch_pcns(token_error=error)
        self.assertEqual(caught.exception.code, "digikey_pcn_login_expired")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_incomplete_refresh_response_is_not_saved(self):
        self.write(stored(45))
        before = self.path.read_text(encoding="utf-8")
        with self.assertRaises(DigiKeyError) as caught:
            self.fetch_pcns({"access_token": "new-access", "expires_in": 1800})
        self.assertEqual(caught.exception.code, "digikey_response_invalid")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_failed_save_reports_login_needed_and_leaves_no_temporary_file(self):
        self.write(stored(45))
        with patch("bom_scaffold.clients.digikey_tokens.os.replace", side_effect=OSError("disk")):
            with self.assertRaises(DigiKeyError) as caught:
                self.fetch_pcns({"access_token": "new-access", "refresh_token": "new-refresh",
                                 "expires_in": 1800, "refresh_token_expires_in": 7776000})
        self.assertEqual(caught.exception.code, "digikey_token_save_failed")
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["tokens.json"])
        self.assertNotIn("new-refresh", str(caught.exception))

    def test_missing_file_means_pcns_not_configured(self):
        self.assertFalse(self.api.can_fetch_pcns)
        with self.assertRaises(DigiKeyError) as caught:
            self.fetch_pcns()
        self.assertEqual(caught.exception.code, "digikey_pcn_not_configured")

    def test_corrupt_file_asks_for_login_without_echoing_contents(self):
        self.path.write_text('{"access_token": "leaked-value"', encoding="utf-8")
        with self.assertRaises(DigiKeyError) as caught:
            self.fetch_pcns()
        self.assertEqual(caught.exception.code, "digikey_pcn_login_missing")
        self.assertNotIn("leaked-value", str(caught.exception))

    def test_token_file_inside_repository_is_refused(self):
        with self.assertRaises(TokenStoreError):
            DigiKeyTokenStore(Path(__file__).resolve().parent / "tokens.json")

    def test_token_file_beside_repository_is_allowed(self):
        repository = Path(__file__).resolve().parents[2]
        store = DigiKeyTokenStore(repository.parent / "tokens.json")
        self.assertEqual(store.path, repository.parent / "tokens.json")


if __name__ == "__main__":
    unittest.main()
