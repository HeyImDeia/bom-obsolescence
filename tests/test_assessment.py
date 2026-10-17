import unittest

from bom_scaffold.assessment import REQUIREMENTS, check_candidate, requirement_options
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
        self.assertIn("Same or wider voltage range", assessment["checks_passed"][0])
        # "package" stays unknown here: the candidate's spec text ("SOIC-8") never
        # names it as a package, so the check won't guess a match -- missing
        # data, not a confirmed mismatch.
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

    def test_availability_ignores_negated_fields(self):
        # "Discontinued=False, EndOfLife=False" is a live part; the field names in the
        # status claim must not trip the unavailable keywords.
        candidate = ReplacementCandidate(
            candidate_id="cand-18", original=ORIGINAL, proposed=PROPOSED,
            reason="n/a", evidence_ids=[],
            specifications=[
                _evidence("ev-181", PROPOSED, "DigiKey reports ProductStatus='Active', Discontinued=False, EndOfLife=False."),
                _evidence("ev-182", PROPOSED, "DigiKey lists the part as a 'Direct' substitute and reports 15738 units available."),
            ],
        )
        outcome = check_candidate(candidate, _context([]), [], _no_lifecycle())
        self.assertEqual(outcome["value"]["availability_status"], "available")

    def test_availability_still_reads_a_stated_status(self):
        candidate = ReplacementCandidate(
            candidate_id="cand-19", original=ORIGINAL, proposed=PROPOSED,
            reason="n/a", evidence_ids=[],
            specifications=[_evidence("ev-19", PROPOSED, "DigiKey reports ProductStatus='Discontinued', Discontinued=True.")],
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


def _listed(evidence_id: str, subject: PartIdentity, name: str, value: str,
            publisher: str = "DigiKey") -> Evidence:
    """A specification record in the shape W4 builds (alternatives.discovery.build_evidence)."""
    record = _evidence(evidence_id, subject, f'{publisher} lists {name} = "{value}"')
    record["publisher"] = publisher
    return record


def _candidate(*specifications: Evidence) -> ReplacementCandidate:
    return ReplacementCandidate(
        candidate_id="cand-p", original=ORIGINAL, proposed=PROPOSED,
        reason="n/a", evidence_ids=[], specifications=list(specifications),
    )


class RequirementListTests(unittest.TestCase):
    """#21: W5 owns the requirement keys the UI offers, each with a label."""

    def test_keys_and_labels(self):
        self.assertEqual(REQUIREMENTS, {
            "supply_voltage_range": "Same or wider voltage range",
            "temperature_range": "Same or wider temperature range",
            "package": "Same package",
        })

    def test_options_keep_the_order_for_the_ui(self):
        self.assertEqual(requirement_options(), [
            {"key": key, "label": label} for key, label in REQUIREMENTS.items()
        ])

    def test_availability_is_not_a_requirement(self):
        # Availability is always checked and reported as availability_status.
        self.assertFalse(any("availab" in key or "availab" in label.lower()
                             for key, label in REQUIREMENTS.items()))

    def test_every_key_has_a_rule(self):
        for key, label in REQUIREMENTS.items():
            with self.subTest(key=key):
                outcome = check_candidate(_candidate(), _context([key]), [], _no_lifecycle())
                self.assertEqual(outcome["value"]["checks_not_run"], [])
                self.assertIn(label, outcome["value"]["checks_unknown"][0])


class PackageCheckTests(unittest.TestCase):
    """#21: "Same package" reads the package from W4's specification records."""

    def check(self, original: list[Evidence], candidate: ReplacementCandidate):
        outcome = check_candidate(candidate, _context(["package"]), original, _no_lifecycle())
        self.assertEqual(outcome["status"], "complete")
        return outcome["value"]

    def test_same_package_passes(self):
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Supplier Device Package", "8-SOIC")],
            _candidate(_listed("ev-c", PROPOSED, "Supplier Device Package", "8-SOIC")),
        )
        self.assertEqual(assessment["technical_status"], "compatible")
        self.assertEqual(len(assessment["checks_passed"]), 1)
        self.assertIn("Same package", assessment["checks_passed"][0])
        self.assertIn("8-SOIC", assessment["checks_passed"][0])
        self.assertEqual(assessment["evidence_ids"], ["ev-c", "ev-o"])

    def test_spelling_and_dimensions_do_not_matter(self):
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Package / Case", '8-SOIC (0.154", 3.90mm Width)')],
            _candidate(_listed("ev-c", PROPOSED, "Case/Package", "SOIC-8", publisher="Octopart")),
        )
        self.assertEqual(assessment["technical_status"], "compatible")

    def test_different_package_from_the_same_source_fails(self):
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Supplier Device Package", "8-SOIC")],
            _candidate(_listed("ev-c", PROPOSED, "Supplier Device Package", "8-TSSOP")),
        )
        self.assertEqual(assessment["technical_status"], "incompatible")
        self.assertEqual(len(assessment["checks_failed"]), 1)
        self.assertIn("8-TSSOP", assessment["checks_failed"][0])
        self.assertEqual(assessment["missing_information"], [])

    def test_missing_candidate_package_is_unknown_not_a_mismatch(self):
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Supplier Device Package", "8-SOIC")],
            _candidate(_listed("ev-c", PROPOSED, "Mounting Type", "Surface Mount")),
        )
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["missing_information"], ["package"])
        self.assertIn("candidate", assessment["checks_unknown"][0])

    def test_missing_original_package_is_unknown(self):
        assessment = self.check(
            [], _candidate(_listed("ev-c", PROPOSED, "Supplier Device Package", "8-SOIC")),
        )
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertEqual(assessment["missing_information"], ["package"])
        self.assertIn("original", assessment["checks_unknown"][0])

    def test_values_from_different_sources_that_differ_are_not_a_confirmed_mismatch(self):
        # Octopart's "SOIC" and DigiKey's "8-SOIC" may be the same package.
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Package / Case", "8-SOIC")],
            _candidate(_listed("ev-c", PROPOSED, "Case/Package", "SOIC", publisher="Octopart")),
        )
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["missing_information"], ["package"])

    def test_packaging_is_not_the_package(self):
        assessment = self.check(
            [_listed("ev-o", ORIGINAL, "Packaging", "Tube")],
            _candidate(_listed("ev-c", PROPOSED, "Packaging", "Tape & Reel (TR)")),
        )
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["missing_information"], ["package"])

    def test_a_change_notice_mentioning_package_is_not_package_data(self):
        notice = _evidence("ev-pcn", ORIGINAL, "DigiKey lists change notice Package material change, assembly site.")
        assessment = self.check(
            [notice], _candidate(_listed("ev-c", PROPOSED, "Supplier Device Package", "8-SOIC")),
        )
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["missing_information"], ["package"])


