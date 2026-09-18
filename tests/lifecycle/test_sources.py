import unittest

from bom_scaffold.lifecycle.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources, DIGIKEY_SOURCE_HOSTS
from bom_scaffold.lifecycle.evidence_records import validate_records
from .test_evidence_researcher import NOW, subject
from .test_lifecycle import FakeClient, product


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


if __name__ == "__main__":
    unittest.main()
