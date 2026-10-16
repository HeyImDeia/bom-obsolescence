"""Alternatives for High and Medium risk parts in coordinate_bom (#20).

Offline. DigiKey (lifecycle and W4), Nexar, the Evidence Researcher and the
Alternative Finder's model are doubles, so nothing reaches the network or GPU.
"""
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bom_scaffold.alternatives.finder import Sources, invoke_alternative_finder
from bom_scaffold.integration import coordinate_bom
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.reporting import render_report
from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.discovery import candidate_id
from bom_scaffold.alternatives.model import W4ModelError
from tests.support import FakeDigiKey, FakeModel

MAKER = "Texas Instruments"
ORIGINAL = "LM2904DR"


def outcome(status="complete", value=None, issues=None, evidence=None):
    return {
        "status": status, "value": value,
        "issues": issues or [], "evidence": evidence or [],
    }


def identity(mpn):
    return {"kind": "mpn", "value": mpn, "namespace": MAKER}


def evidence(evidence_id, mpn, claim):
    return {
        "evidence_id": evidence_id,
        "subject": identity(mpn),
        "claim": claim,
        "source_locator": f"https://example.test/{mpn}",
        "publisher": "DigiKey",
        "retrieved_at": "2026-09-19T00:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


ORIGINAL_RANGE = evidence("ev-orig-temp", ORIGINAL, "Operating temperature -40°C to 85°C")


class _LifecycleDigiKey:
    """W3's DigiKey double: one status per MPN, PCN requests counted."""

    can_fetch_pcns = True

    def __init__(self, statuses, notices=None):
        self.statuses = statuses
        self.notices = notices or {}
        self.product_calls = []
        self.pcn_calls = []

    def product_details(self, product_number, manufacturer_id=None):
        self.product_calls.append(product_number)
        return {"Product": {
            "ManufacturerProductNumber": product_number,
            "Manufacturer": {"Name": MAKER},
            "ProductStatus": {"Status": self.statuses.get(product_number, "Active")},
            "ProductUrl": f"https://example.test/{product_number}",
            "ProductVariations": [{"DigiKeyProductNumber": f"{product_number}-ND"}],
        }}

    def keyword_search(self, keywords):
        return {"ExactMatches": [], "Products": []}

    def product_change_notifications(self, product_number):
        self.pcn_calls.append(product_number)
        return {
            "DigiKeyPartNumber": product_number,
            "ProductChangeNotifications": self.notices.get(product_number, []),
        }


class _Researcher:
    """Evidence Researcher double that records which subjects it was asked about."""

    def __init__(self):
        self.subjects = []

    def invoke(self, request):
        self.subjects.append(request["subject"]["value"])
        return outcome(status="failed", issues=[{
            "kind": "operational", "code": "fake-research-unavailable",
            "message": "The test researcher does not research.", "scope": "research",
        }])


class _FakeFinder:
    """Alternative Finder double: first pass returns candidates, near-miss explains."""

    def __init__(self, mpns, specifications=None, extra_evidence=()):
        self.mpns = list(mpns)
        self.specifications = specifications or {}
        self.extra_evidence = list(extra_evidence)
        self.first_pass = []
        self.near_miss = []

    def __call__(self, request):
        if request.get("candidates") and request.get("checks"):
            self.near_miss.append(request)
            ids = [c["candidate_id"] for c in request["candidates"]]
            return outcome(value={
                "candidates": request["candidates"],
                "explanations": {i: f"Near miss for {i}: no temperature data." for i in ids},
                "missing_information": {i: [] for i in ids},
                "unresolved_questions": ["Is a wider package acceptable?"],
            })
        self.first_pass.append(request)
        original = request["original"]
        candidates = [{
            "candidate_id": f"cand_{mpn}",
            "original": original,
            "proposed": identity(mpn),
            "reason": f"{mpn} is a DigiKey cross.",
            "specifications": list(self.specifications.get(mpn, [])),
            "evidence_ids": [s["evidence_id"] for s in self.specifications.get(mpn, [])],
        } for mpn in self.mpns]
        records = [s for mpn in self.mpns for s in self.specifications.get(mpn, [])]
        return outcome(value={
            "candidates": candidates,
            "explanations": {c["candidate_id"]: c["reason"] for c in candidates},
            "missing_information": {c["candidate_id"]: [] for c in candidates},
            "unresolved_questions": [],
        }, evidence=records + self.extra_evidence)


def run_bom(
    rows, statuses, finder, *, notices=None, requirements=(), researcher=None,
    progress=None,
):
    digikey = _LifecycleDigiKey(statuses, notices)
    configure_evidence_researcher(researcher or _Researcher())
    with TemporaryDirectory() as folder:
        path = Path(folder) / "bom.csv"
        path.write_text(
            "Manufacturer,Manufacturer Part Number,Qty\n"
            + "".join(f"{maker},{mpn},1\n" for maker, mpn in rows),
            encoding="utf-8",
        )
        with mock.patch(
            "bom_scaffold.lifecycle.service._default_digikey_client",
            return_value=digikey,
        ):
            run = coordinate_bom(str(path), {
                "scope": "replacement", "requirements": list(requirements),
                "source_notes": "",
            }, alternative_finder=finder, progress=progress)
    return run, digikey


def codes(issues):
    return [issue["code"] for issue in issues]


class EligibilityTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_low_parts_get_no_search(self):
        finder = _FakeFinder(["NEW1"])
        run, digikey = run_bom([(MAKER, ORIGINAL)], {ORIGINAL: "Active"}, finder)

        part = run["parts"][0]
        self.assertEqual(part["lifecycle"]["value"]["risk_level"], "Low")
        self.assertEqual(finder.first_pass, [])
        self.assertEqual(digikey.product_calls, [ORIGINAL])
        self.assertEqual(part["candidates"]["status"], "not_attempted")
        self.assertEqual(codes(part["candidates"]["issues"]), ["alternatives_not_attempted"])
        self.assertEqual(part["assessments"], {})

    def test_unknown_parts_are_flagged_not_searched(self):
        finder = _FakeFinder(["NEW1"])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Discontinued at DigiKey"}, finder,
        )

        part = run["parts"][0]
        self.assertEqual(part["lifecycle"]["value"]["risk_level"], "Unknown")
        self.assertEqual(finder.first_pass, [])
        self.assertEqual(
            codes(part["candidates"]["issues"]), ["alternatives_flagged_unknown_risk"],
        )
        report = render_report(run, "markdown")["value"]
        self.assertIn("Flag: risk level Unknown", report)

    def test_high_and_medium_parts_are_searched(self):
        finder = _FakeFinder(["NEW1"])
        run, _ = run_bom(
            [(MAKER, "TL072CDR"), (MAKER, "NE5532DR"), (MAKER, "LM358DR")],
            {"TL072CDR": "Obsolete", "NE5532DR": "Not For New Designs", "LM358DR": "Active"},
            finder,
        )

        self.assertEqual(
            [request["original"]["value"] for request in finder.first_pass],
            ["TL072CDR", "NE5532DR"],
        )
        request = finder.first_pass[0]
        self.assertEqual(request["original"], identity("TL072CDR"))
        self.assertEqual(request["context"]["scope"], "replacement")
        self.assertEqual(request["lifecycle"]["value"]["risk_level"], "High")
        self.assertNotIn("candidates", request)
        self.assertEqual(
            [len(part["assessments"]) for part in run["parts"]], [1, 1, 0],
        )

    def test_progress_reports_candidates_only_for_searched_lines(self):
        events = []
        run_bom(
            [(MAKER, "TL072CDR"), (MAKER, "LM358DR")],
            {"TL072CDR": "Obsolete", "LM358DR": "Active"},
            _FakeFinder(["NEW1"]), progress=lambda *event: events.append(event),
        )

        self.assertIn(("candidates", 1, 2), events)
        self.assertNotIn(("candidates", 2, 2), events)

    def test_lines_without_a_resolved_identity_get_no_search(self):
        finder = _FakeFinder(["NEW1"])
        run, _ = run_bom([("", "TL072CDR")], {"TL072CDR": "Obsolete"}, finder)

        self.assertEqual(finder.first_pass, [])
        self.assertEqual(run["parts"][0]["candidates"]["status"], "not_attempted")


class CandidateCheckTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_at_most_three_candidates_are_kept_and_checked(self):
        finder = _FakeFinder(["NEW1", "NEW2", "NEW3", "NEW4", "NEW5"])
        run, digikey = run_bom([(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder)

        part = run["parts"][0]
        kept = [c["candidate_id"] for c in part["candidates"]["value"]]
        self.assertEqual(kept, ["cand_NEW1", "cand_NEW2", "cand_NEW3"])
        self.assertEqual(sorted(part["assessments"]), sorted(kept))
        self.assertEqual(digikey.product_calls, [ORIGINAL, "NEW1", "NEW2", "NEW3"])
        self.assertIn("alternatives_capped", codes(part["candidates"]["issues"]))

    def test_only_the_top_candidate_gets_the_full_lifecycle_check(self):
        researcher = _Researcher()
        notices = {name: [{
            "PcnLink": f"https://example.test/pcn/{name}",
            "PcnChangeDate": "2026-01-02",
            "PcnType": "Assembly site change",
        }] for name in ("NEW1-ND", "NEW2-ND", "NEW3-ND")}
        finder = _FakeFinder(["NEW1", "NEW2", "NEW3"])
        run, digikey = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            notices=notices, researcher=researcher,
        )

        part = run["parts"][0]
        self.assertEqual(digikey.pcn_calls, ["NEW1-ND"])
        self.assertEqual(researcher.subjects, ["NEW1"])
        checks = {
            cid: part["assessments"][cid]["value"]["lifecycle"]
            for cid in ("cand_NEW1", "cand_NEW2", "cand_NEW3")
        }
        self.assertNotIn("digikey_pcn_skipped", codes(checks["cand_NEW1"]["issues"]))
        for cid in ("cand_NEW2", "cand_NEW3"):
            self.assertIn("digikey_pcn_skipped", codes(checks[cid]["issues"]))
            self.assertIn("research_light_check", codes(checks[cid]["issues"]))

    def test_one_full_check_per_part_across_a_bom(self):
        finder = _FakeFinder(["NEW1", "NEW2"])
        run, digikey = run_bom(
            [(MAKER, "LM324DR"), (MAKER, "TL074CDR")],
            {"LM324DR": "Obsolete", "TL074CDR": "Last Time Buy"}, finder,
        )

        self.assertEqual(digikey.pcn_calls, ["NEW1-ND", "NEW1-ND"])
        self.assertEqual(len(run["parts"]), 2)

    def test_candidates_are_checked_against_the_requirements(self):
        original_range = evidence("ev-orig-temp", ORIGINAL, "Operating temperature -40°C to 85°C")
        finder = _FakeFinder(["NEW1"], specifications={"NEW1": [
            evidence("ev-new1-temp", "NEW1", "Operating temperature -40°C to 125°C"),
        ]}, extra_evidence=[original_range])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        assessment = run["parts"][0]["assessments"]["cand_NEW1"]
        self.assertEqual(assessment["status"], "complete")
        self.assertEqual(assessment["value"]["technical_status"], "compatible")
        self.assertEqual(
            sorted(assessment["value"]["evidence_ids"]), ["ev-new1-temp", "ev-orig-temp"],
        )


class NearMissTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_near_miss_runs_once_for_the_candidates_that_failed_a_check(self):
        # NEW1 fails the temperature check; NEW2 publishes nothing, so it went through none.
        finder = _FakeFinder(["NEW1", "NEW2"], specifications={"NEW1": [
            evidence("ev-new1-temp", "NEW1", "Operating temperature 0°C to 70°C"),
        ]}, extra_evidence=[ORIGINAL_RANGE])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        self.assertEqual(len(finder.first_pass), 1)
        self.assertEqual(len(finder.near_miss), 1)
        request = finder.near_miss[0]
        self.assertEqual([c["candidate_id"] for c in request["candidates"]], ["cand_NEW1"])
        self.assertEqual(sorted(request["checks"]), ["cand_NEW1"])
        part = run["parts"][0]
        issues = part["candidates"]["issues"]
        near = [i for i in issues if i["code"] == "alternatives_near_miss"]
        self.assertEqual([i["scope"] for i in near], ["candidate:cand_NEW1"])
        self.assertEqual(
            [c["reason"] for c in part["candidates"]["value"]],
            ["NEW1 is a DigiKey cross.", "NEW2 is a DigiKey cross."],
            "the first-pass reasons stay; explanations travel as issues",
        )
        self.assertIn("alternatives_question", codes(issues))
        none_passed = next(i for i in issues if i["code"] == "alternatives_none_passed")
        self.assertIn("None of the 1 candidate passed", none_passed["message"])
        unchecked = next(i for i in issues if i["code"] == "alternatives_unchecked")
        self.assertIn("NEW2", unchecked["message"])
        self.assertIn("no data", unchecked["message"])

    def test_without_requirements_candidates_are_found_but_not_checked(self):
        finder = _FakeFinder(["NEW1", "NEW2"])
        run, _ = run_bom([(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder)

        part = run["parts"][0]
        issues = part["candidates"]["issues"]
        self.assertEqual(finder.near_miss, [], "nothing failed, so there is no near miss")
        self.assertNotIn("alternatives_none_passed", codes(issues))
        unchecked = next(i for i in issues if i["code"] == "alternatives_unchecked")
        self.assertIn("No requirements were given", unchecked["message"])
        self.assertIn("NEW1, NEW2", unchecked["message"])
        self.assertEqual(
            [c["candidate_id"] for c in part["candidates"]["value"]], ["cand_NEW1", "cand_NEW2"],
            "the candidates are still shown",
        )

    def test_candidates_without_data_are_unchecked_not_near_misses(self):
        finder = _FakeFinder(["NEW1"])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        issues = run["parts"][0]["candidates"]["issues"]
        self.assertEqual(finder.near_miss, [])
        self.assertNotIn("alternatives_none_passed", codes(issues))
        self.assertIn("alternatives_unchecked", codes(issues))

    def test_no_near_miss_when_a_candidate_passed(self):
        original_range = evidence("ev-orig-temp", ORIGINAL, "Operating temperature -40°C to 85°C")
        finder = _FakeFinder(["NEW1", "NEW2"], specifications={"NEW2": [
            evidence("ev-new2-temp", "NEW2", "Operating temperature -40°C to 125°C"),
        ]}, extra_evidence=[original_range])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        self.assertEqual(len(finder.first_pass), 1)
        self.assertEqual(finder.near_miss, [])
        self.assertNotIn(
            "alternatives_near_miss", codes(run["parts"][0]["candidates"]["issues"]),
        )
        unchecked = [
            i for i in run["parts"][0]["candidates"]["issues"] if i["code"] == "alternatives_unchecked"
        ]
        self.assertEqual(len(unchecked), 1, "NEW1 is still explained though NEW2 passed")
        self.assertIn("(NEW1)", unchecked[0]["message"])

    def test_an_obsolete_candidate_with_no_checks_is_a_near_miss_not_unchecked(self):
        # Itself High risk is a failure the product counts, though no check ran.
        finder = _FakeFinder(["NEW1"])
        run, _ = run_bom([(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete", "NEW1": "Obsolete"}, finder)

        issues = run["parts"][0]["candidates"]["issues"]
        self.assertEqual(len(finder.near_miss), 1)
        self.assertIn("alternatives_none_passed", codes(issues))
        self.assertNotIn("alternatives_unchecked", codes(issues))

    def test_a_failed_search_gets_no_checks_and_no_near_miss(self):
        def failing_finder(request):
            failing_finder.calls += 1
            return outcome(status="failed", issues=[{
                "kind": "operational", "code": "w4_source_failed",
                "message": "Every source failed.", "scope": "invoke_alternative_finder",
            }])
        failing_finder.calls = 0

        run, _ = run_bom([(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, failing_finder)

        part = run["parts"][0]
        self.assertEqual(failing_finder.calls, 1)
        self.assertEqual(part["candidates"]["status"], "failed")
        self.assertEqual(part["assessments"], {})
        report = render_report(run, "markdown")["value"]
        self.assertIn("w4_source_failed", report)


class ReportTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_candidates_checks_and_near_misses_reach_both_formats(self):
        narrow = "Operating temperature 0°C to 70°C"
        finder = _FakeFinder(["NEW1", "NEW2", "NEW3"], specifications={
            "NEW2": [evidence("ev-new2-temp", "NEW2", narrow)],
            "NEW3": [evidence("ev-new3-temp", "NEW3", narrow)],
        }, extra_evidence=[ORIGINAL_RANGE])
        run, _ = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        markdown = render_report(run, "markdown")["value"]
        for text in (
            "### Candidate cand_NEW1 — NEW1",
            "- Reason: NEW1 is a DigiKey cross.",
            "Unknown: Same or wider temperature range",
            "Candidate lifecycle (full check",
            "Candidate lifecycle (light check",
            "- Near miss: Near miss for cand_NEW2: no temperature data.",
            "Is a wider package acceptable?",
            "alternatives_none_passed",
            "alternatives_unchecked",
            "- Technical: not checked",
            "- Technical: incompatible",
        ):
            with self.subTest(text=text):
                self.assertIn(text, markdown)
        self.assertLess(
            markdown.index("Candidate cand_NEW1"), markdown.index("Candidate cand_NEW2"),
        )
        self.assertLess(
            markdown.index("Candidate cand_NEW2"), markdown.index("Candidate cand_NEW3"),
        )
        html = render_report(run, "html")["value"]
        self.assertIn("Near miss: Near miss for cand_NEW3", html)


class RealFinderTests(unittest.TestCase):
    """The real Alternative Finder with fake sources and a fake model."""

    def setUp(self):
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)

    def tearDown(self):
        configure_evidence_researcher(None)

    def test_the_real_finder_runs_offline_and_unchecked_candidates_get_no_near_miss(self):
        crosses = {
            "ProductSubstitutesCount": 4,
            "ProductSubstitutes": [{
                "SubstituteType": "Direct",
                "ManufacturerProductNumber": mpn,
                "Manufacturer": {"Id": 296, "Name": MAKER},
                "DigiKeyProductNumber": f"296-{mpn}-ND",
                "QuantityAvailable": 100,
                "ProductUrl": f"https://www.digikey.com/en/products/detail/{mpn}",
                "Description": "IC OPAMP",
            } for mpn in ("NEW1", "NEW2", "NEW3", "NEW4")],
        }
        w4_digikey = FakeDigiKey(
            substitutions={ORIGINAL: crosses},
            product_details={ORIGINAL: {"Product": {"ManufacturerProductNumber": ORIGINAL}}},
        )
        original = identity(ORIGINAL)
        ids = [candidate_id(original, mpn, MAKER) for mpn in ("NEW1", "NEW2", "NEW3")]
        model = FakeModel(
            {"successors": []},
            W4ModelError("model_unavailable", "explanations are templates here"),
            {
                "candidates": {
                    cid: {"reason": "No temperature range is published for this part.",
                          "missing_information": []}
                    for cid in ids
                },
                "unresolved_questions": [],
            },
        )
        finder = partial(
            invoke_alternative_finder,
            sources=Sources(cache=self.cache, digikey=w4_digikey),
            model=model, cache=self.cache,
        )

        run, digikey = run_bom(
            [(MAKER, ORIGINAL)], {ORIGINAL: "Obsolete"}, finder,
            requirements=["temperature_range"],
        )

        part = run["parts"][0]
        self.assertEqual([c["candidate_id"] for c in part["candidates"]["value"]], ids)
        self.assertEqual(sorted(part["assessments"]), sorted(ids))
        self.assertEqual(len(digikey.pcn_calls), 1)
        # No candidate publishes a temperature range: none went through a check.
        self.assertEqual(
            [r["schema_name"] for r in model.requests], ["w4_successors", "w4_explanations"],
        )
        self.assertEqual(
            codes(part["candidates"]["issues"]).count("alternatives_unchecked"), 1,
        )
        self.assertNotIn("alternatives_near_miss", codes(part["candidates"]["issues"]))
        markdown = render_report(run, "markdown")["value"]
        self.assertIn("- Technical: not checked", markdown)
        self.assertIn("NEW3", markdown)
        self.assertNotIn("### Candidate " + candidate_id(original, "NEW4", MAKER), markdown)


if __name__ == "__main__":
    unittest.main()
