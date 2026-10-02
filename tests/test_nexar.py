"""Nexar client: token handling, error codes and the similarParts query.

Every test runs offline. ``urllib.request.urlopen`` is replaced by a recorder
that returns canned payloads, so no test spends part allowance.
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

from bom_scaffold.clients import nexar
from bom_scaffold.clients.nexar import NexarClient, NexarError, NexarNoRecord


FIXTURES = Path(__file__).resolve().parent / "fixtures"
CLIENT_SECRET = "test-secret-never-logged"
TOKEN_PAYLOAD = {"access_token": "test-token", "expires_in": 3600}


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _Transport:
    """Return queued payloads or raise queued exceptions, recording requests."""

    def __init__(self, *queued: object) -> None:
        self.queued = list(queued)
        self.requests: list[object] = []

    def __call__(self, request, timeout=None):  # noqa: ANN001 - urlopen shape
        self.requests.append(request)
        item = self.queued.pop(0) if self.queued else {}
        if isinstance(item, Exception):
            raise item
        if isinstance(item, (bytes, str)):
            raw = item.encode("utf-8") if isinstance(item, str) else item
        else:
            raw = json.dumps(item).encode("utf-8")
        return _FakeResponse(raw)

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]

    def body(self, index: int) -> str:
        return self.requests[index].data.decode("utf-8")


def http_error(code: int) -> HTTPError:
    return HTTPError("https://api.nexar.com/graphql/", code, "error", None, None)


def graphql_payload(data: object) -> dict[str, object]:
    return {"data": data}


def graphql_errors(*messages: str) -> dict[str, object]:
    return {"errors": [{"message": message} for message in messages], "data": None}


def part(mpn: str, manufacturer: str, similar: list[dict] | None = None) -> dict:
    record = {
        "id": f"id-{mpn}",
        "mpn": mpn,
        "manufacturer": {"id": "m1", "name": manufacturer},
        "specs": [],
        "totalAvail": 0,
        "sellers": [],
    }
    if similar is not None:
        record["similarParts"] = similar
    return record


def match_payload(parts: list[dict], hits: int | None = None, error=None) -> dict:
    return graphql_payload(
        {
            "supMultiMatch": [
                {
                    "reference": "w4-original",
                    "hits": len(parts) if hits is None else hits,
                    "error": error,
                    "parts": parts,
                }
            ]
        }
    )


class ClientTestCase(unittest.TestCase):
    def client(self, *queued: object) -> tuple[NexarClient, _Transport]:
        for item in queued:
            if isinstance(item, HTTPError):
                # HTTPError holds an open response body; close it with the test.
                self.addCleanup(item.close)
        # Live calls are off by default, so every test that exercises the
        # transport opts in the same way an operator would. The transport is
        # still a fake: no test reaches the network.
        flag = mock.patch.dict(os.environ, {nexar.LIVE_FLAG: "true"})
        flag.start()
        self.addCleanup(flag.stop)
        transport = _Transport(*queued)
        patcher = mock.patch.object(nexar, "urlopen", transport)
        patcher.start()
        self.addCleanup(patcher.stop)
        client = NexarClient(
            client_id="test-client-id",
            client_secret=CLIENT_SECRET,
            timeout_seconds=1.0,
        )
        return client, transport


class FromEnvironmentTests(ClientTestCase):
    def setUp(self) -> None:
        # Never read the user's real settings file during tests.
        patcher = mock.patch.object(nexar, "load_environment", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_credentials_report_a_stable_code(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(NexarError) as caught:
                NexarClient.from_environment()
        self.assertEqual(caught.exception.code, "nexar_configuration_missing")

    def test_invalid_timeout_reports_a_stable_code(self) -> None:
        env = {
            "NEXAR_CLIENT_ID": "id",
            "NEXAR_CLIENT_SECRET": "secret",
            "NEXAR_TIMEOUT_SECONDS": "soon",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(NexarError) as caught:
                NexarClient.from_environment()
        self.assertEqual(caught.exception.code, "nexar_configuration_invalid")

    def test_defaults_applied(self) -> None:
        env = {"NEXAR_CLIENT_ID": "id", "NEXAR_CLIENT_SECRET": "secret"}
        with mock.patch.dict(os.environ, env, clear=True):
            client = NexarClient.from_environment()
        self.assertEqual(client.scope, nexar.DEFAULT_SCOPE)
        self.assertEqual(client.timeout_seconds, 15.0)
        self.assertEqual(client.graphql_url, nexar.GRAPHQL_URL)


class LiveCallGuardTests(ClientTestCase):
    """Nexar's allowance is a lifetime one, so nothing may call it by accident."""

    def blocked_client(self, flag_value: str | None) -> tuple[NexarClient, _Transport]:
        client, transport = self.client(TOKEN_PAYLOAD, graphql_payload({"a": 1}))
        env = {} if flag_value is None else {nexar.LIVE_FLAG: flag_value}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        return client, transport

    def assert_blocked(self, flag_value: str | None) -> None:
        client, transport = self.blocked_client(flag_value)
        with self.assertRaises(nexar.NexarLiveCallsDisabled) as caught:
            client.graphql("query { a }")
        self.assertEqual(caught.exception.code, "nexar_live_disabled")
        self.assertEqual(transport.requests, [], "nothing may reach the transport")

    def test_blocked_when_the_flag_is_absent(self) -> None:
        self.assert_blocked(None)

    def test_blocked_when_the_flag_is_off(self) -> None:
        self.assert_blocked("false")

    def test_blocked_for_an_unrecognised_value(self) -> None:
        self.assert_blocked("maybe")

    def test_the_token_request_is_blocked_too(self) -> None:
        client, transport = self.blocked_client(None)
        with self.assertRaises(nexar.NexarLiveCallsDisabled):
            client.similar_parts("CC2400-RTB1", "Texas Instruments")
        self.assertEqual(transport.requests, [])

    def test_a_disabled_call_is_still_a_nexar_error(self) -> None:
        # Callers map NexarError codes to issues; this one must not escape that.
        client, _ = self.blocked_client(None)
        with self.assertRaises(NexarError):
            client.graphql("query { a }")

    def test_permission_is_read_per_request_not_at_construction(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, graphql_payload({"a": 1}))
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(nexar.NexarLiveCallsDisabled):
                client.graphql("query { a }")
        self.assertEqual(transport.requests, [])

    def test_enabled_values_are_accepted(self) -> None:
        for value in ("1", "true", "TRUE", "yes", "on"):
            with self.subTest(value=value):
                with mock.patch.dict(os.environ, {nexar.LIVE_FLAG: value}):
                    self.assertTrue(nexar.live_calls_enabled())


