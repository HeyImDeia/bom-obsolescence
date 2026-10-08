from datetime import date
import json
import unittest

from bom_scaffold.contracts import (
    Evidence, EvidenceResearchResult, Outcome, PartIdentity, PcnClassification,
)
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.evidence_researcher import failed
from bom_scaffold.lifecycle.service import (
    _lookup_digikey, assess_lifecycle, lookup_lifecycle, research_if_needed,
)

from .test_lifecycle import NOW, FakeClient, mpn, product


def lookup(
    status="Active", *, include_notices=True, **client_kwargs,
) -> Outcome[list[Evidence]]:
    """Run the real lookup core so assessment reads real DigiKey status claims."""
    if "details" not in client_kwargs and "error" not in client_kwargs:
        client_kwargs["details"] = product(ProductStatus={"Id": 1, "Status": status})
    counter = iter(range(1, 100))
    return _lookup_digikey(
        mpn(), FakeClient(**client_kwargs), NOW, lambda: f"ev_lookup_{next(counter)}",
        include_notices=include_notices,
    )


def research(
    findings: list[Evidence] | None = None,
    classifications: list[PcnClassification] | None = None,
    mismatches: list[str] | None = None,
    **gaps: list[str],
) -> Outcome[EvidenceResearchResult]:
    findings = findings or []
    return {
        "status": "complete",
        "value": {
            "findings": findings,
            "conflicts": gaps.get("conflicts", []),
            "missing_information": gaps.get("missing_information", []),
            "limitations": gaps.get("limitations", []),
            "unresolved_questions": gaps.get("unresolved_questions", []),
            "identity_mismatches": mismatches or [],
            "pcn_classifications": classifications or [],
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


WRONG_PART_URL = "https://www.digikey.com/example/ABC123-OTHER"


def wrong_part_status(status: str = "Obsolete") -> Evidence:
    """A status record the researcher flagged as describing a different part."""
    return {
        **researched_status(status),
        "evidence_id": "ev_wrong_part",
        "subject": {"kind": "mpn", "value": "ABC123", "namespace": "Other Semi"},
        "source_locator": WRONG_PART_URL,
    }


def mismatch_text(locator: str = WRONG_PART_URL) -> str:
    """Same shape as the Evidence Researcher's identity_mismatches strings."""
    other = {"kind": "mpn", "value": "ABC123", "namespace": "Other Semi"}
    return (
        f"src_1: source subject {json.dumps(other, sort_keys=True)} differs from "
        f"the requested subject. Source: {locator}"
    )


class StatusLabelTests(unittest.TestCase):
    def assess(self, status, findings=None, expected="complete"):
        outcome = assess_lifecycle(mpn(), lookup(status), research(findings))
        self.assertEqual(outcome["status"], expected)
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
            ("Discontinued at DigiKey", "UNKNOWN", "unknown", "Unknown:"),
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
        # The lookup flags the unknown word too, so its outcome (and this one) is partial.
        outcome, result = self.assess("Teleported", expected="partial")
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
        _, result = self.assess("Maker's Choice", expected="partial")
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
            conflicts=["Source status disagreement: ev_a reports Obsolete; ev_b reports Active."],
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
            "Source status disagreement: ev_a reports Obsolete; ev_b reports Active.",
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
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("evidence_researcher_tool_failed", self.codes(outcome))

    def test_partial_lookup_with_complete_research_is_partial(self):
        partial = lookup("Active", can_fetch_pcns=False)
        self.assertEqual(partial["status"], "partial")
        outcome = assess_lifecycle(mpn(), partial, research())
        self.assertEqual(outcome["status"], "partial")
        assert outcome["value"] is not None
        self.assertEqual(outcome["value"]["lifecycle_label"], "ACTIVE")

    def test_both_partial_is_partial(self):
        partial_research = research()
        partial_research["status"] = "partial"
        outcome = assess_lifecycle(
            mpn(), lookup("Active", can_fetch_pcns=False), partial_research
        )
        self.assertEqual(outcome["status"], "partial")

    def test_research_skipped_on_purpose_after_complete_lookup_is_complete(self):
        complete = lookup("Active")
        skipped = research_if_needed(mpn(), complete)
        self.assertEqual(skipped["status"], "not_attempted")
        outcome = assess_lifecycle(mpn(), complete, skipped)
        self.assertEqual(outcome["status"], "complete")

    def test_research_not_attempted_after_partial_lookup_is_partial(self):
        skipped = research_if_needed(mpn(), lookup("Active"))
        outcome = assess_lifecycle(mpn(), lookup("Active", can_fetch_pcns=False), skipped)
        self.assertEqual(outcome["status"], "partial")

    def test_raw_field_names_are_not_reported_as_gaps(self):
        gaps = research(
            missing_information=[
                "lifecycle_status", " manufacturer_lifecycle_declaration ",
                "last_time_buy_date.", "No manufacturer lifecycle declaration.",
            ],
            unresolved_questions=["pcn_classifications"],
            limitations=["digikey_pcn_list"],
        )
        outcome = assess_lifecycle(mpn(), lookup("Active"), gaps)
        messages = [
            issue["message"] for issue in outcome["issues"]
            if issue["scope"] == "assess_lifecycle:ABC123"
        ]
        self.assertEqual(messages, ["Missing information: No manufacturer lifecycle declaration."])

    def test_lookup_message_echoed_as_gap_is_dropped(self):
        partial = lookup("Active", can_fetch_pcns=False)
        echo = partial["issues"][0]["message"]
        gaps = research(
            unresolved_questions=[echo, f"  {echo.upper().rstrip('.')}  ", "Is a successor listed?"],
            missing_information=[echo],
            limitations=[echo],
        )
        outcome = assess_lifecycle(mpn(), partial, gaps)
        self.assertEqual(sum(echo in issue["message"] for issue in outcome["issues"]), 1)
        self.assertIn(
            "Unresolved question: Is a successor listed?",
            [issue["message"] for issue in outcome["issues"]],
        )


# Quotes and dates from the recorded notices in tests/data/lifecycle/pcn/.
DESIGN_QUOTE = "Texas Instruments is pleased to announce a design change for NE555 Timer Devices."
EOL_QUOTE = (
    "Texas Instruments, Incorporated (TI) is announcing the discontinuance of select dual row "
    "leadframe packaged devices."
)


def notice(evidence_id, claim, published_on, publisher="Texas Instruments", link="PCN.pdf") -> Evidence:
    return {
        "evidence_id": evidence_id,
        "subject": mpn(),
        "claim": claim,
        "source_locator": f"https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/{link}",
        "publisher": publisher,
        "retrieved_at": NOW,
        "published_on": published_on,
        "effective_on": None,
        "limitations": [],
    }


def ne555p_design_change() -> tuple[Evidence, PcnClassification]:
    """NE555P, PCN20260326003.1: the 2026 design change."""
    claim = (
        "Texas Instruments PCN 20260326003.1 (PCN date 2026-03-27): design_or_part_change. "
        f'Quote: "{DESIGN_QUOTE}"'
    )
    return (
        notice("ev_ne555p_2026", claim, "2026-03-27", link="8924/PCN20260326003.1.pdf"),
        {"evidence_id": "ev_ne555p_2026", "category": "design_or_part_change", "quote": DESIGN_QUOTE},
    )


def lm3914_discontinuance() -> tuple[Evidence, PcnClassification]:
    """LM3914N-1/NOPB, PCN20171214001: TI's product discontinuance notice."""
    claim = f'Texas Instruments PCN 20171214001 (PCN date 2017-12-19): end_of_life. Quote: "{EOL_QUOTE}"'
    return (
        notice("ev_lm3914_pdn", claim, "2017-12-19", link="43/PCN20171214001.pdf"),
        {"evidence_id": "ev_lm3914_pdn", "category": "end_of_life", "quote": EOL_QUOTE},
    )


def lm3914_documentless() -> tuple[Evidence, PcnClassification]:
    """LM3914N-1/NOPB: DigiKey's EOL entry with PcnLink UNKNOWN, so nothing to quote."""
    claim = (
        "DigiKey PCN without description (PCN date unknown): end_of_life per DigiKey PcnType "
        "'PCN Obsolescence/EOL'; no notice document was available."
    )
    return (
        notice("ev_lm3914_nodoc", claim, None, publisher="DigiKey", link="UNKNOWN"),
        {"evidence_id": "ev_lm3914_nodoc", "category": "end_of_life", "quote": None},
    )


def pic16f84a_unclear() -> tuple[Evidence, PcnClassification]:
    """PIC16F84A, DSNO-17TVWI575: the live run whose quote failed verification."""
    claim = "Microchip Technology PCN DSNO-17TVWI575 (PCN date 2026-04-11): unclear. No verified quote."
    return (
        notice("ev_pic_fab", claim, "2026-04-11", publisher="Microchip Technology",
               link="8926/DSNO-17TVWI575-Final.pdf"),
        {"evidence_id": "ev_pic_fab", "category": "unclear", "quote": None},
    )


class ChangeNoticeTests(unittest.TestCase):
    def assess(self, status, *notices, research_outcome=None, expected="complete"):
        findings = [finding for finding, _ in notices]
        classifications = [classification for _, classification in notices]
        outcome = assess_lifecycle(
            mpn(), lookup(status), research_outcome or research(findings, classifications)
        )
        self.assertEqual(outcome["status"], expected)
        assert outcome["value"] is not None
        return outcome, outcome["value"]

    def test_verified_eol_notice_overrides_active(self):
        _, result = self.assess("Active", lm3914_discontinuance())
        self.assertEqual(result["lifecycle_label"], "EOL")
        self.assertEqual(result["state"], "known")
        self.assertEqual(
            result["risk_summary"],
            "High: 1 end-of-life notice (2017-12-19); also DigiKey lists this part as Active.",
        )
        self.assertIn("ev_lm3914_pdn", result["evidence_ids"])
        self.assertIn(EOL_QUOTE, result["explanation"])
        self.assertIn("2017-12-19", result["explanation"])

    def test_verified_eol_keeps_worse_digikey_label(self):
        _, obsolete = self.assess("Obsolete", lm3914_discontinuance())
        self.assertEqual(obsolete["lifecycle_label"], "OBSOLETE")
        self.assertTrue(obsolete["risk_summary"].startswith("High: DigiKey lists this part as Obsolete;"))
        _, nrnd = self.assess("Not For New Designs", lm3914_discontinuance())
        self.assertEqual(nrnd["lifecycle_label"], "EOL")
        _, unknown = self.assess("Discontinued at Digi-Key", lm3914_discontinuance())
        self.assertEqual((unknown["lifecycle_label"], unknown["state"]), ("EOL", "known"))
        self.assertTrue(unknown["risk_summary"].startswith("High: 1 end-of-life notice"))

    def test_eol_notice_without_quote_conflicts_with_active(self):
        _, result = self.assess("Active", lm3914_documentless())
        self.assertEqual(result["state"], "conflicting")
        self.assertIsNone(result["lifecycle_label"])
        self.assertEqual(
            result["risk_summary"],
            "High: 1 end-of-life notice without a verified quote (date unknown), "
            "check this notice by hand; also DigiKey lists this part as Active.",
        )
        self.assertIn("DigiKey lists this part as Active", result["explanation"])
        self.assertIn("no verified quote", result["explanation"])
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1", "ev_lm3914_nodoc"])

    def test_unquoted_eol_agrees_with_other_eol_evidence(self):
        _, both = self.assess("Active", lm3914_discontinuance(), lm3914_documentless())
        self.assertEqual((both["state"], both["lifecycle_label"]), ("known", "EOL"))
        self.assertEqual(
            both["risk_summary"],
            "High: 1 end-of-life notice (2017-12-19); also 1 end-of-life notice without "
            "a verified quote (date unknown), DigiKey lists this part as Active.",
        )
        _, obsolete = self.assess("Obsolete", lm3914_documentless())
        self.assertEqual((obsolete["state"], obsolete["lifecycle_label"]), ("known", "OBSOLETE"))

    def test_design_change_leaves_label_and_joins_risk_sentence(self):
        _, result = self.assess("Active", ne555p_design_change())
        self.assertEqual((result["state"], result["lifecycle_label"]), ("known", "ACTIVE"))
        self.assertEqual(
            result["risk_summary"],
            "Low: DigiKey lists this part as Active; also 1 design change (2026-03-27), check the datasheet.",
        )
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1", "ev_ne555p_2026"])
        self.assertEqual(
            result["explanation"],
            "DigiKey lists this part as Active (retrieved 2026-09-17). "
            "Texas Instruments change notice dated 2026-03-27 reports a design or part change: "
            f'"{DESIGN_QUOTE}"',
        )

    def test_unclear_notice_raises_low_to_medium(self):
        _, result = self.assess("Active", pic16f84a_unclear())
        self.assertEqual(result["lifecycle_label"], "ACTIVE")
        self.assertEqual(
            result["risk_summary"],
            "Medium: 1 unclear change notice (2026-04-11), check this notice by hand; "
            "also DigiKey lists this part as Active.",
        )
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1", "ev_pic_fab"])

    def test_unclear_notice_does_not_lower_high_or_unknown(self):
        _, obsolete = self.assess("Obsolete", pic16f84a_unclear())
        self.assertTrue(obsolete["risk_summary"].startswith("High: DigiKey lists this part as Obsolete;"))
        _, unknown = self.assess("Discontinued at Digi-Key", pic16f84a_unclear())
        self.assertTrue(unknown["risk_summary"].startswith("Unknown: DigiKey stopped selling"))
        self.assertEqual((unknown["state"], unknown["lifecycle_label"]), ("unknown", "UNKNOWN"))

    def test_several_warnings_name_the_most_serious_then_count_the_rest(self):
        _, result = self.assess("Not For New Designs", ne555p_design_change(), pic16f84a_unclear())
        self.assertEqual(result["lifecycle_label"], "NRND")
        self.assertEqual(
            result["risk_summary"],
            "Medium: DigiKey lists this part as Not For New Designs; "
            "also 1 unclear notice to check by hand, 1 design change (2026-03-27), check the datasheet.",
        )
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1", "ev_ne555p_2026", "ev_pic_fab"])

    def test_notices_of_one_kind_are_counted_with_dates(self):
        second = notice("ev_ne555p_2025", "Texas Instruments PCN 20250212004.1 (PCN date 2025-02-12): "
                        "design_or_part_change. No verified quote.", "2025-02-12")
        _, result = self.assess("Active", ne555p_design_change(), (
            second, {"evidence_id": "ev_ne555p_2025", "category": "design_or_part_change", "quote": None}))
        self.assertIn("also 2 design changes (2026-03-27, 2025-02-12), check the datasheet.",
                      result["risk_summary"])

    def test_classification_without_matching_finding_is_ignored(self):
        finding, classification = ne555p_design_change()
        _, result = self.assess("Active", research_outcome=research([], [classification]))
        self.assertEqual(result["risk_summary"], "Low: DigiKey lists this part as Active.")
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])

    def test_missing_classifications_or_failed_research_mean_no_notices(self):
        finding, _ = lm3914_discontinuance()
        without = research([finding])
        assert without["value"] is not None
        del without["value"]["pcn_classifications"]
        _, result = self.assess("Active", research_outcome=without)
        self.assertEqual(result["risk_summary"], "Low: DigiKey lists this part as Active.")
        failed_research: Outcome[EvidenceResearchResult] = {
            "status": "failed", "value": None, "issues": [], "evidence": [],
        }
        _, result = self.assess(
            "Active", research_outcome=failed_research, expected="partial"
        )
        self.assertEqual(result["risk_summary"], "Low: DigiKey lists this part as Active.")

    def test_notices_still_count_when_lookup_failed(self):
        finding, classification = lm3914_discontinuance()
        outcome = assess_lifecycle(
            mpn(), failed_lookup(), research([finding], [classification])
        )
        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "EOL")
        self.assertTrue(result["risk_summary"].startswith("High: 1 end-of-life notice"))
        self.assertEqual(result["evidence_ids"], ["ev_lm3914_pdn"])

    def test_pic16f84a_routine_notice_is_not_a_warning(self):
        # The recorded PIC16F84A fab move classified routine_change: the researcher
        # names it in limitations only, so no classification reaches assessment.
        outcome = research()
        assert outcome["value"] is not None
        outcome["value"]["limitations"] = ["Routine change notices: DSNO-17TVWI575."]
        _, result = self.assess("Active", research_outcome=outcome)
        self.assertEqual(result["risk_summary"], "Low: DigiKey lists this part as Active.")
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])


