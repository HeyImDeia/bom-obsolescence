import unittest

from bom_scaffold.contracts import PartIdentity
from bom_scaffold.lifecycle.digikey import (
    DigiKeyDuplicateProducts, DigiKeyError, DigiKeyNoRecord,
)
from bom_scaffold.lifecycle.evidence_records import validate_request
from bom_scaffold.lifecycle.service import _lookup_digikey, lookup_lifecycle


NOW = "2026-09-17T08:00:00+00:00"


def mpn() -> PartIdentity:
    return {"kind": "mpn", "value": "ABC123", "namespace": "Example Semi"}


def product(**overrides):
    value = {
        "ManufacturerProductNumber": "ABC123",
        "Manufacturer": {"Name": "Example Semi"},
        "ProductStatus": {"Id": 1, "Status": "Active"},
        "ProductUrl": "https://www.digikey.com/example/ABC123",
        "EndOfLife": False,
        "Discontinued": False,
        "ProductVariations": [{"DigiKeyProductNumber": "ABC123-ND"}],
    }
    value.update(overrides)
    return {"Product": value}


class FakeClient:
    def __init__(self, details=None, pcns=None, error=None, can_fetch_pcns=True):
        self.details = details if details is not None else product()
        self.pcns = pcns if pcns is not None else {
            "DigiKeyPartNumber": "ABC123-ND",
            "ProductChangeNotifications": [],
        }
        self.error = error
        self.can_fetch_pcns = can_fetch_pcns
        self.pcn_calls: list[str] = []

    def product_details(self, product_number):
        if self.error:
            raise self.error
        return self.details

    def product_change_notifications(self, digikey_product_number):
        self.pcn_calls.append(digikey_product_number)
        return self.pcns


def search_hit(mpn_value, manufacturer_id, name):
    return {
        "ManufacturerProductNumber": mpn_value,
        "Manufacturer": {"Id": manufacturer_id, "Name": name},
    }


# Shape of DigiKey's live keyword search for LM358DR on 2026-09-18.
LM358DR_SEARCH = {
    "ExactMatches": [
        search_hit("LM358DR", 296, "Texas Instruments"),
        search_hit("LM358DR", 846, "Rohm Semiconductor"),
    ],
    "Products": [
        search_hit("LM358DR2G", 488, "onsemi"),
        search_hit("LM358DR", 296, "Texas Instruments"),
        search_hit("LM358DR", 846, "Rohm Semiconductor"),
    ],
}


class DuplicateClient(FakeClient):
    """productdetails needs a manufacturer ID; keyword search lists the choices."""

    def __init__(self, search=None, search_error=None, **kwargs):
        super().__init__(**kwargs)
        self.search = search if search is not None else LM358DR_SEARCH
        self.search_error = search_error
        self.details_calls = []
        self.searches = []

    def product_details(self, product_number, manufacturer_id=None):
        self.details_calls.append((product_number, manufacturer_id))
        if manufacturer_id is None:
            raise DigiKeyDuplicateProducts("digikey_duplicate_products", "duplicate")
        return self.details

    def keyword_search(self, keywords):
        self.searches.append(keywords)
        if self.search_error:
            raise self.search_error
        return self.search