class TokenTests(ClientTestCase):
    def test_token_is_requested_once_and_reused(self) -> None:
        client, transport = self.client(
            TOKEN_PAYLOAD, graphql_payload({"a": 1}), graphql_payload({"a": 2})
        )
        client.graphql("query { a }")
        client.graphql("query { a }")

        self.assertEqual(
            transport.urls,
            [nexar.IDENTITY_URL, nexar.GRAPHQL_URL, nexar.GRAPHQL_URL],
        )

    def test_token_is_refreshed_shortly_before_expiry(self) -> None:
        client, transport = self.client(
            {"access_token": "first", "expires_in": 30},
            graphql_payload({"a": 1}),
            {"access_token": "second", "expires_in": 3600},
            graphql_payload({"a": 2}),
        )
        client.graphql("query { a }")
        client.graphql("query { a }")

        self.assertEqual(transport.urls.count(nexar.IDENTITY_URL), 2)
        self.assertEqual(
            transport.requests[-1].get_header("Authorization"), "Bearer second"
        )

    def test_credentials_go_only_to_the_identity_endpoint(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, graphql_payload({"a": 1}))
        client.graphql("query { a }")

        self.assertIn(CLIENT_SECRET, transport.body(0))
        self.assertNotIn(CLIENT_SECRET, transport.body(1))
        self.assertEqual(
            transport.requests[1].get_header("Authorization"), "Bearer test-token"
        )

    def test_token_response_without_a_token_is_invalid(self) -> None:
        client, _ = self.client({"expires_in": 10})
        with self.assertRaises(NexarError) as caught:
            client.graphql("query { a }")
        self.assertEqual(caught.exception.code, "nexar_response_invalid")

    def test_rejected_credentials_report_authentication_failed(self) -> None:
        # The identity endpoint answers invalid_client with HTTP 400.
        client, _ = self.client(http_error(400))
        with self.assertRaises(NexarError) as caught:
            client.graphql("query { a }")
        self.assertEqual(caught.exception.code, "nexar_authentication_failed")
        self.assertNotIn(CLIENT_SECRET, str(caught.exception))