class IdentityMismatchTests(unittest.TestCase):
    def mismatch_issues(self, outcome):
        return [i for i in outcome["issues"] if i["code"] == "lifecycle_identity_mismatch"]

    def test_mismatched_source_is_not_used_for_label_or_cited(self):
        outcome = assess_lifecycle(
            mpn(), failed_lookup(),
            research([wrong_part_status("Obsolete")], mismatches=[mismatch_text()]),
        )
        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertEqual(result["evidence_ids"], [])
        # Kept for W2/W4 review, which the issue's evidence_ids point to.
        self.assertIn("ev_wrong_part", [e["evidence_id"] for e in outcome["evidence"]])

    def test_mismatch_makes_outcome_partial_with_issue_naming_it(self):
        outcome = assess_lifecycle(
            mpn(), lookup("Active"),
            research([wrong_part_status(), stock_finding()], mismatches=[mismatch_text()]),
        )
        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "ACTIVE")
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])
        self.assertNotIn("researcher's DigiKey record", result["explanation"])
        self.assertIn("ev_stock", [e["evidence_id"] for e in outcome["evidence"]])
        issues = self.mismatch_issues(outcome)
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue["kind"], "uncertainty")
        self.assertEqual(issue["scope"], "assess_lifecycle:ABC123")
        self.assertIn(mismatch_text(), issue["message"])
        self.assertIn("W2", issue["message"])
        self.assertIn("W4", issue["message"])
        self.assertEqual(issue.get("evidence_ids"), ["ev_wrong_part"])

    def test_mismatch_without_matching_finding_still_reported(self):
        outcome = assess_lifecycle(
            mpn(), lookup("Active"), research([stock_finding()], mismatches=[mismatch_text()])
        )
        self.assertEqual(outcome["status"], "partial")
        issues = self.mismatch_issues(outcome)
        self.assertEqual(len(issues), 1)
        self.assertNotIn("evidence_ids", issues[0])
        self.assertIn("ev_stock", [e["evidence_id"] for e in outcome["evidence"]])

    def test_mismatched_change_notice_is_not_used(self):
        finding, classification = lm3914_discontinuance()
        outcome = assess_lifecycle(
            mpn(), lookup("Active"),
            research(
                [finding], [classification],
                mismatches=[mismatch_text(finding["source_locator"])],
            ),
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "ACTIVE")
        self.assertNotIn("ev_lm3914_pdn", result["evidence_ids"])

    def test_each_mismatch_gets_its_own_issue(self):
        texts = [mismatch_text(), mismatch_text("https://example.com/other")]
        outcome = assess_lifecycle(mpn(), lookup("Active"), research(None, mismatches=texts))
        messages = [i["message"] for i in self.mismatch_issues(outcome)]
        self.assertEqual(len(messages), 2)
        for text in texts:
            self.assertTrue(any(text in message for message in messages), messages)