class LookupLifecycleTests(unittest.TestCase):
    def lookup(self, subject=None, client=None):
        counter = iter(range(20))
        return _lookup_digikey(
            subject or mpn(),
            client or FakeClient(),
            NOW,
            evidence_id_factory=lambda: f"ev_test_{next(counter)}",
        )

    def test_exact_active_mpn_returns_complete_sourced_evidence(self):
        result = self.lookup()

        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["issues"], [])
        self.assertEqual(len(result["value"]), 1)
        status = result["value"][0]
        self.assertIn("ProductStatus='Active'", status["claim"])
        self.assertEqual(status["retrieved_at"], NOW)
        self.assertEqual(status["source_locator"], "https://www.digikey.com/example/ABC123")

    def test_status_is_preserved_for_later_interpretation(self):
        details = product(
            ProductStatus={"Id": 5, "Status": "Not For New Designs"},
            DateLastBuyChance="2027-01-31T00:00:00Z",
        )

        result = self.lookup(client=FakeClient(details=details))

        self.assertEqual(result["status"], "complete")
        self.assertIn("Not For New Designs", result["value"][0]["claim"])
        self.assertIn("DateLastBuyChance", result["value"][0]["claim"])

    def test_different_manufacturer_is_rejected(self):
        details = product(Manufacturer={"Name": "Different Manufacturer"})

        result = self.lookup(client=FakeClient(details=details))

        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["value"])
        self.assertEqual(result["issues"][0]["code"], "digikey_identity_mismatch")

    def test_no_record_is_completed_coverage_gap(self):
        error = DigiKeyNoRecord("digikey_no_record", "not found")

        result = self.lookup(client=FakeClient(error=error))

        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["value"], [])
        self.assertEqual(result["issues"][0]["code"], "digikey_no_record")

    def test_rate_limit_is_operational_failure(self):
        error = DigiKeyError("digikey_rate_limited", "DigiKey's request limit was reached.")

        result = self.lookup(client=FakeClient(error=error))

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["issues"][0]["kind"], "operational")
        self.assertEqual(result["evidence"], [])

    def test_missing_source_url_does_not_emit_status_claim(self):
        result = self.lookup(client=FakeClient(details=product(ProductUrl=None)))

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["value"], [])
        self.assertIn("digikey_source_missing", {issue["code"] for issue in result["issues"]})

    def test_missing_three_legged_token_is_visible_partial_result(self):
        result = self.lookup(client=FakeClient(can_fetch_pcns=False))

        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["value"]), 1)
        self.assertEqual(result["issues"][0]["code"], "digikey_pcn_not_configured")

    def test_pcns_require_url_and_date_and_are_deduplicated(self):
        pcn = {
            "PcnChangeDate": "2025-04-10T00:00:00Z",
            "PcnType": "PCN End of Life",
            "PcnDescription": "Last-time-buy notice",
            "PcnLink": "https://media.digikey.com/pcn/example.pdf",
        }
        client = FakeClient(
            pcns={
                "DigiKeyPartNumber": "ABC123-ND",
                "ProductChangeNotifications": [pcn, dict(pcn), {"PcnType": "Incomplete"}],
            }
        )

        result = self.lookup(client=client)

        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["value"]), 2)
        self.assertEqual(result["value"][1]["published_on"], "2025-04-10T00:00:00Z")
        self.assertEqual(result["issues"][0]["code"], "digikey_pcn_incomplete")

    def pcn_lookup(self, *notifications):
        return self.lookup(client=FakeClient(pcns={
            "DigiKeyPartNumber": "ABC123-ND",
            "ProductChangeNotifications": list(notifications),
        }))

    def assert_research_accepts(self, result):
        request = {"subject": mpn(), "lookup": result, "known_evidence": [], "questions": []}
        validate_request(request)

    def test_pcn_dates_become_iso_or_explicitly_unknown(self):
        def pcn(number, change_date):
            return {"PcnChangeDate": change_date, "PcnType": "PCN",
                    "PcnLink": f"https://media.digikey.com/pcn/{number}.pdf"}

        result = self.pcn_lookup(
            pcn(1, "2025-04-10"), pcn(2, "2025-04-10T00:00:00"), pcn(3, "4/10/2025")
        )

        dates = [evidence["published_on"] for evidence in result["value"][1:]]
        self.assertEqual(dates, ["2025-04-10", "2025-04-10", None])
        self.assertEqual(len(result["value"][1]["limitations"]), 1)
        self.assertIn("no timezone", result["value"][2]["limitations"][1])
        self.assertIn("'4/10/2025' is not ISO 8601", result["value"][3]["limitations"][1])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["issues"][0]["code"], "digikey_pcn_date_unrecognized")
        self.assert_research_accepts(result)

    def test_oversized_pcn_description_is_flagged_not_cut(self):
        result = self.pcn_lookup({
            "PcnChangeDate": "2025-04-10T00:00:00Z", "PcnType": "PCN End of Life",
            "PcnDescription": "Long notice text. " * 60,
            "PcnLink": "https://media.digikey.com/pcn/long.pdf",
        })

        pcn = result["value"][1]
        self.assertEqual(pcn["claim"], "DigiKey published a product change notification: PCN End of Life.")
        self.assertIn("too long", pcn["limitations"][1])
        self.assert_research_accepts(result)

    def test_many_malformed_pcns_produce_one_issue(self):
        result = self.pcn_lookup(*[{"PcnType": "Incomplete"}] * 30)

        self.assertEqual([issue["code"] for issue in result["issues"]], ["digikey_pcn_incomplete"])
        self.assertIn("and 10 more", result["issues"][0]["message"])
        self.assert_research_accepts(result)

    def test_unrecognized_status_is_preserved_but_partial(self):
        result = self.lookup(
            client=FakeClient(details=product(ProductStatus={"Status": "Mystery"}))
        )

        self.assertEqual(result["status"], "partial")
        self.assertIn("Mystery", result["value"][0]["claim"])
        self.assertEqual(result["issues"][0]["code"], "digikey_status_unrecognized")

    def lm358(self, namespace="Texas Instruments"):
        return {"kind": "mpn", "value": "LM358DR", "namespace": namespace}

    def ti_details(self):
        return product(
            ManufacturerProductNumber="LM358DR",
            Manufacturer={"Id": 296, "Name": "Texas Instruments"},
        )

    def test_duplicate_mpn_resolves_by_manufacturer_name_ignoring_case(self):
        client = DuplicateClient(details=self.ti_details())

        result = self.lookup(self.lm358("texas instruments"), client)

        self.assertEqual(result["status"], "complete")
        self.assertEqual(client.searches, ["LM358DR"])
        self.assertEqual(client.details_calls, [("LM358DR", None), ("LM358DR", 296)])
        self.assertIn("ProductStatus='Active'", result["value"][0]["claim"])

    def test_duplicate_mpn_resolves_w2_canonical_names(self):
        # W2 sends "TI" -> "Texas Instruments" and "Rohm Semiconductor" -> "Rohm".
        for namespace, expected_id in (("TI", 296), ("Rohm", 846)):
            with self.subTest(namespace=namespace):
                client = DuplicateClient(details=self.ti_details())
                self.lookup(self.lm358(namespace), client)
                self.assertEqual(client.details_calls[-1], ("LM358DR", expected_id))

    def test_identity_check_accepts_digikey_spelling_of_canonical_name(self):
        subject = {"kind": "mpn", "value": "ABC123", "namespace": "Microchip"}
        details = product(Manufacturer={"Name": "Microchip Technology"})

        result = self.lookup(subject, FakeClient(details=details))

        self.assertEqual(result["status"], "complete")

    def test_duplicate_mpn_prefers_owner_listing_over_acquired_brand(self):
        # Live ATMEGA328P-PU search, 2026-09-18: "Atmel" is Rochester Electronics stock.
        search = {"ExactMatches": [
            search_hit("ATMEGA328P-PU", 150, "Microchip Technology"),
            search_hit("ATMEGA328P-PU", 313, "Atmel"),
        ]}
        details = product(
            ManufacturerProductNumber="ATMEGA328P-PU",
            Manufacturer={"Id": 150, "Name": "Microchip Technology"},
        )
        client = DuplicateClient(search=search, details=details)
        subject = {"kind": "mpn", "value": "ATMEGA328P-PU", "namespace": "Microchip"}

        result = self.lookup(subject, client)

        self.assertEqual(result["status"], "complete")
        self.assertEqual(client.details_calls[-1], ("ATMEGA328P-PU", 150))

    def test_duplicate_mpn_without_matching_manufacturer_is_ambiguous(self):
        client = DuplicateClient(details=self.ti_details())

        result = self.lookup(self.lm358("Analog Devices"), client)

        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["value"])
        issue = result["issues"][0]
        self.assertEqual(issue["code"], "digikey_product_ambiguous")
        self.assertEqual(issue["kind"], "uncertainty")
        self.assertIn("Rohm Semiconductor, Texas Instruments", issue["message"])
        self.assertNotIn("onsemi", issue["message"])
        self.assertEqual(client.details_calls, [("LM358DR", None)])

    def test_duplicate_mpn_with_two_matching_ids_is_ambiguous(self):
        search = {"ExactMatches": [
            search_hit("LM358DR", 296, "Texas Instruments"),
            search_hit("LM358DR", 999, "TEXAS INSTRUMENTS"),
        ]}
        client = DuplicateClient(search=search)

        result = self.lookup(self.lm358(), client)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["issues"][0]["code"], "digikey_product_ambiguous")
        self.assertIn("several", result["issues"][0]["message"])

    def test_duplicate_without_manufacturer_namespace_is_ambiguous(self):
        subject = {"kind": "distributor", "value": "LM358DR", "namespace": "DigiKey"}
        client = DuplicateClient()

        result = self.lookup(subject, client)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["issues"][0]["code"], "digikey_product_ambiguous")
        self.assertEqual(client.searches, [])

    def test_keyword_search_failure_is_operational(self):
        error = DigiKeyError("digikey_rate_limited", "DigiKey's request limit was reached.")
        client = DuplicateClient(search_error=error)

        result = self.lookup(self.lm358(), client)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["issues"][0]["kind"], "operational")
        self.assertEqual(result["issues"][0]["code"], "digikey_rate_limited")

    def test_public_boundary_rejects_unsupported_distributor(self):
        subject = {"kind": "distributor", "value": "123", "namespace": "OtherCo"}

        result = lookup_lifecycle(subject)

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["issues"][0]["code"], "lifecycle_distributor_unsupported")


