import unittest

from bom_scaffold.contracts import PartIdentity
from bom_scaffold.lifecycle.digikey import DigiKeyError, DigiKeyNoRecord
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

    def product_details(self, product_number):
        if self.error:
            raise self.error
        return self.details

    def product_change_notifications(self, digikey_product_number):
        return self.pcns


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

    def test_public_boundary_rejects_unsupported_distributor(self):
        subject = {"kind": "distributor", "value": "123", "namespace": "OtherCo"}

        result = lookup_lifecycle(subject)

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["issues"][0]["code"], "lifecycle_distributor_unsupported")


if __name__ == "__main__":
    unittest.main()
