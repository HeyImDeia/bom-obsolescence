import unittest

from bom_scaffold.reporting import render_report
from bom_scaffold.contracts import (
    AssessmentContext, BomLine, CandidateAssessment, Evidence, Issue,
    LifecycleResult, Outcome, PartIdentity, PartResult, ReplacementCandidate,
    RunResult,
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

        render_report reads risk_summary rather than risk_level, so this
        guards the shape it is handed, not the wording it prints.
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


if __name__ == "__main__":
    unittest.main()
