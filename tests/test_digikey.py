"""W4's additions to the DigiKey client: Substitutions, KeywordSearch, filter options.

Paths, request bodies and response field names come from DigiKey's Product
Information V4 swagger, not from guesswork: "ProductSearch Api" v4, swagger
2.0, host api.digikey.com, basePath /products/v4, 14 paths and 61 definitions,
downloaded 2026-09-18 from developer.digikey.com (the "Download Swagger File"
link on each ProductSearch endpoint page, /node/2357/oas-download and
siblings, all of which serve the same full document).

The payloads below were checked field by field against those definitions:
ProductSubstitutesResponse, ProductSubstitute, KeywordRequest,
FilterOptionsRequest, ParameterFilterRequest, ParametricCategory, FilterId,
KeywordResponse, FilterOptions, ParameterFilterOptionsResponse, FilterValue
and BaseFilterV4. Every test runs offline.

Neither workstream owns this client, so the last group pins the behaviour the
additions must not disturb. Both workstreams import the shared client from
``bom_scaffold.clients.digikey``; ``SharedClientTests`` pins that.
"""
import json
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

from bom_scaffold.clients import digikey
from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError, DigiKeyNoRecord
from tests.support import RecordingTransport


FIXTURES = Path(__file__).resolve().parent / "fixtures"
TOKEN_PAYLOAD = {"access_token": "sandbox-token", "expires_in": 600}


def substitutes_response() -> dict:
    """ProductSubstitutesResponse, per the V4 definitions."""
    return {
        "ProductSubstitutesCount": 2,
        "ProductSubstitutes": [
            {
                "SubstituteType": "Substitute",
                "ManufacturerProductNumber": "CC2500-RTB1",
                "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
                "DigiKeyProductNumber": "296-CC2500-RTB1-ND",
                "QuantityAvailable": 1200,
                "UnitPrice": "3.45",
                "ProductUrl": "https://www.digikey.com/en/products/detail/x",
                "Description": "IC RF TXRX",
            },
            {
                "SubstituteType": "AlternatePackaging",
                "ManufacturerProductNumber": "CC2400-RTB1T",
                "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
                "DigiKeyProductNumber": "296-CC2400-RTB1TR-ND",
                "QuantityAvailable": 0,
                "UnitPrice": "3.50",
                "ProductUrl": "https://www.digikey.com/en/products/detail/y",
                "Description": "IC RF TXRX tape and reel",
            },
        ],
        "SearchLocaleUsed": {"Site": "US", "Language": "en", "Currency": "USD"},
    }


def keyword_response() -> dict:
    """KeywordResponse, including the FilterOptions block W4 reads."""
    return {
        "Products": [
            {
                "ManufacturerProductNumber": "GRM1885C1H330GA01D",
                "Manufacturer": {"Id": 10, "Name": "Murata Electronics"},
                "Category": {"CategoryId": 3, "Name": "Ceramic Capacitors"},
            }
        ],
        "ProductsCount": 1,
        "ExactMatches": [],
        "FilterOptions": {
            "Manufacturers": [{"Id": 10, "Value": "Murata", "ProductCount": 7}],
            "Packaging": [],
            "Status": [{"Id": 0, "Value": "Active", "ProductCount": 7}],
            "Series": [],
            "ParametricFilters": [
                {
                    "Category": {"Id": 3, "Value": "Ceramic Capacitors", "ProductCount": 7},
                    "ParameterType": "Parametric",
                    "ParameterId": 2049,
                    "ParameterName": "Voltage - Rated",
                    "FilterValues": [
                        {
                            "ProductCount": 4,
                            "ValueId": "a1b2",
                            "ValueName": "50V",
                            "RangeFilterType": "Range",
                        }
                    ],
                }
            ],
            "TopCategories": [],
            "MarketPlaceFilters": [],
        },
        "SearchLocaleUsed": {"Site": "US", "Language": "en", "Currency": "USD"},
    }


