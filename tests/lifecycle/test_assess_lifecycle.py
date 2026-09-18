import unittest

from bom_scaffold.contracts import (
    Evidence, EvidenceResearchResult, Outcome, PartIdentity,
)
from bom_scaffold.lifecycle.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.evidence_researcher import failed
from bom_scaffold.lifecycle.service import (
    _lookup_digikey, assess_lifecycle, lookup_lifecycle,
)

from .test_lifecycle import NOW, FakeClient, mpn, product


def lookup(status="Active", **client_kwargs) -> Outcome[list[Evidence]]:
    """Run the real lookup core so assessment reads real DigiKey status claims."""
    if "details" not in client_kwargs and "error" not in client_kwargs:
        client_kwargs["details"] = product(ProductStatus={"Id": 1, "Status": status})
    counter = iter(range(1, 100))
    return _lookup_digikey(
        mpn(), FakeClient(**client_kwargs), NOW, lambda: f"ev_lookup_{next(counter)}"
    )


def research(
    findings: list[Evidence] | None = None, **gaps: list[str],
) -> Outcome[EvidenceResearchResult]:
    findings = findings or []
    return {
        "status": "complete",
        "value": {
            "findings": findings,
            "conflicts": [],
            "missing_information": gaps.get("missing_information", []),
            "limitations": gaps.get("limitations", []),
            "unresolved_questions": gaps.get("unresolved_questions", []),
            "identity_mismatches": [],
            "pcn_classifications": [],
        },
        "issues": [],
        "evidence": findings,
    }


def failed_lookup() -> Outcome[list[Evidence]]:
    return lookup(error=DigiKeyError("digikey_timeout", "DigiKey timed out."))


def failed_research() -> Outcome[EvidenceResearchResult]:
    return failed("evidence_researcher_timeout")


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


def researched_status(status: str) -> Evidence:
    return {
        **stock_finding(),
        "evidence_id": "ev_research_status",
        "claim": f"DigiKey reports ProductStatus={status!r}.",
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


class FailedAndMissingInputTests(unittest.TestCase):
    def codes(self, outcome):
        return [issue["code"] for issue in outcome["issues"]]

    def test_lookup_failed_research_complete_is_partial_with_lookup_issue(self):
        outcome = assess_lifecycle(mpn(), failed_lookup(), research())
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("digikey_timeout", self.codes(outcome))
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertEqual(result["state"], "unknown")
        self.assertTrue(result["risk_summary"].startswith("Unknown:"), result["risk_summary"])
        self.assertNotIn("no source lists", result["risk_summary"].casefold())
        self.assertNotIn("no source lists", result["explanation"].casefold())
        self.assertIn("DigiKey lookup failed", result["explanation"])

    def test_lookup_failed_answers_from_researched_digikey_status(self):
        outcome = assess_lifecycle(
            mpn(), failed_lookup(), research([researched_status("Obsolete")])
        )
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("digikey_timeout", self.codes(outcome))
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "OBSOLETE")
        self.assertEqual(result["evidence_ids"], ["ev_research_status"])

    def test_lookup_complete_research_failed_is_partial_with_research_issue(self):
        outcome = assess_lifecycle(mpn(), lookup("Last Time Buy"), failed_research())
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("evidence_researcher_timeout", self.codes(outcome))
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "EOL")
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])

    def test_partial_lookup_still_counts_as_worked(self):
        partial = lookup("Active", can_fetch_pcns=False)
        self.assertEqual(partial["status"], "partial")
        outcome = assess_lifecycle(mpn(), partial, failed_research())
        self.assertEqual(outcome["status"], "partial")
        assert outcome["value"] is not None
        self.assertEqual(outcome["value"]["lifecycle_label"], "ACTIVE")
        self.assertIn("digikey_pcn_not_configured", self.codes(outcome))
        self.assertIn("evidence_researcher_timeout", self.codes(outcome))

    def test_no_record_and_research_failed_does_not_claim_no_source(self):
        no_record = lookup(error=DigiKeyNoRecord("digikey_no_record", "not found"))
        outcome = assess_lifecycle(mpn(), no_record, failed_research())
        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertNotIn("no source lists", result["risk_summary"].casefold())
        self.assertIn("Evidence Researcher failed", result["explanation"])
        self.assertEqual(
            self.codes(outcome), ["digikey_no_record", "evidence_researcher_timeout"]
        )

    def test_both_failed_is_failed_with_all_issues(self):
        outcome = assess_lifecycle(mpn(), failed_lookup(), failed_research())
        self.assertEqual(outcome["status"], "failed")
        self.assertIsNone(outcome["value"])
        self.assertEqual(
            self.codes(outcome), ["digikey_timeout", "evidence_researcher_timeout"]
        )

    def test_unsupported_lookup_is_unsupported(self):
        subject: PartIdentity = {"kind": "other", "value": "XYZ", "namespace": None}
        unsupported = lookup_lifecycle(subject)
        self.assertEqual(unsupported["status"], "unsupported")
        outcome = assess_lifecycle(subject, unsupported, research())
        self.assertEqual(outcome["status"], "unsupported")
        self.assertIsNone(outcome["value"])
        self.assertIn("lifecycle_identity_unsupported", self.codes(outcome))

    def test_research_gaps_become_uncertainty_issues(self):
        gaps = research(
            unresolved_questions=["Has the manufacturer announced a last-time buy?"],
            missing_information=["No manufacturer lifecycle declaration."],
            limitations=["Manufacturer websites were not searched."],
        )
        outcome = assess_lifecycle(mpn(), lookup("Active"), gaps)
        self.assertEqual(outcome["status"], "complete")
        carried = [
            issue for issue in outcome["issues"]
            if issue["scope"] == "assess_lifecycle:ABC123"
        ]
        for text in (
            "Has the manufacturer announced a last-time buy?",
            "No manufacturer lifecycle declaration.",
            "Manufacturer websites were not searched.",
        ):
            with self.subTest(text=text):
                matches = [issue for issue in carried if text in issue["message"]]
                self.assertEqual(len(matches), 1, carried)
                self.assertEqual(matches[0]["kind"], "uncertainty")

    def test_partial_research_issues_are_carried(self):
        partial = research()
        partial["status"] = "partial"
        partial["issues"] = [
            {
                "kind": "operational",
                "code": "evidence_researcher_tool_failed",
                "message": "A source failed.",
                "scope": "invoke_evidence_researcher",
            }
        ]
        outcome = assess_lifecycle(mpn(), lookup("Active"), partial)
        self.assertEqual(outcome["status"], "complete")
        self.assertIn("evidence_researcher_tool_failed", self.codes(outcome))


if __name__ == "__main__":
    unittest.main()
