"""The Alternative Finder benchmark: replay, per-stage funnel and the report.

Offline. The recording is made here, from the usual source and model doubles,
by the real recorder, so it has the committed recording's exact format.
"""
import json
import tempfile
import unittest
from pathlib import Path

from bom_scaffold.alternatives.benchmark import FUNNEL, render_report, run_benchmark
from bom_scaffold.alternatives.model import W4ModelError
from bom_scaffold.alternatives.recording import FinderRecording, PartChoice, record_part
from tests.support import FakeDigiKey, FakeModel
from tests.test_alternative_pipeline import fixture, substitutes


GENERATED_AT = "2026-10-16T12:00:00+00:00"
# Offered by the fixture category in both scenarios.
PACKAGE_FILTER = {"filters": {"16": ["226185"]}}


def choice(mpn: str, maker: str = "Texas Instruments", role: str = "at_risk") -> PartChoice:
    return PartChoice(
        subject={"kind": "mpn", "value": mpn, "namespace": maker},
        category="rf", role=role, expect="Obsolete", why="test part",
    )


def spec(subject: dict, name: str, value: str, index: int) -> dict:
    return {
        "evidence_id": f"ev_spec{index}",
        "subject": dict(subject),
        "claim": f'DigiKey lists {name} = "{value}"',
        "source_locator": "https://www.digikey.com/p/1",
        "publisher": "DigiKey",
        "retrieved_at": "2026-10-16T08:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


def lifecycle(subject: dict, *, specified: bool = True) -> dict:
    """High risk; with the three specifications the replacement checks read."""
    evidence = [
        spec(subject, "Voltage - Supply", "2V ~ 3.3V", 1),
        spec(subject, "Operating Temperature", "-20°C ~ 70°C", 2),
        spec(subject, "Package / Case", "20-VFQFN Exposed Pad", 3),
    ] if specified else []
    return {
        "status": "complete",
        "value": {"subject": dict(subject), "risk_level": "High"},
        "issues": [],
        "evidence": evidence,
    }


def digikey(**overrides) -> FakeDigiKey:
    answers = {
        "substitutions": substitutes(("CC2500-RTB1", "Direct")),
        "product_details": fixture("digikey", "product_details.json"),
        "filter_options": fixture("digikey", "category_filter_options.json"),
        "keyword_search": fixture("digikey", "keyword_search_parametric.json"),
    }
    answers.update(overrides)
    return FakeDigiKey(**answers)


def model() -> FakeModel:
    # Per scenario: successors (the spec records are offered as notices), filters, explanations.
    one = [{"successors": []}, PACKAGE_FILTER, W4ModelError("model_unavailable", "down")]
    return FakeModel(*one, *one)


FOUND = choice("CC2400-RTB1")
EMPTY = choice("LM3914N-1/NOPB")
GAP = choice("GAP-PART-1")
CONTROL = choice("RC0402FR-0710KL", "Yageo", role="control")
MISSING = choice("NEVER-RECORDED")


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        recording = FinderRecording(Path(cls.folder.name))
        stamp = lambda: "2026-10-16T09:00:00+00:00"  # noqa: E731
        for part, arguments in (
            (FOUND, {"digikey": digikey(), "model": model(),
                     "lifecycle": lifecycle(FOUND.subject)}),
            (EMPTY, {"digikey": digikey(substitutions=substitutes()), "model": None,
                     "lifecycle": lifecycle(EMPTY.subject, specified=False)}),
            (GAP, {"digikey": digikey(), "model": model(), "lifecycle": lifecycle(GAP.subject)}),
            (CONTROL, {"digikey": digikey(), "model": model(),
                       "lifecycle": lifecycle(CONTROL.subject)}),
        ):
            recording.save_part(record_part(
                part, nexar=None, lifecycle_source="assess_lifecycle",
                nexar_health="w4_nexar_disabled", now=stamp, **arguments,
            ))
        # Take the substitutions answer out of one part: a hole in the recording.
        path = Path(cls.folder.name) / "parts" / "GAP-PART-1.json"
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["calls"]["digikey"] = [
            call for call in saved["calls"]["digikey"] if call["call"] != "substitutions"
        ]
        path.write_text(json.dumps(saved), encoding="utf-8")

        cls.results = run_benchmark(
            recording, [FOUND, EMPTY, GAP, CONTROL, MISSING], now=lambda: GENERATED_AT
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def row(self, part: PartChoice, scenario: str) -> dict:
        return next(
            row for row in self.results["rows"]
            if row["part"] == part.subject["value"] and row["scenario"] == scenario
        )

    def test_every_recorded_part_runs_in_both_scenarios(self) -> None:
        seen = {(row["part"], row["scenario"]) for row in self.results["rows"]}
        for part in (FOUND, EMPTY, GAP, CONTROL):
            for scenario in ("none", "all"):
                self.assertIn((part.subject["value"], scenario), seen)
        self.assertEqual(self.row(FOUND, "all")["requirements"],
                         ["supply_voltage_range", "temperature_range", "package"])
        self.assertEqual(self.row(FOUND, "none")["requirements"], [])

    def test_the_funnel_counts_candidates_after_every_stage(self) -> None:
        funnel = self.row(FOUND, "all")["funnel"]

        self.assertEqual(list(funnel), list(FUNNEL))
        self.assertEqual(funnel["sources"], 2, "one substitute and one parametric product")
        self.assertEqual(funnel["merge"], 2)
        self.assertEqual(funnel["cap"], 2)
        self.assertEqual(funnel["integration_cap"], 2)
        self.assertEqual(funnel["passed"], 1)
        self.assertIsNone(self.row(FOUND, "all")["lost_at"])

    def test_each_stage_keeps_its_status_and_error_code(self) -> None:
        stages = {stage["stage"]: stage for stage in self.row(FOUND, "all")["stages"]}

        self.assertEqual(stages["substitutions"]["status"], "ok")
        self.assertEqual(stages["nexar"]["status"], "skipped")
        self.assertEqual(stages["nexar"]["error_code"], "w4_nexar_disabled")
        self.assertEqual(stages["parametric"]["detail"]["filters_chosen"], 1)

    def test_lost_at_names_the_first_stage_that_reached_zero(self) -> None:
        self.assertEqual(self.row(EMPTY, "all")["lost_at"], "sources")

    def test_candidates_that_went_through_no_check_are_unchecked_not_failed(self) -> None:
        # Without requirements nothing is checked: nothing passed, and nothing failed either.
        row = self.row(FOUND, "none")

        self.assertEqual(row["funnel"]["passed"], 0)
        self.assertEqual(row["lost_at"], "unchecked")
        self.assertEqual({c["outcome"] for c in row["candidates"]}, {"unchecked"})

    def test_the_checked_candidates_are_the_ones_the_integration_checks(self) -> None:
        candidates = self.row(FOUND, "all")["candidates"]

        self.assertEqual(len(candidates), 2)
        passed = [candidate for candidate in candidates if candidate["passed"]]
        self.assertEqual(len(passed), 1)
        self.assertEqual(len(passed[0]["checks_passed"]), 3)
        self.assertEqual(
            sorted(candidate["outcome"] for candidate in candidates), ["passed", "unchecked"],
            "the substitute publishes no specification, so its checks are all unknown",
        )
        self.assertEqual(self.row(FOUND, "none")["candidates"][0]["checks_passed"], [])

    def test_a_recording_gap_is_never_an_empty_answer(self) -> None:
        row = self.row(GAP, "all")

        self.assertEqual(row["lost_at"], "recording gap")
        self.assertIn("substitutions", row["gap"])
        self.assertIsNone(row["funnel"]["passed"])
        self.assertEqual(self.results["totals"]["all"]["at_risk"]["gaps"], 1)

    def test_a_part_without_a_recording_is_listed_not_run(self) -> None:
        self.assertEqual(self.results["not_recorded"], ["NEVER-RECORDED"])
        self.assertNotIn("NEVER-RECORDED", {row["part"] for row in self.results["rows"]})

    def test_source_health_is_reported_per_part(self) -> None:
        health = {entry["part"]: entry for entry in self.results["health"]}

        self.assertEqual(health["CC2400-RTB1"]["nexar"], "w4_nexar_disabled")
        self.assertTrue(health["CC2400-RTB1"]["model_reachable"])
        self.assertIsNone(health["LM3914N-1/NOPB"]["model_reachable"])
        self.assertEqual(health["CC2400-RTB1"]["lifecycle_source"], "assess_lifecycle")

    def test_the_headline_counts_at_risk_parts_with_a_passed_candidate(self) -> None:
        headline = self.results["headline"]

        self.assertEqual(headline["scenario"], "all")
        self.assertEqual(headline["model"], "qwen")
        self.assertEqual({row["model"] for row in self.results["rows"]}, {"qwen"})
        self.assertEqual((headline["passed"], headline["parts"]), (1, 3))
        self.assertEqual(self.results["totals"]["all"]["control"]["with_passed"], 1)

    def test_the_results_are_plain_json_and_stable(self) -> None:
        again = run_benchmark(
            FinderRecording(Path(self.folder.name)),
            [FOUND, EMPTY, GAP, CONTROL, MISSING],
            now=lambda: GENERATED_AT,
        )

        self.assertEqual(json.loads(json.dumps(self.results)), self.results)
        self.assertEqual(again, self.results)

    def test_the_report_has_the_headline_funnel_lost_at_and_health(self) -> None:
        report = render_report(self.results)

        self.assertIn("1 of 3 at-risk parts", report)
        self.assertIn("| CC2400-RTB1 |", report)
        self.assertIn("1 (1 of 21 filters)", report, "parametric count with the filters chosen")
        self.assertIn("0 empty", report, "an empty source says so beside its count")
        self.assertIn("Lost at", report)
        self.assertIn("recording gap", report)
        self.assertIn("## Source health", report)
        self.assertIn("NEVER-RECORDED", report)


if __name__ == "__main__":
    unittest.main()
