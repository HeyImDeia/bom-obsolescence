import unittest

from bom_scaffold.reporting import render_report
from bom_scaffold.contracts import (
    AssessmentContext, BomLine, CandidateAssessment, Evidence, Issue,
    LifecycleResult, Outcome, PartIdentity, PartResult, PcnClassification,
    ReplacementCandidate, RunResult,
)

ORIGINAL = PartIdentity(kind="mpn", value="OPA2350UA", namespace="TI")
PROPOSED = PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="TI")


def _line() -> BomLine:
    return BomLine(line_id="L-1", source_file="bom.csv", source_location="row 2", raw_cells=["OPA2350UA"])


def _evidence(evidence_id: str) -> Evidence:
    return Evidence(
        evidence_id=evidence_id, subject=PROPOSED, claim="Supply voltage 2.5V-5.5V",
        source_locator="https://example.test/" + evidence_id, publisher="TI",
        retrieved_at="2026-09-17T10:05:00Z", published_on="2024-02-10",
        effective_on=None, limitations=[],
    )


def _part(with_candidate=True, assessment_status="complete") -> PartResult:
    candidate = ReplacementCandidate(
        candidate_id="cand-7", original=ORIGINAL, proposed=PROPOSED,
        reason="tape-and-reel variant", evidence_ids=["ev-1"],
        specifications=[_evidence("ev-1")],
    )
    if assessment_status == "complete":
        assessment_outcome = Outcome(
            status="complete",
            value=CandidateAssessment(
                candidate_id="cand-7", technical_status="undetermined",
                availability_status="not_checked",
                checks_passed=["supply_voltage_range: ok"], checks_failed=[],
                checks_unknown=["package: no data"], explanation="1 of 2 checked",
                missing_information=["package"], limitations=[], evidence_ids=["ev-1"],
                lifecycle=Outcome(status="not_attempted", value=None, issues=[], evidence=[]),
            ),
            issues=[], evidence=[],
        )
    else:
        assessment_outcome = Outcome(
            status="not_attempted", value=None,
            issues=[Issue(kind="operational", code="no-data", message="no specs", scope="candidate:cand-7")],
            evidence=[],
        )
    return PartResult(
        line=_line(),
        identity=Outcome(status="complete", value=None, issues=[], evidence=[]),
        lifecycle=Outcome(status="complete", value=LifecycleResult(
            subject=ORIGINAL, state="known", lifecycle_label="Active",
            risk_level="Low", risk_summary="Low: no end-of-life signal.",
            explanation="ok", evidence_ids=[],
        ), issues=[], evidence=[]),
        context=AssessmentContext(scope="op-amps", requirements=["supply_voltage_range", "package"], source_notes="n"),
        candidates=Outcome(status="complete", value=[candidate] if with_candidate else [], issues=[], evidence=[]),
        assessments={"cand-7": assessment_outcome},
        evidence=[_evidence("ev-1")],
    )


def _run(parts, status="complete", issues=None) -> RunResult:
    return RunResult(
        run_id="run-1", input_source="bom.csv",
        ingestion=Outcome(status="complete", value=[], issues=[], evidence=[]),
        parts=parts, status=status, issues=issues or [],
    )


