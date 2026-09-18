import unittest

from bom_scaffold.lifecycle.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources, DIGIKEY_SOURCE_HOSTS
from bom_scaffold.lifecycle.evidence_records import validate_records
from .test_evidence_researcher import NOW, subject
from .test_lifecycle import DuplicateClient, FakeClient, product


class LifecycleSourceTests(unittest.TestCase):
    def source(self, details=None, error=None):
        return DigiKeyLifecycleSources(FakeClient(details=details, error=error), clock=lambda: NOW)

    def test_live_fields_are_separated_and_timed_in_python(self):
        batch = self.source(product(QuantityAvailable=123))(subject())
        records = validate_records(batch, DIGIKEY_SOURCE_HOSTS)
        self.assertEqual([r["category"] for r in records], ["lifecycle", "availability"])
        self.assertEqual(records[0]["lifecycle_status"], "Active")
        self.assertIsNone(records[1]["lifecycle_status"])
        self.assertEqual(records[0]["retrieved_at"], NOW)
        self.assertIsNone(records[0]["published_on"])
        self.assertIsNone(records[0]["effective_on"])

    def test_provider_mismatch_is_preserved_for_runtime_validation(self):
        batch = self.source(product(ManufacturerProductNumber="ABC124"))(subject())
        self.assertEqual(batch.records[0]["subject"]["value"], "ABC124")

    def test_no_record_and_provider_failure_are_distinct_and_safe(self):
        empty = self.source(error=DigiKeyNoRecord("digikey_no_record", "PRIVATE"))(subject())
        failed = self.source(error=DigiKeyError("digikey_rate_limited", "PRIVATE"))(subject())
        self.assertEqual(empty.failure_codes, [])
        self.assertEqual(failed.failure_codes, ["evidence_researcher_tool_failed"])
        self.assertNotIn("PRIVATE", repr(failed))

    def test_stock_only_does_not_create_lifecycle_claim(self):
        batch = self.source(product(ProductStatus=None, QuantityAvailable=0))(subject())
        self.assertEqual(len(batch.records), 1)
        self.assertEqual(batch.records[0]["category"], "availability")
        self.assertIsNone(batch.records[0]["lifecycle_status"])


    def lm358(self, namespace):
        return {"kind": "mpn", "value": "LM358DR", "namespace": namespace}

    def ti_details(self):
        return product(ManufacturerProductNumber="LM358DR", Manufacturer={"Id": 296, "Name": "Texas Instruments"})

    def test_duplicate_mpn_is_resolved_by_manufacturer_name(self):
        client = DuplicateClient(details=self.ti_details(), can_fetch_pcns=False)
        batch = DigiKeyLifecycleSources(client, clock=lambda: NOW)(self.lm358("Texas Instruments"))
        self.assertEqual(client.details_calls, [("LM358DR", None), ("LM358DR", 296)])
        self.assertEqual(batch.failure_codes, [])
        self.assertEqual(batch.records[0]["subject"], self.lm358("Texas Instruments"))
        validate_records(batch, DIGIKEY_SOURCE_HOSTS)

    def test_duplicate_mpn_without_a_matching_manufacturer_is_ambiguous_not_failed(self):
        client = DuplicateClient(details=self.ti_details())
        batch = DigiKeyLifecycleSources(client, clock=lambda: NOW)(self.lm358("Analog Devices"))
        self.assertEqual((batch.records, batch.failure_codes, batch.notices), ([], [], []))
        self.assertIn("several manufacturers", batch.limitations[-1])
        self.assertLessEqual(len(batch.limitations[-1]), 240)
        self.assertEqual(client.details_calls, [("LM358DR", None)])

    def test_duplicate_search_failure_is_a_tool_failure(self):
        client = DuplicateClient(search_error=DigiKeyError("digikey_unavailable", "PRIVATE"))
        batch = DigiKeyLifecycleSources(client, clock=lambda: NOW)(self.lm358("Texas Instruments"))
        self.assertEqual(batch.failure_codes, ["evidence_researcher_tool_failed"])
        self.assertNotIn("PRIVATE", repr(batch))

    def test_canonical_manufacturer_name_keeps_the_requested_subject(self):
        requested = {"kind": "mpn", "value": "ATMEGA328P-PU", "namespace": "Microchip"}
        details = product(ManufacturerProductNumber="ATMEGA328P-PU", Manufacturer={"Name": "Microchip Technology"})
        batch = DigiKeyLifecycleSources(FakeClient(details=details, can_fetch_pcns=False), clock=lambda: NOW)(requested)
        self.assertEqual(batch.records[0]["subject"], requested)
        self.assertIn("DigiKey names the manufacturer 'Microchip Technology' and the part 'ATMEGA328P-PU'.",
                      batch.limitations)

    def test_different_manufacturer_stays_a_mismatch(self):
        details = product(Manufacturer={"Name": "Rohm Semiconductor"})
        batch = self.source(details)(subject())
        self.assertEqual(batch.records[0]["subject"]["namespace"], "Rohm Semiconductor")


if __name__ == "__main__":
    unittest.main()