class ClientTestCase(unittest.TestCase):
    def client(self, *queued: object) -> tuple[DigiKeyClient, RecordingTransport]:
        for item in queued:
            if isinstance(item, HTTPError):
                self.addCleanup(item.close)
        transport = RecordingTransport(*queued)
        patcher = mock.patch.object(digikey, "urlopen", transport)
        patcher.start()
        self.addCleanup(patcher.stop)
        client = DigiKeyClient(
            client_id="client-id",
            client_secret="client-secret",
            account_id="account-id",
            three_legged_access_token=None,
            sandbox=True,
            site="US",
            language="en",
            currency="USD",
            timeout_seconds=1.0,
        )
        return client, transport


class SubstitutionsTests(ClientTestCase):
    def test_calls_the_documented_path(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, substitutes_response())

        result = client.substitutions("296-CC2400-RTB1-ND")

        self.assertEqual(
            transport.urls[1],
            "https://sandbox-api.digikey.com/products/v4/search/"
            "296-CC2400-RTB1-ND/substitutions",
        )
        self.assertEqual(transport.method(1), "GET")
        self.assertEqual(result, substitutes_response())

    def test_slash_in_a_part_number_is_encoded(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, substitutes_response())

        client.substitutions("MCP23S17-E/SS")

        self.assertIn("MCP23S17-E%2FSS/substitutions", transport.urls[1])

    def test_includes_is_passed_as_a_query_parameter(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, substitutes_response())

        client.substitutions("296-CC2400-RTB1-ND", includes="ProductSubstitutes")

        self.assertTrue(transport.urls[1].endswith("?includes=ProductSubstitutes"))

    def test_no_query_string_when_includes_is_omitted(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, substitutes_response())

        client.substitutions("296-CC2400-RTB1-ND")

        self.assertNotIn("?", transport.urls[1])

    def test_sends_the_api_headers(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, substitutes_response())

        client.substitutions("296-CC2400-RTB1-ND")

        self.assertEqual(transport.header(1, "Authorization"), "Bearer sandbox-token")
        self.assertEqual(transport.header(1, "X-digikey-client-id"), "client-id")
        self.assertEqual(transport.header(1, "X-digikey-account-id"), "account-id")

    def test_missing_product_is_a_no_record(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, _http_error(404))
        with self.assertRaises(DigiKeyNoRecord) as caught:
            client.substitutions("296-nothing-ND")
        self.assertEqual(caught.exception.code, "digikey_no_record")


class KeywordSearchTests(ClientTestCase):
    def search(self, **kwargs) -> tuple[dict, RecordingTransport]:
        client, transport = self.client(TOKEN_PAYLOAD, keyword_response())
        result = client.keyword_search(kwargs.pop("keywords", "capacitor"), **kwargs)
        return result, transport

    def test_posts_the_documented_path_and_body(self) -> None:
        result, transport = self.search(keywords="0.1uF 50V", limit=5, offset=10)

        self.assertEqual(
            transport.urls[1],
            "https://sandbox-api.digikey.com/products/v4/search/keyword",
        )
        self.assertEqual(transport.method(1), "POST")
        self.assertEqual(transport.header(1, "Content-type"), "application/json")
        self.assertEqual(
            transport.json_body(1),
            {"Keywords": "0.1uF 50V", "Limit": 5, "Offset": 10},
        )
        self.assertEqual(result, keyword_response())

    def test_limit_is_held_to_the_documented_range(self) -> None:
        for given, expected in ((0, 1), (-5, 1), (500, 50), (50, 50)):
            with self.subTest(limit=given):
                _, transport = self.search(limit=given)
                self.assertEqual(transport.json_body(1)["Limit"], expected)

    def test_negative_offset_is_floored(self) -> None:
        _, transport = self.search(offset=-3)
        self.assertEqual(transport.json_body(1)["Offset"], 0)

    def test_category_and_manufacturer_filters(self) -> None:
        _, transport = self.search(category_id=3, manufacturer_ids=[10, "296"])

        filters = transport.json_body(1)["FilterOptionsRequest"]
        self.assertEqual(filters["CategoryFilter"], [{"Id": "3"}])
        self.assertEqual(
            filters["ManufacturerFilter"], [{"Id": "10"}, {"Id": "296"}]
        )

    def test_parametric_filters_use_the_documented_shape(self) -> None:
        _, transport = self.search(
            category_id=3, parametric_filters={2049: ["a1b2", "c3d4"]}
        )

        request = transport.json_body(1)["FilterOptionsRequest"][
            "ParameterFilterRequest"
        ]
        # CategoryFilter is a single FilterId here, a list one level up.
        self.assertEqual(request["CategoryFilter"], {"Id": "3"})
        self.assertEqual(
            request["ParameterFilters"],
            [{"ParameterId": 2049, "FilterValues": [{"Id": "a1b2"}, {"Id": "c3d4"}]}],
        )

    def test_a_filter_with_no_values_is_dropped(self) -> None:
        _, transport = self.search(parametric_filters={2049: []})
        self.assertNotIn("FilterOptionsRequest", transport.json_body(1))

    def test_search_options_and_minimum_quantity(self) -> None:
        _, transport = self.search(
            search_options=["InStock", "NormallyStocking"],
            minimum_quantity_available=100,
        )

        filters = transport.json_body(1)["FilterOptionsRequest"]
        self.assertEqual(filters["SearchOptions"], ["InStock", "NormallyStocking"])
        self.assertEqual(filters["MinimumQuantityAvailable"], 100)

    def test_lifecycle_status_filter(self) -> None:
        _, transport = self.search(status_ids=[1, 7])

        filters = transport.json_body(1)["FilterOptionsRequest"]
        self.assertEqual(filters["StatusFilter"], [{"Id": "1"}, {"Id": "7"}])

    def test_unfiltered_search_omits_the_filter_block(self) -> None:
        _, transport = self.search()
        self.assertNotIn("FilterOptionsRequest", transport.json_body(1))

    def test_bad_request_keeps_the_existing_error_code(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, _http_error(400))
        with self.assertRaises(DigiKeyError) as caught:
            client.keyword_search("capacitor")
        self.assertEqual(caught.exception.code, "digikey_request_failed")