class RenderReportTests(unittest.TestCase):
    def test_unsupported_format(self):
        outcome = render_report(_run([_part()]), "pdf")
        self.assertEqual(outcome["status"], "unsupported")
        self.assertIsNone(outcome["value"])
        self.assertTrue(outcome["issues"])

    def test_markdown_contains_check_detail(self):
        outcome = render_report(_run([_part()]), "markdown")
        self.assertEqual(outcome["status"], "complete")
        text = outcome["value"]
        self.assertIn("cand-7", text)
        self.assertIn("Passed:", text)
        self.assertIn("Unknown:", text)
        self.assertIn("package: no data", text)
        self.assertIn("https://example.test/ev-1", text)

    def test_requirements_show_labels_and_unchecked_ones(self):
        part = _part()
        part["context"]["requirements"] = ["package", "Lead-free (RoHS)"]
        text = render_report(_run([part]), "markdown")["value"]
        self.assertIn("Requirements (op-amps): Same package, Lead-free (RoHS) (not checked automatically)", text)

    def test_candidate_lists_requirements_not_checked_automatically(self):
        part = _part()
        assessment = part["assessments"]["cand-7"]["value"]
        assert assessment is not None
        assessment["checks_not_run"] = ["Lead-free (RoHS): not checked automatically"]
        text = render_report(_run([part]), "markdown")["value"]
        self.assertIn("  - Lead-free (RoHS): not checked automatically\n", text)
        self.assertNotIn("Passed: Lead-free", text)
        self.assertNotIn("Failed: Lead-free", text)

    def test_assessment_saved_before_21_still_renders(self):
        part = _part()
        assessment = part["assessments"]["cand-7"]["value"]
        assert assessment is not None
        assessment.pop("checks_not_run", None)
        outcome = render_report(_run([part]), "markdown")
        self.assertEqual(outcome["status"], "complete")
        self.assertNotIn("not checked automatically", outcome["value"])

    def test_html_escapes_and_wraps(self):
        outcome = render_report(_run([_part()]), "html")
        self.assertEqual(outcome["status"], "complete")
        text = outcome["value"]
        self.assertTrue(text.startswith("<!doctype html>"))
        self.assertIn("<h2>", text)

    def test_not_attempted_assessment_still_rendered(self):
        outcome = render_report(_run([_part(assessment_status="not_attempted")]), "markdown")
        text = outcome["value"]
        self.assertIn("cand-7", text)
        self.assertIn("not_attempted", text)
        self.assertIn("no specs", text)

    def test_empty_run_is_not_blank(self):
        outcome = render_report(_run([]), "markdown")
        self.assertEqual(outcome["status"], "complete")
        self.assertTrue(outcome["value"].strip())
        self.assertIn("No parts", outcome["value"])

    def test_run_level_issue_surfaced(self):
        issue = Issue(kind="input", code="row-unreadable", message="bad row", scope="line:L-014")
        outcome = render_report(_run([_part()], status="partial", issues=[issue]), "markdown")
        self.assertIn("row-unreadable", outcome["value"])

    def test_renders_a_lifecycle_result_carrying_the_required_risk_level(self):
        """risk_level became required on LifecycleResult when W3 merged.

        This guards the shape render_report is handed; RiskLevelReportTests
        cover how it sorts and explains by risk_level.
        """
        part = _part()
        lifecycle = part["lifecycle"]["value"]
        assert lifecycle is not None
        self.assertEqual(lifecycle["risk_level"], "Low")

        outcome = render_report(_run([part]), "markdown")
        self.assertEqual(outcome["status"], "complete")
        self.assertIn(lifecycle["risk_summary"], outcome["value"])

    def test_renders_every_risk_level(self):
        for level in ("Low", "Medium", "High", "Unknown"):
            with self.subTest(risk_level=level):
                part = _part()
                lifecycle = part["lifecycle"]["value"]
                assert lifecycle is not None
                lifecycle["risk_level"] = level
                lifecycle["risk_summary"] = f"{level}: a sentence about the risk."
                outcome = render_report(_run([part]), "markdown")
                self.assertEqual(outcome["status"], "complete")
                self.assertIn(f"{level}: a sentence about the risk.", outcome["value"])

    def test_parts_are_sorted_by_risk_level_with_highest_concern_first(self):
        parts = []
        for line_id, level in (
            ("LOW", "Low"),
            ("MEDIUM", "Medium"),
            ("UNKNOWN", "Unknown"),
            ("HIGH", "High"),
        ):
            part = _part(with_candidate=False)
            part["line"]["line_id"] = line_id
            lifecycle = part["lifecycle"]["value"]
            assert lifecycle is not None
            lifecycle["risk_level"] = level
            lifecycle["risk_summary"] = f"{level}: test reason."
            parts.append(part)

        outcome = render_report(_run(parts), "markdown")

        self.assertEqual(outcome["status"], "complete")
        text = outcome["value"]
        self.assertLess(text.index("line HIGH"), text.index("line UNKNOWN"))
        self.assertLess(text.index("line UNKNOWN"), text.index("line MEDIUM"))
        self.assertLess(text.index("line MEDIUM"), text.index("line LOW"))

    def test_lifecycle_risk_explains_and_links_the_evidence_that_set_it(self):
        part = _part(with_candidate=False)
        lifecycle = part["lifecycle"]["value"]
        assert lifecycle is not None
        lifecycle["risk_level"] = "High"
        lifecycle["risk_summary"] = "High: an end-of-life notice applies."
        lifecycle["explanation"] = "The dated notice raises the part to EOL."
        lifecycle["evidence_ids"] = ["ev-1"]
        part["evidence"][0]["claim"] = "PCN says production will end."
        part["evidence"][0]["limitations"] = ["Affected-parts table was unavailable."]

        outcome = render_report(_run([part]), "markdown")

        self.assertEqual(outcome["status"], "complete")
        text = outcome["value"]
        self.assertIn("Risk level: High", text)
        self.assertIn("High: an end-of-life notice applies.", text)
        self.assertIn("Why this level: The dated notice raises the part to EOL.", text)
        self.assertIn("[ev-1](https://example.test/ev-1)", text)
        self.assertIn("PCN says production will end.", text)
        self.assertIn("Affected-parts table was unavailable.", text)