class TransportErrorTests(ClientTestCase):
    def assert_code(self, failure: object, expected: str) -> NexarError:
        client, _ = self.client(TOKEN_PAYLOAD, failure)
        with self.assertRaises(NexarError) as caught:
            client.graphql("query { a }")
        self.assertEqual(caught.exception.code, expected)
        self.assertNotIn(CLIENT_SECRET, str(caught.exception))
        self.assertNotIn("test-token", str(caught.exception))
        return caught.exception

    def test_unauthorized(self) -> None:
        self.assert_code(http_error(401), "nexar_authentication_failed")

    def test_forbidden(self) -> None:
        self.assert_code(http_error(403), "nexar_authentication_failed")

    def test_rate_limited(self) -> None:
        self.assert_code(http_error(429), "nexar_rate_limited")

    def test_server_error(self) -> None:
        self.assert_code(http_error(503), "nexar_unavailable")

    def test_unreachable(self) -> None:
        self.assert_code(URLError("no route"), "nexar_unavailable")

    def test_other_status(self) -> None:
        self.assert_code(http_error(418), "nexar_request_failed")

    def test_undecodable_body(self) -> None:
        self.assert_code("not json", "nexar_response_invalid")

    def test_unexpected_shape(self) -> None:
        self.assert_code("[1, 2]", "nexar_response_invalid")

    def test_missing_data_object(self) -> None:
        self.assert_code({"nothing": True}, "nexar_response_invalid")


class GraphqlErrorTests(ClientTestCase):
    def assert_code(self, payload: object, expected: str) -> NexarError:
        client, _ = self.client(TOKEN_PAYLOAD, payload)
        with self.assertRaises(NexarError) as caught:
            client.graphql("query { a }")
        self.assertEqual(caught.exception.code, expected)
        return caught.exception

    def test_quota(self) -> None:
        self.assert_code(
            graphql_errors("Monthly part quota exceeded"), "nexar_quota_exceeded"
        )

    def test_rate_limit(self) -> None:
        self.assert_code(
            graphql_errors("Rate limit reached, try later"), "nexar_rate_limited"
        )

    def test_unauthorized(self) -> None:
        self.assert_code(graphql_errors("Unauthorized"), "nexar_authentication_failed")

    def test_extension_code_is_classified(self) -> None:
        payload = {
            "errors": [{"message": "no", "extensions": {"code": "PERMISSION_DENIED"}}],
            "data": None,
        }
        self.assert_code(payload, "nexar_authentication_failed")

    def test_recorded_part_limit_response(self) -> None:
        """The real refusal recorded from Nexar on 2026-09-17."""
        recorded = json.loads(
            (FIXTURES / "nexar" / "error_part_limit.json").read_text(encoding="utf-8")
        )
        failure = self.assert_code(recorded, "nexar_quota_exceeded")
        self.assertIn("part limit", str(failure))

    def test_rate_limit_wording_is_not_read_as_quota(self) -> None:
        self.assert_code(graphql_errors("Rate limit exceeded"), "nexar_rate_limited")

    def test_other_errors_keep_a_short_upstream_hint(self) -> None:
        failure = self.assert_code(
            graphql_errors("Cannot query field 'nope' on type 'SupPart'."),
            "nexar_response_invalid",
        )
        self.assertIn("Cannot query field", str(failure))
        self.assertLessEqual(len(str(failure)), 260)


