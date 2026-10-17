"""The Alternative Finder benchmark: replay, per-stage funnel and the report.

Offline. The recording is made here, from the usual source and model doubles,
by the real recorder, so it has the committed recording's exact format.
"""
import json
import tempfile
import unittest
from pathlib import Path

from bom_scaffold.alternatives.benchmark import FUNNEL, oracle_model, render_report, run_benchmark
from bom_scaffold.alternatives.discovery import filter_options_for_model
from bom_scaffold.alternatives.model import W4ModelError, choose_parametric_filters
from bom_scaffold.alternatives.oracle import notice_part_numbers
from bom_scaffold.alternatives.recording import (
    DATA, FinderRecording, PartChoice, read_json, record_part, write_json,
)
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


def notice(subject: dict, text: str) -> dict:
    return {**spec(subject, "", "", 9), "evidence_id": "ev_pcn1", "claim": text}


SPECIFICATIONS = {
    "Voltage - Supply": "2V ~ 3.3V",
    "Operating Temperature": "-20°C ~ 70°C",
    "Package / Case": "20-VFQFN Exposed Pad",
}


def lifecycle(
    subject: dict, *, specified: bool = True, notices: tuple = (),
    changed: dict[str, str | None] | None = None,
) -> dict:
    """High risk; with the three specifications the replacement checks read.

    ``changed`` replaces a specification by name, or drops it with None.
    """
    published = {**SPECIFICATIONS, **(changed or {})}
    evidence = [
        spec(subject, name, value, index)
        for index, (name, value) in enumerate(published.items(), start=1)
        if value is not None
    ] if specified else []
    evidence += [notice(subject, text) for text in notices]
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
# Its notice names a successor that only the oracle reads out of it.
SUCCEEDED = choice("CC2400-OLD")
SUCCESSOR_NOTICE = "PCN 20/Aug/2008: CC2400-OLD is discontinued; order CC2400-RTB1 instead."
# The parametric product publishes -40°C ~ 85°C: wider than -55°C ~ 125°C fails.
FAILING = choice("CC2401-WIDE")
# No package published for the original: that check has no data, the other two pass.
PARTLY = choice("CC2402-NOPKG")
PARTS = [FOUND, EMPTY, GAP, CONTROL, SUCCEEDED, FAILING, PARTLY, MISSING]
# The fixture product's own values for the filters the "all" scenario offers.
ORACLE_FILTERS = {"252": ["212617"], "16": ["226185"], "1291": ["226196"]}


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
            (FAILING, {"digikey": digikey(), "model": model(), "lifecycle": lifecycle(
                FAILING.subject, changed={"Operating Temperature": "-55°C ~ 125°C"})}),
            (PARTLY, {"digikey": digikey(), "model": model(), "lifecycle": lifecycle(
                PARTLY.subject, changed={"Package / Case": None})}),
            (SUCCEEDED, {"digikey": digikey(product_details={
                             "CC2400-OLD": fixture("digikey", "product_details.json"),
                             "CC2400-RTB1": fixture("digikey", "product_details.json"),
                         }), "model": model(),
                         "lifecycle": lifecycle(
                             SUCCEEDED.subject, specified=False, notices=(SUCCESSOR_NOTICE,))}),
        ):
            recording.save_part(record_part(
                part, nexar=None, lifecycle_source="assess_lifecycle",
                nexar_health="w4_nexar_disabled", now=stamp, **arguments,
            ))
        # Take the substitutions answer out of one part: a hole in the recording.
        path = Path(cls.folder.name) / "parts" / "GAP-PART-1.json.gz"
        saved = read_json(path)
        saved["calls"]["digikey"] = [
            call for call in saved["calls"]["digikey"] if call["call"] != "substitutions"
        ]
        write_json(path, saved)

        cls.recording = recording
        cls.results = run_benchmark(recording, PARTS, now=lambda: GENERATED_AT)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def row(self, part: PartChoice, scenario: str, model: str = "qwen") -> dict:
        return next(
            row for row in self.results["rows"]
            if row["part"] == part.subject["value"] and row["scenario"] == scenario
            and row["model"] == model
        )

    def test_every_recorded_part_runs_in_both_scenarios_with_every_model(self) -> None:
        seen = {(row["part"], row["scenario"], row["model"]) for row in self.results["rows"]}
        self.assertEqual(self.results["models"], ["none", "qwen", "oracle"])
        for part in (FOUND, EMPTY, GAP, CONTROL, SUCCEEDED):
            for scenario in ("none", "all"):
                for model_name in ("none", "qwen", "oracle"):
                    self.assertIn((part.subject["value"], scenario, model_name), seen)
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

    def test_without_labels_no_row_is_scored(self) -> None:
        self.assertIsNone(self.results["labelled"])
        self.assertNotIn("labelled", self.row(FOUND, "all"))
        self.assertNotIn("Against the labels", render_report(self.results))

    def test_with_labels_every_row_is_scored_and_reported(self) -> None:
        found = self.row(FOUND, "all")["found"]
        self.assertEqual(len(found), 2)
        labels = {"parts": {"CC2400-RTB1": {"labels": [
            {"mpn": found[0], "grade": "drop_in", "tier": "digikey_typed"},
            {"mpn": found[1], "grade": "wrong", "tier": "spec_rule"},
        ]}}}
        results = run_benchmark(self.recording, [FOUND, EMPTY], labels=labels, now=lambda: GENERATED_AT)

        scored = next(r for r in results["rows"] if r["scenario"] == "all" and r["model"] == "qwen"
                      and r["part"] == "CC2400-RTB1")
        self.assertTrue(scored["labelled"]["cuts"]["integration_cap"]["hit"])
        unlabelled_part = next(r for r in results["rows"] if r["part"] == EMPTY.subject["value"])
        self.assertIsNone(unlabelled_part["labelled"], "a part with no labels is not scored")
        headline = results["labelled"]["headline"]
        self.assertEqual((headline["hits"], headline["parts"]), (1, 1))
        self.assertEqual(results["labelled"]["by_category"]["rf"]["finder_cap"]["precision_drop_in"], 0.5)
        self.assertIn("**Labelled headline:** 1 of 1 at-risk parts", render_report(results))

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
        passed = [candidate for candidate in candidates if candidate["product_passed"]]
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
        for model_name in ("none", "qwen", "oracle"):
            self.assertEqual(self.results["totals"]["all"][model_name]["at_risk"]["gaps"], 1)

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
        self.assertEqual((headline["passed"], headline["parts"]), (2, 6), "FOUND and PARTLY")
        self.assertEqual(headline["product_passed"], 1, "PARTLY's candidate is only partly checked")
        self.assertEqual(self.results["totals"]["all"]["qwen"]["control"]["with_passed"], 1)

    def test_the_results_are_plain_json_and_stable(self) -> None:
        again = run_benchmark(
            FinderRecording(Path(self.folder.name)), PARTS, now=lambda: GENERATED_AT
        )

        self.assertEqual(json.loads(json.dumps(self.results)), self.results)
        self.assertEqual(again, self.results)

    def test_the_report_has_the_headline_funnel_lost_at_and_health(self) -> None:
        report = render_report(self.results)

        self.assertIn("2 of 6 at-risk parts", report)
        self.assertIn("would show one for 1 of them", report)
        self.assertIn("| CC2400-RTB1 |", report)
        self.assertIn("1 (1 of 21 filters)", report, "parametric count with the filters chosen")
        self.assertIn("0 empty", report, "an empty source says so beside its count")
        self.assertIn("Lost at", report)
        self.assertIn("recording gap", report)
        self.assertIn("## Source health", report)
        self.assertIn("NEVER-RECORDED", report)

    def test_the_report_compares_the_variants_per_stage_and_per_part(self) -> None:
        report = render_report(self.results)

        self.assertIn("## Variants compared", report)
        self.assertIn("| oracle | at_risk | 6 |", report)
        self.assertIn("## Lost at, by model", report)
        self.assertIn("## Funnel: scenario `all`, model oracle", report)
        self.assertIn("| LM3914N-1/NOPB | all | sources | sources | unchecked |", report,
                      "a loss with Qwen that the oracle recovers")

    # ---- passed, failed and unchecked -----------------------------------

    def test_each_checked_candidate_is_passed_failed_or_unchecked(self) -> None:
        self.assertEqual(self.row(FOUND, "all")["outcomes"],
                         {"passed": 1, "failed": 0, "unchecked": 1})
        self.assertEqual(self.row(FAILING, "all")["outcomes"],
                         {"passed": 0, "failed": 1, "unchecked": 1})
        self.assertEqual(self.row(FAILING, "all")["lost_at"], "passed")

    def test_without_requirements_every_candidate_is_unchecked_never_failed(self) -> None:
        for part in (FOUND, FAILING, PARTLY):
            row = self.row(part, "none")
            checked = row["funnel"]["integration_cap"]
            self.assertGreater(checked, 0)
            self.assertEqual(row["outcomes"], {"passed": 0, "failed": 0, "unchecked": checked})
            self.assertEqual(row["lost_at"], "unchecked")
            for candidate in row["candidates"]:
                # Zero checks: none passed, failed, or lacked data; none was asked for.
                self.assertEqual(
                    (candidate["checks_passed"], candidate["checks_failed"], candidate["checks_unknown"]),
                    ([], [], []),
                )
                self.assertEqual(candidate["check_status"], "complete")

    def test_a_candidate_with_only_unknown_checks_is_unchecked(self) -> None:
        # Listed by DigiKey Substitutions, which publishes no specification.
        listed = self.row(FOUND, "all")["candidates"][0]

        self.assertEqual(len(listed["checks_unknown"]), 3)
        self.assertEqual(listed["outcome"], "unchecked")
        self.assertFalse(listed["partly_checked"])

    def test_a_candidate_that_passed_every_check_it_went_through_is_passed(self) -> None:
        # Two checks passed and the package had no data: Passed, marked as partly checked,
        # though the product, which wants every requirement met, would not show it.
        partly = next(c for c in self.row(PARTLY, "all")["candidates"] if c["checks_passed"])

        self.assertEqual((len(partly["checks_passed"]), len(partly["checks_unknown"])), (2, 1))
        self.assertEqual(partly["outcome"], "passed")
        self.assertTrue(partly["partly_checked"])
        self.assertFalse(partly["product_passed"])
        self.assertEqual(self.row(PARTLY, "all")["funnel"]["passed"], 1)

    def test_the_totals_count_the_three_outcomes(self) -> None:
        qwen = self.results["totals"]["all"]["qwen"]["at_risk"]

        # FOUND 1/0/1, FAILING 0/1/1, PARTLY 1/0/1, SUCCEEDED 0/0/2.
        self.assertEqual(qwen["outcomes"], {"passed": 2, "failed": 1, "unchecked": 5})
        self.assertEqual(qwen["partly_checked"], 1)
        self.assertEqual(qwen["check_errors"], 0)
        self.assertEqual(self.results["totals"]["none"]["qwen"]["at_risk"]["outcomes"]["failed"], 0)

    def test_the_report_shows_the_three_outcomes(self) -> None:
        report = render_report(self.results)

        self.assertIn("| Checked | Passed | Failed | Unchecked | Lost at |", report)
        self.assertIn("| CC2401-WIDE | at_risk | High | 0 empty | 1 | skipped (w4_nexar_disabled) "
                      "| 1 (1 of 21 filters) | 2 | 2 | 2 | 0 | 1 | 1 | passed |", report)

    # ---- the model variants ----------------------------------------------

    def test_without_a_model_neither_successors_nor_parametric_search_run(self) -> None:
        row = self.row(FOUND, "all", "none")
        stages = {stage["stage"]: stage for stage in row["stages"]}

        self.assertEqual(stages["parametric"]["error_code"], "w4_model_unavailable")
        self.assertEqual(row["funnel"]["sources"], 1, "the substitute alone")

    def test_the_oracle_chooses_the_originals_own_values_from_a_recorded_category(self) -> None:
        category = next(Path(self.folder.name, "categories").glob("*.json.gz"))
        options = filter_options_for_model(read_json(category))

        chosen = choose_parametric_filters(
            oracle_model(self.recording, FOUND),
            options=options,
            requirements=["supply_voltage_range", "temperature_range", "package"],
            specifications=[
                ("Voltage - Supply", "2V ~ 3.3V"),
                ("Operating Temperature", "-20°C ~ 70°C"),
                ("Package / Case", "20-VFQFN Exposed Pad"),
            ],
        )

        # Voltage - Supply is offered, but the original's 1.6V ~ 2V was pruned
        # from its values: a loss the oracle cannot recover, by design.
        self.assertEqual(chosen.value, ORACLE_FILTERS)
        self.assertEqual(chosen.issues, [])

    def test_the_oracle_runs_on_the_recording_without_a_gap(self) -> None:
        row = self.row(FOUND, "all", "oracle")
        stages = {stage["stage"]: stage for stage in row["stages"]}

        self.assertIsNone(row["gap"])
        self.assertEqual(stages["parametric"]["detail"]["filters_chosen"], len(ORACLE_FILTERS))
        self.assertEqual(stages["explain"]["error_code"], "w4_oracle_writes_no_text")

    def test_a_successor_only_the_oracle_reads_from_the_notice(self) -> None:
        qwen = self.row(SUCCEEDED, "all", "qwen")
        oracle = {stage["stage"]: stage for stage in self.row(SUCCEEDED, "all", "oracle")["stages"]}

        self.assertEqual(
            {stage["stage"]: stage for stage in qwen["stages"]}["successors"]["count_out"], 0
        )
        self.assertEqual(oracle["successors"]["status"], "ok")
        self.assertEqual(
            (oracle["successors"]["count_in"], oracle["successors"]["count_out"]), (1, 1)
        )
        self.assertEqual(
            [c["mpn"] for c in self.row(SUCCEEDED, "all", "oracle")["candidates"]],
            ["CC2400-RTB1"],
        )

    def test_the_totals_are_kept_per_model(self) -> None:
        totals = self.results["totals"]["all"]

        self.assertEqual(list(totals), ["none", "qwen", "oracle"])
        self.assertEqual(list(totals["oracle"]["at_risk"]["parts_after"]), list(FUNNEL))
        self.assertEqual(
            totals["qwen"]["at_risk"]["candidates_after"]["sources"],
            sum(
                row["funnel"]["sources"] or 0 for row in self.results["rows"]
                if row["scenario"] == "all" and row["model"] == "qwen" and row["role"] == "at_risk"
            ),
        )