def _risk_part(line_id: str, level: str | None, status: str = "complete") -> PartResult:
    """A part whose lifecycle has the given risk level, or no result when None."""
    part = _part(with_candidate=False)
    part["line"]["line_id"] = line_id
    if level is None:
        part["lifecycle"] = Outcome(status="not_attempted", value=None, issues=[], evidence=[])
        return part
    lifecycle = part["lifecycle"]["value"]
    assert lifecycle is not None
    lifecycle["risk_level"] = level  # type: ignore[typeddict-item]
    lifecycle["risk_summary"] = f"{level}: test reason."
    part["lifecycle"]["status"] = status  # type: ignore[typeddict-item]
    return part


def _ai_part() -> PartResult:
    """DigiKey (ev-1) says Active; a researcher-found notice (ev-2) says end of life."""
    part = _risk_part("AI", "High")
    notice = _evidence("ev-2")
    notice["claim"] = "TI PCN 20171214001: end_of_life."
    part["evidence"].append(notice)
    part["lifecycle"]["evidence"] = [_evidence("ev-1"), notice]
    lifecycle = part["lifecycle"]["value"]
    assert lifecycle is not None
    lifecycle["evidence_ids"] = ["ev-1", "ev-2"]
    lifecycle["ai_evidence_ids"] = ["ev-2"]
    lifecycle["pcn_classifications"] = [PcnClassification(
        evidence_id="ev-2", category="end_of_life", quote="TI is announcing the discontinuance.",
    )]
    return part


