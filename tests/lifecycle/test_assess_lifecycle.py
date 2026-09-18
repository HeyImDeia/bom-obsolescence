import unittest

from bom_scaffold.contracts import (
    Evidence, EvidenceResearchResult, Outcome,
)
from bom_scaffold.lifecycle.digikey import DigiKeyNoRecord
from bom_scaffold.lifecycle.service import _lookup_digikey, assess_lifecycle

from .test_lifecycle import NOW, FakeClient, mpn, product


def lookup(status="Active", **client_kwargs) -> Outcome[list[Evidence]]:
    """Run the real lookup core so assessment reads real DigiKey status claims."""
    if "details" not in client_kwargs and "error" not in client_kwargs:
        client_kwargs["details"] = product(ProductStatus={"Id": 1, "Status": status})
    counter = iter(range(1, 100))
    return _lookup_digikey(
        mpn(), FakeClient(**client_kwargs), NOW, lambda: f"ev_lookup_{next(counter)}"
    )


def research(findings: list[Evidence] | None = None) -> Outcome[EvidenceResearchResult]:
    findings = findings or []
    return {
        "status": "complete",
        "value": {
            "findings": findings,
            "conflicts": [],
            "missing_information": [],
            "limitations": [],
            "unresolved_questions": [],
            "identity_mismatches": [],
            "pcn_classifications": [],
        },
        "issues": [],
        "evidence": findings,
    }


def stock_finding() -> Evidence:
    return {
        "evidence_id": "ev_stock",
        "subject": mpn(),
        "claim": "DigiKey reports QuantityAvailable=0.",
        "source_locator": "https://www.digikey.com/example/ABC123",
        "publisher": "DigiKey",
        "retrieved_at": NOW,
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


class StatusLabelTests(unittest.TestCase):
    def assess(self, status, findings=None):
        outcome = assess_lifecycle(mpn(), lookup(status), research(findings))
        self.assertEqual(outcome["status"], "complete")
        assert outcome["value"] is not None
        return outcome, outcome["value"]

    def test_each_digikey_status_maps_to_label_state_and_risk(self):
        table = [
            ("Active", "ACTIVE", "known", "Low:"),
            ("Preliminary", "ACTIVE", "known", "Low:"),
            ("Not For New Designs", "NRND", "known", "Medium:"),
            ("Last Time Buy", "EOL", "known", "High:"),
            ("Obsolete", "OBSOLETE", "known", "High:"),
            ("Discontinued at Digi-Key", "UNKNOWN", "unknown", "Unknown:"),
        ]
        for status, label, state, risk in table:
            with self.subTest(status=status):
                _, result = self.assess(status)
                self.assertEqual(result["lifecycle_label"], label)
                self.assertEqual(result["state"], state)
                self.assertTrue(result["risk_summary"].startswith(risk), result["risk_summary"])
                self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])
                self.assertEqual(result["subject"], mpn())

    def test_status_matching_ignores_case(self):
        _, result = self.assess("not for new designs")
        self.assertEqual(result["lifecycle_label"], "NRND")

    def test_explanation_is_fixed_template_with_retrieval_date(self):
        _, result = self.assess("Not For New Designs")
        self.assertEqual(
            result["explanation"],
            "DigiKey lists this part as Not For New Designs (retrieved 2026-09-17).",
        )

    def test_preliminary_and_distributor_discontinuation_carry_notes(self):
        _, preliminary = self.assess("Preliminary")
        self.assertIn("not yet in full production", preliminary["explanation"])
        _, discontinued = self.assess("Discontinued at Digi-Key")
        self.assertIn("manufacturer may still make it", discontinued["risk_summary"])
        self.assertIn("only DigiKey stopped selling it", discontinued["explanation"])

    def test_unrecognized_status_is_unknown_with_issue_quoting_word(self):
        outcome, result = self.assess("Teleported")
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertEqual(result["state"], "unknown")
        self.assertTrue(result["risk_summary"].startswith("Unknown:"))
        issues = [i for i in outcome["issues"] if i["code"] == "lifecycle_status_unrecognized"]
        self.assertEqual(len(issues), 1)
        self.assertIn("'Teleported'", issues[0]["message"])
        self.assertEqual(issues[0]["evidence_ids"], ["ev_lookup_1"])

    def test_no_source_lists_part_is_completed_unknown(self):
        no_record = lookup(error=DigiKeyNoRecord("digikey_no_record", "not found"))
        outcome = assess_lifecycle(mpn(), no_record, research())
        self.assertEqual(outcome["status"], "complete")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertEqual(result["risk_summary"], "Unknown: no source lists this part.")
        self.assertEqual(result["evidence_ids"], [])
        self.assertIn("digikey_no_record", [i["code"] for i in outcome["issues"]])

    def test_stock_evidence_is_kept_but_never_cited(self):
        outcome, result = self.assess("Active", [stock_finding()])
        self.assertEqual(result["risk_summary"], "Low: DigiKey lists this part as Active.")
        self.assertNotIn("ev_stock", result["evidence_ids"])
        self.assertIn("ev_stock", [e["evidence_id"] for e in outcome["evidence"]])
        self.assertIn("ev_lookup_1", [e["evidence_id"] for e in outcome["evidence"]])

    def test_status_with_quote_in_name_is_read_back(self):
        _, result = self.assess("Maker's Choice")
        self.assertIn("Maker's Choice", result["risk_summary"])


if __name__ == "__main__":
    unittest.main()
