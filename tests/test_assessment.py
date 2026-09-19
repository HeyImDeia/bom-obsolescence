import unittest

from bom_scaffold.assessment import check_candidate
from bom_scaffold.contracts import (
    AssessmentContext, Evidence, LifecycleResult, Outcome, PartIdentity,
    ReplacementCandidate,
)

ORIGINAL = PartIdentity(kind="mpn", value="OPA2350UA", namespace="TI")
PROPOSED = PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="TI")


def _evidence(evidence_id: str, subject: PartIdentity, claim: str) -> Evidence:
    return Evidence(
        evidence_id=evidence_id, subject=subject, claim=claim,
        source_locator="https://example.test/" + evidence_id, publisher="TI",
        retrieved_at="2026-09-17T10:05:00Z", published_on="2024-02-10",
        effective_on=None, limitations=[],
    )


def _context(requirements: list[str]) -> AssessmentContext:
    return AssessmentContext(scope="op-amps", requirements=requirements, source_notes="test")


def _no_lifecycle() -> Outcome[LifecycleResult]:
    return Outcome(status="not_attempted", value=None, issues=[], evidence=[])


class CheckCandidateTests(unittest.TestCase):
    def test_pass_and_unknown_mix(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-7", original=ORIGINAL, proposed=PROPOSED,
            reason="Same die, tape-and-reel", evidence_ids=["ev-201"],
            specifications=[_evidence("ev-201", PROPOSED, "Supply voltage 2.5V-5.5V, SOIC-8")],
        )
        evidence = [_evidence("ev-orig", ORIGINAL, "Requires supply voltage 3V-5.5V, package SOIC-8")]
        outcome = check_candidate(candidate, _context(["supply_voltage_range", "package", "temperature_range"]), evidence, _no_lifecycle())

        self.assertEqual(outcome["status"], "complete")
        assessment = outcome["value"]
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertEqual(len(assessment["checks_passed"]), 1)
        self.assertIn("supply_voltage_range", assessment["checks_passed"][0])
        # "package" stays unknown here: the candidate's spec text ("SOIC-8") never
        # spells out the word "package", so the naive text fallback won't guess a
        # match -- missing data, not a confirmed mismatch.
        self.assertEqual(assessment["missing_information"], ["package", "temperature_range"])
        self.assertEqual(assessment["availability_status"], "not_checked")

    def test_near_miss_stays_failed(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-8", original=ORIGINAL, proposed=PROPOSED,
            reason="cheaper", evidence_ids=[],
            specifications=[_evidence("ev-narrow", PROPOSED, "Supply voltage 3.2V-5.4V")],
        )
        evidence = [_evidence("ev-orig", ORIGINAL, "Requires supply voltage 3V-5.5V")]
        outcome = check_candidate(candidate, _context(["supply_voltage_range"]), evidence, _no_lifecycle())

        assessment = outcome["value"]
        self.assertEqual(assessment["technical_status"], "incompatible")
        self.assertEqual(len(assessment["checks_failed"]), 1)
        self.assertEqual(assessment["checks_passed"], [])

    def test_all_passed_is_compatible(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-9", original=ORIGINAL, proposed=PROPOSED,
            reason="drop-in", evidence_ids=[],
            specifications=[_evidence("ev-9", PROPOSED, "Supply voltage 2V-6V, package SOIC-8")],
        )
        evidence = [_evidence("ev-orig9", ORIGINAL, "Requires supply voltage 3V-5.5V, package SOIC-8")]
        outcome = check_candidate(candidate, _context(["supply_voltage_range", "package"]), evidence, _no_lifecycle())

        assessment = outcome["value"]
        self.assertEqual(assessment["technical_status"], "compatible")
        self.assertEqual(len(assessment["checks_failed"]), 0)
        self.assertEqual(len(assessment["checks_unknown"]), 0)

    def test_no_requirements_is_undetermined_not_compatible(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-10", original=ORIGINAL, proposed=PROPOSED,
            reason="n/a", evidence_ids=[], specifications=[],
        )
        outcome = check_candidate(candidate, _context([]), [], _no_lifecycle())
        assessment = outcome["value"]
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertEqual(outcome["status"], "complete")

    def test_malformed_candidate_fails(self):
        outcome = check_candidate({"specifications": []}, _context([]), [], _no_lifecycle())
        self.assertEqual(outcome["status"], "failed")
        self.assertIsNone(outcome["value"])
        self.assertTrue(outcome["issues"])

    def test_bare_string_identity_fails_cleanly(self):
        # Some upstream docs (e.g. W4's) illustrate `original`/`proposed` as a
        # bare MPN string instead of a PartIdentity dict. That must not crash
        # this function -- it should come back as a clean failed Outcome.
        candidate = ReplacementCandidate(
            candidate_id="cand-13", original="OPA2350UA", proposed=PROPOSED,
            reason="n/a", evidence_ids=[], specifications=[],
        )
        outcome = check_candidate(candidate, _context([]), [], _no_lifecycle())
        self.assertEqual(outcome["status"], "failed")
        self.assertIsNone(outcome["value"])
        self.assertIn("identity-shape-mismatch", outcome["issues"][0]["code"])

    def test_availability_keyword_detected(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-11", original=ORIGINAL, proposed=PROPOSED,
            reason="n/a", evidence_ids=[],
            specifications=[_evidence("ev-11", PROPOSED, "Marked Not Recommended for New Designs (NRND)")],
        )
        outcome = check_candidate(candidate, _context([]), [], _no_lifecycle())
        self.assertEqual(outcome["value"]["availability_status"], "unavailable")

    def test_lifecycle_carried_unchanged(self):
        lifecycle = Outcome(
            status="complete",
            value=LifecycleResult(
                subject=PROPOSED, state="known", lifecycle_label="Active",
                risk_level="Low", risk_summary="Low: no end-of-life signal.",
                explanation="ok", evidence_ids=[],
            ),
            issues=[], evidence=[],
        )
        candidate = ReplacementCandidate(
            candidate_id="cand-12", original=ORIGINAL, proposed=PROPOSED,
            reason="n/a", evidence_ids=[], specifications=[],
        )
        outcome = check_candidate(candidate, _context([]), [], lifecycle)
        self.assertEqual(outcome["value"]["lifecycle"], lifecycle)


if __name__ == "__main__":
    unittest.main()