class RiskLevelReportTests(unittest.TestCase):
    """#22: sort and colour by risk_level and show the evidence that set it."""

    def markdown(self, *parts: PartResult) -> str:
        outcome = render_report(_run(list(parts)), "markdown")
        self.assertEqual(outcome["status"], "complete")
        assert isinstance(outcome["value"], str)
        return outcome["value"]

    def html(self, *parts: PartResult) -> str:
        outcome = render_report(_run(list(parts)), "html")
        self.assertEqual(outcome["status"], "complete")
        assert isinstance(outcome["value"], str)
        return outcome["value"]

    def test_parts_without_a_risk_level_sort_after_unknown_and_before_medium(self):
        text = self.markdown(
            _risk_part("LOW", "Low"), _risk_part("NONE", None),
            _risk_part("MEDIUM", "Medium"), _risk_part("UNKNOWN", "Unknown"),
        )
        order = [text.index(f"line {name})") for name in ("UNKNOWN", "NONE", "MEDIUM", "LOW")]
        self.assertEqual(order, sorted(order))
        self.assertIn("Risk level: not assessed (lifecycle not_attempted)", text)

    def test_equal_levels_keep_bom_order(self):
        text = self.markdown(_risk_part("FIRST", "High"), _risk_part("SECOND", "High"))
        self.assertLess(text.index("line FIRST)"), text.index("line SECOND)"))

    def test_partial_lifecycle_still_shows_its_risk_level(self):
        text = self.markdown(_risk_part("P", "Medium", status="partial"))
        self.assertIn("Risk level: Medium — Medium: test reason.", text)
        self.assertIn("Original part lifecycle (partial):", text)

    def test_ai_sourced_evidence_and_pcn_classification_are_marked(self):
        text = self.markdown(_ai_part())
        lines = text.splitlines()
        digikey = next(line for line in lines if "[ev-1](" in line)
        notice = next(line for line in lines if "[ev-2](" in line)
        self.assertNotIn("AI-sourced", digikey)
        self.assertIn("AI-sourced: found by the Evidence Researcher", notice)
        self.assertIn(
            'AI classification: end of life — quote: "TI is announcing the discontinuance."',
            text,
        )

    def test_unclear_classification_gives_its_reason(self):
        part = _ai_part()
        lifecycle = part["lifecycle"]["value"]
        assert lifecycle is not None
        lifecycle["pcn_classifications"] = [PcnClassification(
            evidence_id="ev-2", category="unclear", quote=None, reason="quote_unverified",
        )]
        text = self.markdown(part)
        self.assertIn("AI classification: unclear — no verified quote", text)
        self.assertIn("the model's quote could not be found in the notice", text)

    def test_report_explains_the_order_and_the_ai_marker(self):
        text = self.markdown(_ai_part())
        self.assertIn("sorted by risk level", text)
        self.assertIn("AI-sourced", text.split("## Part")[0])

    def test_html_colours_each_risk_level_and_links_evidence(self):
        text = self.html(_ai_part(), _risk_part("LOW", "Low"), _risk_part("NONE", None))
        self.assertIn('class="risk risk-high"', text)
        self.assertIn('class="risk risk-low"', text)
        self.assertIn('class="risk risk-none"', text)
        self.assertIn(".risk-high", text.split("</style>")[0])
        self.assertIn('<a href="https://example.test/ev-2">ev-2</a>', text)
        self.assertIn('class="ai"', text)

    def test_html_does_not_link_unsafe_locators(self):
        part = _ai_part()
        part["evidence"][-1]["source_locator"] = "javascript:alert(1)"
        part["lifecycle"]["evidence"][-1]["source_locator"] = "javascript:alert(1)"
        text = self.html(part)
        self.assertNotIn('href="javascript', text)


class ApprovedAlternateReportTests(unittest.TestCase):
    def part(self, **identity_fields) -> PartResult:
        part = _part(with_candidate=False)
        identity = {"line_id": "L-1", "observed": [], "candidates": [ORIGINAL], "selected": ORIGINAL,
                    "state": "resolved", "explanation": "ok", "evidence_ids": [], **identity_fields}
        part["identity"] = Outcome(status="complete", value=identity, issues=[], evidence=[])
        return part

    def markdown(self, part: PartResult) -> str:
        return render_report(_run([part]), "markdown")["value"]

    def test_alternates_listed_in_the_bom_show_as_one_line_under_the_part(self):
        text = self.markdown(self.part(approved_alternates=[
            PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="Texas Instruments"),
            PartIdentity(kind="mpn", value="OPA2350EA", namespace=None)]))
        lines = [line for line in text.splitlines() if "alternates" in line.lower()]
        self.assertEqual(lines, ["- Approved alternates in BOM: OPA2350UA/2K5 (Texas Instruments), OPA2350EA"
                                 " — listed by the BOM, not assessed"])

    def test_parts_without_alternates_show_no_alternates_line(self):
        for part in (self.part(), self.part(approved_alternates=[])):
            self.assertNotIn("alternates in BOM", self.markdown(part))

    def test_html_shows_the_alternates_line(self):
        html = render_report(_run([self.part(approved_alternates=[
            PartIdentity(kind="mpn", value="OPA2350EA", namespace="TI")])]), "html")["value"]
        self.assertIn("Approved alternates in BOM: OPA2350EA (TI)", html)


if __name__ == "__main__":
    unittest.main()
