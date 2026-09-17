import unittest

from bom_scaffold.contracts import PartIdentity
from bom_scaffold.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle import _lookup_digikey, lookup_lifecycle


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