class SimilarPartsTests(ClientTestCase):
    def test_sends_one_mpn_and_returns_the_raw_payload(self) -> None:
        candidate = part("CAND-1", "Other Maker")
        payload = match_payload([part("CC2400-RTB1", "Texas Instruments", [candidate])])
        client, transport = self.client(TOKEN_PAYLOAD, payload)

        result = client.similar_parts("CC2400-RTB1", "Texas Instruments", limit=3)

        self.assertEqual(result, payload)
        sent = json.loads(transport.body(1))
        self.assertIn("supMultiMatch", sent["query"])
        self.assertIn("similarParts", sent["query"])
        self.assertEqual(
            sent["variables"],
            {
                "mpn": "CC2400-RTB1",
                "manufacturer": "Texas Instruments",
                "limit": 3,
                "country": "US",
                "currency": "USD",
            },
        )

    def test_default_limit_is_one_exact_match(self) -> None:
        payload = match_payload([part("X", "Maker", [])])
        client, transport = self.client(TOKEN_PAYLOAD, payload)

        client.similar_parts("X", "Maker")

        self.assertEqual(json.loads(transport.body(1))["variables"]["limit"], 1)
        self.assertEqual(nexar.DEFAULT_MATCH_LIMIT, 1)

    def test_similar_parts_cannot_be_capped_in_the_query(self) -> None:
        # SupPart.similarParts takes no arguments (checked by introspection),
        # so the query must not pretend to bound it. Trimming is the merge
        # stage's job, and this guards against a future edit inventing an arg.
        self.assertNotIn("similarParts(", nexar.SIMILAR_PARTS_QUERY)

    def test_recorded_response_carries_what_the_cascade_needs(self) -> None:
        """The one real recording: CC2400-RTB1, 2026-09-17, 4 parts spent.

        Nexar's allowance is a lifetime one, so this fixture is the only live
        proof the query shape is right. It stands in for the source from here.
        """
        recorded = json.loads(
            (FIXTURES / "nexar" / "similar_parts_cc2400_rtb1.json").read_text(
                encoding="utf-8"
            )
        )
        client, _ = self.client(TOKEN_PAYLOAD, recorded)

        result = client.similar_parts("CC2400-RTB1", "Texas Instruments", limit=1)

        match = result["data"]["supMultiMatch"][0]
        self.assertEqual(match["hits"], 1)
        self.assertIsNone(match["error"])
        original = match["parts"][0]
        self.assertEqual(original["mpn"], "CC2400-RTB1")
        self.assertEqual(original["manufacturer"]["name"], "Texas Instruments")

        similar = original["similarParts"]
        self.assertTrue(similar, "the recording must carry candidates")
        for candidate in similar:
            self.assertTrue(candidate["mpn"])
            self.assertTrue(candidate["manufacturer"]["name"])
            # Specs and offers are what Build evidence reads.
            self.assertTrue(candidate["specs"])
            for spec in candidate["specs"]:
                self.assertTrue(spec["attribute"]["name"])
                self.assertIsNotNone(spec["displayValue"])
            for seller in candidate["sellers"]:
                self.assertTrue(seller["company"]["name"])
                for offer in seller["offers"]:
                    self.assertIn("inventoryLevel", offer)

    def test_recorded_response_has_no_lifecycle_field(self) -> None:
        # Lifecycle is only on SupPart.extras, which the schema marks internal
        # use only, so W4 never asks for it. Lifecycle stays W3's job.
        recorded = (FIXTURES / "nexar" / "similar_parts_cc2400_rtb1.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("lifeCycle", recorded)
        self.assertNotIn("extras", recorded)

    def test_limit_is_bounded_to_protect_the_part_allowance(self) -> None:
        payload = match_payload([part("X", "Maker", [])])
        client, transport = self.client(TOKEN_PAYLOAD, payload)

        client.similar_parts("X", "Maker", limit=500)

        self.assertEqual(
            json.loads(transport.body(1))["variables"]["limit"], nexar.MAX_MATCH_LIMIT
        )

    def test_blank_manufacturer_is_sent_as_null(self) -> None:
        payload = match_payload([part("X", "Maker", [])])
        client, transport = self.client(TOKEN_PAYLOAD, payload)

        client.similar_parts("X", "  ")

        self.assertIsNone(json.loads(transport.body(1))["variables"]["manufacturer"])

    def test_slashes_and_dots_in_an_mpn_are_sent_verbatim(self) -> None:
        payload = match_payload([part("MCP23S17-E/SS", "Microchip", [])])
        client, transport = self.client(TOKEN_PAYLOAD, payload)

        client.similar_parts("MCP23S17-E/SS", "Microchip")

        self.assertEqual(
            json.loads(transport.body(1))["variables"]["mpn"], "MCP23S17-E/SS"
        )

    def test_no_match_is_an_empty_search_not_a_failure(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, match_payload([], hits=0))
        with self.assertRaises(NexarNoRecord) as caught:
            client.similar_parts("CONREVSMA003.031", "Connector City")
        self.assertEqual(caught.exception.code, "nexar_no_record")

    def test_a_part_with_no_similar_parts_still_returns(self) -> None:
        payload = match_payload([part("X", "Maker", [])])
        client, _ = self.client(TOKEN_PAYLOAD, payload)

        result = client.similar_parts("X", "Maker")

        self.assertEqual(result["data"]["supMultiMatch"][0]["parts"][0]["mpn"], "X")

    def test_match_error_is_reported(self) -> None:
        client, _ = self.client(
            TOKEN_PAYLOAD, match_payload([], hits=0, error="query too broad")
        )
        with self.assertRaises(NexarError) as caught:
            client.similar_parts("X", "Maker")
        self.assertEqual(caught.exception.code, "nexar_response_invalid")
        self.assertNotIsInstance(caught.exception, NexarNoRecord)

    def test_empty_mpn_is_refused_before_any_request(self) -> None:
        client, transport = self.client()
        with self.assertRaises(NexarError) as caught:
            client.similar_parts("   ", "Maker")
        self.assertEqual(caught.exception.code, "nexar_request_invalid")
        self.assertEqual(transport.requests, [])

    def test_missing_match_block_is_invalid(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, graphql_payload({"supMultiMatch": []}))
        with self.assertRaises(NexarError) as caught:
            client.similar_parts("X", "Maker")
        self.assertEqual(caught.exception.code, "nexar_response_invalid")


if __name__ == "__main__":
    unittest.main()