class LightCheckTests(unittest.TestCase):
    """include_notices=False: no PCN call, so none of the 50-per-window quota."""

    def lookup(self, client, *, include_notices=False, subject=None):
        counter = iter(range(20))
        return _lookup_digikey(
            subject or mpn(),
            client,
            NOW,
            lambda: f"ev_test_{next(counter)}",
            include_notices=include_notices,
        )

    def test_full_check_still_requests_the_change_notices(self):
        client = FakeClient()

        result = self.lookup(client, include_notices=True)

        self.assertEqual(client.pcn_calls, ["ABC123-ND"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["issues"], [])

    def test_light_check_makes_no_pcn_request(self):
        client = FakeClient()

        result = self.lookup(client)

        self.assertEqual(client.pcn_calls, [])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([issue["code"] for issue in result["issues"]], ["digikey_pcn_skipped"])
        self.assertIn("change notices not checked", result["issues"][0]["message"])

    def test_light_check_keeps_the_digikey_status_evidence(self):
        result = self.lookup(FakeClient())

        self.assertEqual(len(result["value"]), 1)
        self.assertIn("ProductStatus='Active'", result["value"][0]["claim"])

    def test_light_check_leaves_listed_notices_unread(self):
        client = FakeClient(pcns={
            "DigiKeyPartNumber": "ABC123-ND",
            "ProductChangeNotifications": [{
                "PcnChangeDate": "2025-04-10", "PcnType": "PCN End of Life",
                "PcnLink": "https://media.digikey.com/pcn/example.pdf",
            }],
        })

        result = self.lookup(client)

        self.assertEqual(client.pcn_calls, [])
        self.assertEqual(len(result["value"]), 1)

    def test_light_check_needs_no_digikey_user_login(self):
        client = FakeClient(can_fetch_pcns=False)

        result = self.lookup(client)

        self.assertEqual([issue["code"] for issue in result["issues"]], ["digikey_pcn_skipped"])

    def test_light_check_without_a_pcn_product_number_says_nothing_more(self):
        client = FakeClient(details=product(ProductVariations=[]))

        result = self.lookup(client)

        self.assertEqual([issue["code"] for issue in result["issues"]], ["digikey_pcn_skipped"])

    def test_light_check_keeps_the_other_lookup_issues(self):
        client = FakeClient(details=product(ProductStatus={"Status": "Mystery"}))

        result = self.lookup(client)

        self.assertEqual(
            [issue["code"] for issue in result["issues"]],
            ["digikey_status_unrecognized", "digikey_pcn_skipped"],
        )

    def test_public_boundary_takes_the_keyword(self):
        subject = {"kind": "distributor", "value": "123", "namespace": "OtherCo"}

        result = lookup_lifecycle(subject, include_notices=False)

        self.assertEqual(result["status"], "unsupported")


if __name__ == "__main__":
    unittest.main()