class DistributorRangeTests(unittest.TestCase):
    def test_voltage_and_temperature_ranges_as_digikey_writes_them(self):
        candidate = _candidate(
            _listed("ev-cv", PROPOSED, "Voltage - Supply Span (Min)", "1.8V ~ 6V"),
            _listed("ev-ct", PROPOSED, "Operating Temperature", "-40°C ~ 125°C (TA)"),
        )
        original = [
            _listed("ev-ov", ORIGINAL, "Voltage - Supply Span (Min)", "2.7V ~ 5.5V"),
            _listed("ev-ot", ORIGINAL, "Operating Temperature", "-40°C ~ 85°C (TA)"),
        ]
        outcome = check_candidate(
            candidate, _context(["supply_voltage_range", "temperature_range"]), original, _no_lifecycle(),
        )
        self.assertEqual(outcome["value"]["technical_status"], "compatible", outcome["value"])


class UncheckedRequirementTests(unittest.TestCase):
    """#21: a requirement with no rule is never passed or failed."""

    def test_unknown_requirement_is_not_checked_automatically(self):
        candidate = _candidate(_evidence("ev-c", PROPOSED, "Lead-free: no, contains lead"))
        evidence = [_evidence("ev-o", ORIGINAL, "Lead-free: yes, RoHS compliant")]
        outcome = check_candidate(candidate, _context(["Lead-free (RoHS)"]), evidence, _no_lifecycle())
        assessment = outcome["value"]
        self.assertEqual(assessment["checks_not_run"], ["Lead-free (RoHS): not checked automatically"])
        self.assertEqual(assessment["checks_passed"], [])
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["checks_unknown"], [])
        self.assertEqual(assessment["missing_information"], [])
        self.assertEqual(assessment["evidence_ids"], [])
        self.assertEqual(assessment["technical_status"], "undetermined")
        self.assertIn("check", assessment["explanation"].lower())
        self.assertIn("Lead-free (RoHS)", assessment["explanation"])

    def test_old_phrases_are_not_text_compared(self):
        # Runs saved before #21 sent phrases; they are shown, never guessed at.
        candidate = _candidate(_evidence("ev-c", PROPOSED, "Supply voltage range 3.2V-5.4V, package TSSOP-8"))
        evidence = [_evidence("ev-o", ORIGINAL, "Supply voltage range 3V-5.5V, package SOIC-8")]
        phrases = ["Same or wider voltage range", "Same package", "Available from at least one distributor"]
        assessment = check_candidate(candidate, _context(phrases), evidence, _no_lifecycle())["value"]
        self.assertEqual(assessment["checks_failed"], [])
        self.assertEqual(assessment["checks_passed"], [])
        self.assertEqual(len(assessment["checks_not_run"]), 3)

    def test_ruled_checks_decide_the_status_alongside_unchecked_ones(self):
        candidate = _candidate(_evidence("ev-c", PROPOSED, "Supply voltage 2V-6V"))
        evidence = [_evidence("ev-o", ORIGINAL, "Requires supply voltage 3V-5.5V")]
        assessment = check_candidate(
            candidate, _context(["supply_voltage_range", "Lead-free"]), evidence, _no_lifecycle(),
        )["value"]
        self.assertEqual(assessment["technical_status"], "compatible")
        self.assertEqual(assessment["checks_not_run"], ["Lead-free: not checked automatically"])
        self.assertIn("Lead-free", assessment["explanation"])


if __name__ == "__main__":
    unittest.main()