class CategoryFilterOptionsTests(ClientTestCase):
    def test_asks_for_the_smallest_search_that_carries_the_options(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, keyword_response())

        result = client.category_filter_options("capacitor", category_id=3)

        body = transport.json_body(1)
        self.assertEqual(body["Limit"], 1)
        self.assertEqual(body["FilterOptionsRequest"]["CategoryFilter"], [{"Id": "3"}])

        # These identifiers are what the model may later choose between, so
        # they must survive untouched.
        parametric = result["FilterOptions"]["ParametricFilters"][0]
        self.assertEqual(parametric["ParameterId"], 2049)
        self.assertEqual(parametric["ParameterName"], "Voltage - Rated")
        self.assertEqual(parametric["FilterValues"][0]["ValueId"], "a1b2")
        self.assertEqual(parametric["FilterValues"][0]["ValueName"], "50V")

    def test_filter_values_round_trip_into_a_search(self) -> None:
        client, transport = self.client(
            TOKEN_PAYLOAD, keyword_response(), keyword_response()
        )

        options = client.category_filter_options("capacitor", category_id=3)
        parametric = options["FilterOptions"]["ParametricFilters"][0]
        client.keyword_search(
            "capacitor",
            category_id=3,
            parametric_filters={
                parametric["ParameterId"]: [
                    value["ValueId"] for value in parametric["FilterValues"]
                ]
            },
        )

        request = transport.json_body(2)["FilterOptionsRequest"][
            "ParameterFilterRequest"
        ]
        self.assertEqual(
            request["ParameterFilters"],
            [{"ParameterId": 2049, "FilterValues": [{"Id": "a1b2"}]}],
        )