class StatusCopyTests(unittest.TestCase):
    def test_differing_researcher_copy_is_named_and_label_follows_lookup(self):
        outcome = assess_lifecycle(
            mpn(), lookup("Active"), research([researched_status("Obsolete")])
        )
        self.assertEqual(outcome["status"], "complete")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "ACTIVE")
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])
        self.assertEqual(
            result["explanation"],
            "DigiKey lists this part as Active (retrieved 2026-09-17). "
            "The researcher's DigiKey record showed Obsolete.",
        )

    def test_same_word_in_other_case_adds_no_note(self):
        outcome = assess_lifecycle(
            mpn(), lookup("Active"), research([researched_status("ACTIVE")])
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(
            result["explanation"],
            "DigiKey lists this part as Active (retrieved 2026-09-17).",
        )

    def test_mismatched_researcher_copy_is_not_named(self):
        outcome = assess_lifecycle(
            mpn(), lookup("Active"),
            research([wrong_part_status("Obsolete")], mismatches=[mismatch_text()]),
        )
        result = outcome["value"]
        assert result is not None
        self.assertNotIn("Obsolete", result["explanation"])


TODAY = date(2026, 9, 18)


def last_time_buy(last_buy) -> Outcome[list[Evidence]]:
    """DigiKey Last Time Buy lookup carrying DateLastBuyChance as DigiKey sends it."""
    return lookup(details=product(
        ProductStatus={"Id": 7, "Status": "Last Time Buy"}, DateLastBuyChance=last_buy,
    ))


def eol_notice(effective_on, quote: str | None = EOL_QUOTE) -> tuple[Evidence, PcnClassification]:
    finding, classification = lm3914_discontinuance()
    return (
        {**finding, "effective_on": effective_on},
        {**classification, "quote": quote},
    )


class DateTests(unittest.TestCase):
    def assess(self, lookup_outcome, *notices, today=TODAY):
        findings = [finding for finding, _ in notices]
        classifications = [classification for _, classification in notices]
        outcome = assess_lifecycle(
            mpn(), lookup_outcome, research(findings, classifications), today=today
        )
        self.assertEqual(outcome["status"], "complete")
        assert outcome["value"] is not None
        return outcome["value"]

    def test_past_last_buy_date_makes_eol_obsolete(self):
        result = self.assess(last_time_buy("2026-01-31T00:00:00Z"))
        self.assertEqual((result["state"], result["lifecycle_label"]), ("known", "OBSOLETE"))
        self.assertEqual(
            result["risk_summary"],
            "High: DigiKey lists this part as Last Time Buy; last buy date passed 2026-01-31.",
        )
        self.assertIn("2026-01-31 has passed", result["explanation"])
        self.assertEqual(result["evidence_ids"], ["ev_lookup_1"])

    def test_future_last_buy_date_keeps_eol_and_is_shown(self):
        result = self.assess(last_time_buy("2026-12-31T00:00:00Z"))
        self.assertEqual(result["lifecycle_label"], "EOL")
        self.assertEqual(
            result["risk_summary"],
            "High: DigiKey lists this part as Last Time Buy; last buy date 2026-12-31 (in 3 months).",
        )

    def test_last_buy_date_is_kept_as_a_field_only_when_known(self):
        self.assertEqual(
            self.assess(last_time_buy("2026-12-31T00:00:00Z"))["last_buy_date"], "2026-12-31"
        )
        self.assertEqual(
            self.assess(last_time_buy("2026-01-31T00:00:00Z"))["last_buy_date"], "2026-01-31"
        )
        self.assertNotIn("last_buy_date", self.assess(lookup("Active"), eol_notice("2018-06-30")))
        self.assertNotIn("last_buy_date", self.assess(last_time_buy("9999-12-31")))

    def test_past_notice_last_ship_date_makes_eol_obsolete(self):
        result = self.assess(lookup("Active"), eol_notice("2018-06-30"))
        self.assertEqual(result["lifecycle_label"], "OBSOLETE")
        self.assertEqual(
            result["risk_summary"],
            "High: 1 end-of-life notice (2017-12-19); also DigiKey lists this part as Active; "
            "last ship date passed 2018-06-30.",
        )
        self.assertIn("2018-06-30 has passed", result["explanation"])

    def test_future_notice_last_ship_date_keeps_eol_and_is_shown(self):
        result = self.assess(lookup("Active"), eol_notice("2026-12-31T00:00:00+00:00"))
        self.assertEqual(result["lifecycle_label"], "EOL")
        self.assertTrue(
            result["risk_summary"].endswith("; last ship date 2026-12-31 (in 3 months)."),
            result["risk_summary"],
        )

    def test_both_dates_shown_and_either_passed_is_enough(self):
        result = self.assess(last_time_buy("2027-03-01T00:00:00Z"), eol_notice("2026-09-17"))
        self.assertEqual(result["lifecycle_label"], "OBSOLETE")
        self.assertTrue(
            result["risk_summary"].endswith(
                "; last buy date 2027-03-01 (in 5 months); last ship date passed 2026-09-17."
            ),
            result["risk_summary"],
        )

    def test_month_wording_counts_whole_calendar_months(self):
        # Whole months from today to the date, counted on the calendar: the date
        # reached on the same day-of-month N months later is "in N months".
        table = [
            ("2026-09-18", "last buy date 2026-09-18 (today)"),
            ("2026-10-17", "last buy date 2026-10-17 (in under a month)"),
            ("2026-10-18", "last buy date 2026-10-18 (in 1 month)"),
            ("2026-12-31", "last buy date 2026-12-31 (in 3 months)"),
            ("2027-09-18", "last buy date 2027-09-18 (in 12 months)"),
            ("2026-09-17", "last buy date passed 2026-09-17"),
        ]
        for last_buy, text in table:
            with self.subTest(last_buy=last_buy):
                result = self.assess(last_time_buy(last_buy))
                self.assertTrue(result["risk_summary"].endswith(f"; {text}."), result["risk_summary"])
                label = "OBSOLETE" if "passed" in text else "EOL"
                self.assertEqual(result["lifecycle_label"], label)

    def test_unparseable_dates_are_ignored(self):
        for bad in ("31/01/2026", "soon", "2026-02-30", 20260131):
            with self.subTest(bad=bad):
                result = self.assess(last_time_buy(bad), eol_notice("01/02/2018"))
                self.assertEqual(result["lifecycle_label"], "EOL")
                self.assertNotIn("date passed", result["risk_summary"])

    def test_placeholder_dates_are_ignored(self):
        for placeholder in (
            "0001-01-01T00:00:00Z", "1900-01-01", "1970-01-01T00:00:00Z", "9999-12-31",
        ):
            with self.subTest(placeholder=placeholder):
                result = self.assess(last_time_buy(placeholder), eol_notice(placeholder))
                self.assertEqual(result["lifecycle_label"], "EOL")
                self.assertNotIn(placeholder[:10], result["risk_summary"])
                self.assertNotIn(placeholder[:10], result["explanation"])

    def test_unverified_notice_date_and_non_eol_labels_are_not_used(self):
        conflicting = self.assess(lookup("Active"), eol_notice("2018-06-30", quote=None))
        self.assertEqual(conflicting["state"], "conflicting")
        self.assertNotIn("2018-06-30", conflicting["risk_summary"])
        unquoted = self.assess(last_time_buy("2026-12-31"), eol_notice("2018-06-30", quote=None))
        self.assertEqual(unquoted["lifecycle_label"], "EOL")
        self.assertNotIn("2018-06-30", unquoted["risk_summary"])
        active = self.assess(lookup(details=product(
            ProductStatus={"Id": 1, "Status": "Active"}, DateLastBuyChance="2020-01-01T00:00:00Z",
        )))
        self.assertEqual(active["risk_summary"], "Low: DigiKey lists this part as Active.")

    def test_researched_last_buy_date_counts_when_lookup_failed(self):
        finding = {
            **researched_status("Last Time Buy"),
            "claim": "DigiKey reports ProductStatus='Last Time Buy', DateLastBuyChance='2026-01-31T00:00:00Z'.",
        }
        outcome = assess_lifecycle(mpn(), failed_lookup(), research([finding]), today=TODAY)
        assert outcome["value"] is not None
        self.assertEqual(outcome["value"]["lifecycle_label"], "OBSOLETE")

    def test_today_defaults_to_the_current_utc_date(self):
        outcome = assess_lifecycle(mpn(), last_time_buy("2000-01-31T00:00:00Z"), research())
        assert outcome["value"] is not None
        self.assertEqual(outcome["value"]["lifecycle_label"], "OBSOLETE")
        outcome = assess_lifecycle(mpn(), last_time_buy("2099-12-31T00:00:00Z"), research())
        assert outcome["value"] is not None
        self.assertEqual(outcome["value"]["lifecycle_label"], "EOL")


class RiskLevelTests(unittest.TestCase):
    """risk_level is required on LifecycleResult, so every result must carry it.

    Python decides it from the evidence; the Evidence Researcher only supplies
    evidence. risk_summary keeps its "<Level>: <sentence>" prefix, so the two
    must never disagree.
    """

    LEVELS = ("Low", "Medium", "High", "Unknown")

    def assertLevelAgrees(self, result, expected=None):
        self.assertIn("risk_level", result)
        self.assertIn(result["risk_level"], self.LEVELS)
        prefix = result["risk_summary"].split(":", 1)[0]
        self.assertEqual(result["risk_level"], prefix)
        if expected is not None:
            self.assertEqual(result["risk_level"], expected)

    def test_each_digikey_status_sets_its_level(self):
        for status, expected in (
            ("Active", "Low"),
            ("Not For New Designs", "Medium"),
            ("Obsolete", "High"),
            ("Last Time Buy", "High"),
            ("Discontinued at Digi-Key", "Unknown"),
        ):
            with self.subTest(status=status):
                outcome = assess_lifecycle(mpn(), lookup(status), research(), today=TODAY)
                result = outcome["value"]
                assert result is not None
                self.assertLevelAgrees(result, expected)

    def test_no_status_evidence_is_unknown(self):
        outcome = assess_lifecycle(
            mpn(), lookup(error=DigiKeyNoRecord("digikey_no_record", "No record.")),
            research(), today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertLevelAgrees(result, "Unknown")

    def test_a_change_notice_escalates_the_level(self):
        item = notice("ev_pcn", "TI PCN 1.", "2026-03-27")
        classification: PcnClassification = {
            "evidence_id": "ev_pcn", "category": "end_of_life", "quote": "end of life",
        }
        outcome = assess_lifecycle(
            mpn(), lookup("Active"), research([item], [classification]), today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertLevelAgrees(result, "High")

    def test_a_passed_last_buy_date_keeps_the_level_high(self):
        outcome = assess_lifecycle(
            mpn(), last_time_buy("2000-01-31T00:00:00Z"), research(), today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "OBSOLETE")
        self.assertLevelAgrees(result, "High")

    def test_every_result_in_this_module_carries_a_level(self):
        """Sweep the return paths that build a result, not just the happy one."""
        outcomes = [
            assess_lifecycle(mpn(), lookup("Active"), research(), today=TODAY),
            assess_lifecycle(mpn(), failed_lookup(), research(), today=TODAY),
            assess_lifecycle(mpn(), lookup("Active"), failed_research(), today=TODAY),
            assess_lifecycle(mpn(), failed_lookup(), failed_research(), today=TODAY),
            assess_lifecycle(mpn(), lookup("Obsolete"), research(), today=TODAY),
        ]
        seen = 0
        for outcome in outcomes:
            result = outcome["value"]
            if result is None:  # failed/unsupported paths carry no result at all
                continue
            seen += 1
            self.assertLevelAgrees(result)
        self.assertGreater(seen, 0)


class LightCheckAssessmentTests(unittest.TestCase):
    """A light check's unchecked change notices stay visible on the result."""

    LIMITATION = "change notices not checked"

    def assess(self, **lookup_kwargs):
        outcome = lookup(**lookup_kwargs)
        return assess_lifecycle(mpn(), outcome, research_if_needed(mpn(), outcome))

    def test_light_check_result_carries_the_limitation(self):
        outcome = self.assess(include_notices=False)

        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "ACTIVE")
        self.assertIn(self.LIMITATION, result["explanation"])
        self.assertTrue(result["explanation"].endswith("appear here."), result["explanation"])

    def test_light_check_limitation_is_also_an_issue(self):
        codes = [issue["code"] for issue in self.assess(include_notices=False)["issues"]]

        self.assertEqual(codes, ["digikey_pcn_skipped", "research_light_check"])

    def test_full_check_result_says_nothing_about_unchecked_notices(self):
        result = self.assess()["value"]

        assert result is not None
        self.assertNotIn(self.LIMITATION, result["explanation"])

    def test_light_check_of_an_obsolete_part_still_carries_it(self):
        outcome = self.assess(status="Obsolete", include_notices=False)

        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "OBSOLETE")
        self.assertEqual(result["risk_level"], "High")
        self.assertIn(self.LIMITATION, result["explanation"])

    def test_light_check_without_a_status_record_still_carries_it(self):
        outcome = self.assess(details=product(ProductUrl=None), include_notices=False)

        result = outcome["value"]
        assert result is not None
        self.assertEqual(result["lifecycle_label"], "UNKNOWN")
        self.assertIn(self.LIMITATION, result["explanation"])
        self.assertIn("was not run", result["explanation"])
        self.assertNotIn("Researcher failed", result["explanation"])


class AiSourcedEvidenceTests(unittest.TestCase):
    """The report marks what the AI contributed to the risk level (#22)."""

    def test_cited_researcher_notice_is_ai_sourced_and_its_classification_carried(self):
        finding, classification = lm3914_discontinuance()
        outcome = assess_lifecycle(
            mpn(), lookup("Active"), research([finding], [classification]), today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result.get("ai_evidence_ids"), ["ev_lm3914_pdn"])
        self.assertEqual(result.get("pcn_classifications"), [classification])
        lookup_ids = [i for i in result["evidence_ids"] if i != "ev_lm3914_pdn"]
        self.assertTrue(lookup_ids)

    def test_researched_status_is_ai_sourced_when_the_lookup_failed(self):
        outcome = assess_lifecycle(
            mpn(), failed_lookup(), research([researched_status("Obsolete")]), today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result.get("ai_evidence_ids"), ["ev_research_status"])
        self.assertEqual(result.get("pcn_classifications"), [])

    def test_lookup_only_answer_has_no_ai_sourced_evidence(self):
        outcome = assess_lifecycle(mpn(), lookup("Active"), research([stock_finding()]), today=TODAY)
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result.get("ai_evidence_ids"), [])
        self.assertEqual(result.get("pcn_classifications"), [])

    def test_mismatched_notice_is_neither_ai_sourced_nor_classified(self):
        finding, classification = lm3914_discontinuance()
        outcome = assess_lifecycle(
            mpn(), lookup("Active"),
            research([finding], [classification],
                     mismatches=[mismatch_text(finding["source_locator"])]),
            today=TODAY,
        )
        result = outcome["value"]
        assert result is not None
        self.assertEqual(result.get("ai_evidence_ids"), [])
        self.assertEqual(result.get("pcn_classifications"), [])


if __name__ == "__main__":
    unittest.main()