class OracleTests(unittest.TestCase):
    def test_the_oracle_chooses_the_originals_own_values_in_the_committed_recording(self) -> None:
        # MC7805CT in the regulator category 699, as DigiKey answered on recording.
        recording = FinderRecording(DATA)
        options = filter_options_for_model(
            read_json(DATA / "categories" / "699.json.gz")
        )

        chosen = choose_parametric_filters(
            recording.oracle(choice("MC7805CT", "onsemi").subject),
            options=options,
            requirements=["supply_voltage_range", "temperature_range", "package"],
        )

        # Operating Temperature 0°C ~ 125°C, Package / Case TO-220-3, Voltage - Input (Max) 35V.
        self.assertEqual(chosen.value, {"252": ["38908"], "16": ["413148"], "573": ["194844"]})

    def test_every_part_number_in_a_notice_but_the_original_dates_and_values(self) -> None:
        self.assertEqual(
            notice_part_numbers(
                "PCN 20/Aug/2008 (effective 2027-07-29T05:00): MC7805CT replaced by "
                "MC7805CTG and LM340T-5.0/NOPB; 3.3V and 2.4GHz parts unaffected. MC7805CTG.",
                original="MC7805CT",
            ),
            ["MC7805CTG", "LM340T-5.0/NOPB"],
        )

    def test_the_oracle_calls_only_what_the_recording_lacks(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            recording = FinderRecording(Path(folder))
            recording.save_part(record_part(
                FOUND, digikey=digikey(), nexar=None, model=None,
                lifecycle=lifecycle(FOUND.subject), lifecycle_source="assess_lifecycle",
            ))
            path = Path(folder, "parts", "CC2400-RTB1.json.gz")
            saved = read_json(path)
            searches = [call for call in saved["calls"]["digikey"] if call["call"] == "keyword_search"]
            self.assertEqual(len(searches), 1, "recorded by the oracle pass: no model, no search")
            saved["calls"]["digikey"].remove(searches[0])
            write_json(path, saved)

            live = digikey()
            added = recording.add_oracle_calls(FOUND, digikey=live)

            self.assertEqual(added, 1)
            self.assertEqual([call[0] for call in live.calls], ["keyword_search"])
            results = run_benchmark(recording, [FOUND], now=lambda: GENERATED_AT)
            self.assertEqual({row["gap"] for row in results["rows"]}, {None})


if __name__ == "__main__":
    unittest.main()