class ExistingBehaviourTests(ClientTestCase):
    """W3 owns this client: the additions must leave his surface alone."""

    def test_product_details_path_is_unchanged(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, {"Product": {}})

        client.product_details("CC2400-RTB1")

        self.assertEqual(
            transport.urls,
            [
                "https://sandbox-api.digikey.com/v1/oauth2/token",
                "https://sandbox-api.digikey.com/products/v4/search/"
                "CC2400-RTB1/productdetails",
            ],
        )

    def test_pcn_still_requires_a_three_legged_token(self) -> None:
        client, transport = self.client()
        with self.assertRaises(DigiKeyError) as caught:
            client.product_change_notifications("296-CC2400-RTB1-ND")
        self.assertEqual(caught.exception.code, "digikey_pcn_not_configured")
        self.assertEqual(transport.requests, [])

    def test_can_fetch_pcns_still_reports_the_token(self) -> None:
        client, _ = self.client()
        self.assertFalse(client.can_fetch_pcns)

    def test_token_is_fetched_once_and_reused_across_the_new_methods(self) -> None:
        client, transport = self.client(
            TOKEN_PAYLOAD, substitutes_response(), keyword_response()
        )

        client.substitutions("296-CC2400-RTB1-ND")
        client.keyword_search("capacitor")

        self.assertEqual(
            transport.urls.count("https://sandbox-api.digikey.com/v1/oauth2/token"), 1
        )

    def test_error_mapping_is_shared_with_the_existing_methods(self) -> None:
        cases = {
            401: "digikey_authentication_failed",
            403: "digikey_authentication_failed",
            429: "digikey_rate_limited",
            503: "digikey_unavailable",
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                client, _ = self.client(TOKEN_PAYLOAD, _http_error(status))
                with self.assertRaises(DigiKeyError) as caught:
                    client.substitutions("296-CC2400-RTB1-ND")
                self.assertEqual(caught.exception.code, expected)
                self.assertNotIn("client-secret", str(caught.exception))

    def test_unreachable_service_still_reports_a_connection_failure(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, URLError("down"))
        with self.assertRaises(DigiKeyError) as caught:
            client.keyword_search("capacitor")
        self.assertEqual(caught.exception.code, "digikey_connection_failed")

    def test_invalid_json_still_reports_an_invalid_response(self) -> None:
        client, _ = self.client(TOKEN_PAYLOAD, "not json")
        with self.assertRaises(DigiKeyError) as caught:
            client.substitutions("296-CC2400-RTB1-ND")
        self.assertEqual(caught.exception.code, "digikey_response_invalid")

    def test_credentials_go_only_to_the_token_endpoint(self) -> None:
        client, transport = self.client(TOKEN_PAYLOAD, keyword_response())

        client.keyword_search("capacitor")

        self.assertIn("client-secret", transport.text(0))
        self.assertNotIn("client-secret", transport.text(1))


class RecordedProductionTests(ClientTestCase):
    """Responses recorded from api.digikey.com on 2026-09-18.

    These pin what DigiKey really answers, as opposed to what the swagger
    permits: the two differ in ways the cascade has to survive.
    """

    def recorded(self, name: str) -> dict:
        path = FIXTURES / "digikey" / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_product_details_carries_status_and_a_category_chain(self) -> None:
        product = self.recorded("product_details")["Product"]

        self.assertEqual(product["ManufacturerProductNumber"], "CC2400-RTB1")
        self.assertEqual(product["Manufacturer"]["Name"], "Texas Instruments")
        self.assertEqual(product["ProductStatus"]["Status"], "Not For New Designs")
        self.assertTrue(product["Parameters"])

    def test_parametric_filters_live_at_the_leaf_category(self) -> None:
        # The stage silently returns nothing if seeded with the top-level id:
        # category 37 answered with zero filters, its child 879 with 21.
        category = self.recorded("product_details")["Product"]["Category"]
        self.assertEqual(category["CategoryId"], 37)
        leaf = category["ChildCategories"][0]
        self.assertEqual(leaf["CategoryId"], 879)

        options = self.recorded("category_filter_options")["FilterOptions"]
        parametric = options["ParametricFilters"]
        self.assertEqual(len(parametric), 21)
        self.assertEqual(
            {filt["Category"]["Id"] for filt in parametric},
            {879},
            "every filter belongs to the leaf category",
        )

    def test_filter_option_lists_are_too_large_for_the_model_context(self) -> None:
        # Why Python prunes before building the model's enum.
        parametric = self.recorded("category_filter_options")["FilterOptions"][
            "ParametricFilters"
        ]
        widest = max(len(filt["FilterValues"]) for filt in parametric)
        self.assertGreater(widest, 200)

    def test_recorded_filter_values_round_trip_into_a_request(self) -> None:
        parametric = self.recorded("category_filter_options")["FilterOptions"][
            "ParametricFilters"
        ][0]
        client, transport = self.client(TOKEN_PAYLOAD, self.recorded("keyword_search"))

        client.keyword_search(
            "",
            category_id=879,
            parametric_filters={
                parametric["ParameterId"]: [parametric["FilterValues"][0]["ValueId"]]
            },
        )

        sent = transport.json_body(1)["FilterOptionsRequest"]["ParameterFilterRequest"]
        self.assertEqual(sent["CategoryFilter"], {"Id": "879"})
        self.assertEqual(
            sent["ParameterFilters"][0]["ParameterId"], parametric["ParameterId"]
        )

    def test_applied_filters_cannot_confirm_a_filter_landed(self) -> None:
        # The filter cut 5179 products to 1, yet this field came back empty.
        filtered = self.recorded("keyword_search_parametric")
        self.assertEqual(filtered["AppliedParametricFiltersDto"], [])
        self.assertEqual(filtered["ProductsCount"], 1)

    def test_empty_substitutions_omit_the_count_field(self) -> None:
        # An empty search, not a failed one: code must not read the count blind.
        empty = self.recorded("substitutions")
        self.assertEqual(empty["ProductSubstitutes"], [])
        self.assertNotIn("ProductSubstitutesCount", empty)

    def test_substitutes_repeat_an_mpn_across_variations(self) -> None:
        # Merge keys on (MPN, manufacturer); DigiKey lists one row per variation.
        payload = self.recorded("substitutions_populated")
        substitutes = payload["ProductSubstitutes"]
        self.assertEqual(payload["ProductSubstitutesCount"], 52)

        numbers = [item["ManufacturerProductNumber"] for item in substitutes]
        self.assertGreater(len(numbers), len(set(numbers)))
        self.assertIn(
            "Parametric Equivalent", {item["SubstituteType"] for item in substitutes}
        )

    def test_a_substitute_carries_what_evidence_needs(self) -> None:
        first = self.recorded("substitutions_populated")["ProductSubstitutes"][0]
        for field in (
            "SubstituteType",
            "ManufacturerProductNumber",
            "Manufacturer",
            "DigiKeyProductNumber",
            "ProductUrl",
        ):
            self.assertIn(field, first)
        self.assertTrue(first["Manufacturer"]["Name"])

    def test_real_responses_omit_fields_the_swagger_allows(self) -> None:
        options = self.recorded("keyword_search")["FilterOptions"]
        self.assertNotIn("TopCategories", options)
        self.assertNotIn("MarketPlaceFilters", options)

    def test_recorded_payloads_pass_through_the_client_unchanged(self) -> None:
        recorded = self.recorded("substitutions_populated")
        client, _ = self.client(TOKEN_PAYLOAD, recorded)

        self.assertEqual(client.substitutions("GRM1885C1H330GA01D"), recorded)

    def test_not_found_body_is_the_documented_problem_shape(self) -> None:
        problem = self.recorded("not_found")
        self.assertEqual(problem["status"], 404)
        self.assertEqual(problem["title"], "Not Found")
        self.assertIn("W4-NO-SUCH-PART-0000", problem["detail"])


class SharedClientTests(unittest.TestCase):
    """One client, imported by both workstreams from the same module."""

    def test_both_call_sites_hold_the_same_class(self) -> None:
        from bom_scaffold.alternatives import discovery, finder
        from bom_scaffold.lifecycle import service, sources

        for module in (finder, discovery, service, sources):
            with self.subTest(module=module.__name__):
                self.assertIs(module.DigiKeyClient, DigiKeyClient)

    def test_the_one_client_carries_both_workstreams_methods(self) -> None:
        for name in (
            # W3: lookups, duplicate handling, change notices, stored login.
            "product_details",
            "product_change_notifications",
            "can_fetch_pcns",
            # W4: substitutes, filtered search, category filter options.
            "substitutions",
            "keyword_search",
            "category_filter_options",
        ):
            with self.subTest(method=name):
                self.assertTrue(hasattr(DigiKeyClient, name))


def _http_error(code: int) -> HTTPError:
    return HTTPError(
        "https://sandbox-api.digikey.com/products/v4/search/x", code, "error", None, None
    )


if __name__ == "__main__":
    unittest.main()
