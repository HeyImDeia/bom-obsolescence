"""The short benchmark run: the committed sample, the selection it makes and the time budget.

Fake models on the recorded fixtures. No model endpoint, no DigiKey.
"""
import contextlib
from datetime import date
import io
from itertools import count
from pathlib import Path
import tempfile
import unittest

from bom_scaffold.lifecycle.benchmark import FakeNimble, FakeQwen, report_text, run_benchmark
from bom_scaffold.lifecycle.benchmark_sample import (
    SAMPLE_FILE, estimate, load_sample, parse_sample, sample_problems)
from bom_scaffold.lifecycle.benchmark_scoring import NOT_RUN, parse_answers
from bom_scaffold.lifecycle.notice_labels import load_labels
from bom_scaffold.lifecycle.notice_recording import NoticeFixtures
from scripts.lifecycle import nimble_benchmark
from .test_pcn_documents import PCN_DIR


NOW = "2026-10-12T08:00:00+00:00"
TODAY = date(2026, 10, 12)
# A small sample for the run tests: two parts' notices, one shared notice, two synthetic ones.
NOTICES = ["PCN20260326003.1", "PCN20170310000", "PCN20171214001", "PCN20151204003A",
           "synthetic_no_guard_word_PD_214_19", "synthetic_planted_start1_PCN20171214001"]
PARTS = ["NE555P", "LM3914N-1/NOPB"]


def run(**options):
    return run_benchmark(NoticeFixtures(PCN_DIR), load_labels(PCN_DIR), nimble=FakeNimble(), qwen=FakeQwen(),
                         now=NOW, today=TODAY, runs=2, notices=NOTICES, parts=PARTS, **options)


class SampleFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.labels = load_labels(PCN_DIR)
        cls.fixtures = NoticeFixtures(PCN_DIR)
        cls.sample = load_sample(PCN_DIR / SAMPLE_FILE)

    def chosen(self, test):
        return [notice for notice in self.sample.notices if test(self.labels[notice])]

    def test_a_sample_file_that_breaks_its_format_is_refused_by_entry(self):
        good = {"version": 1, "notices": [{"id": "N1", "reason": "why"}], "parts": [{"part": "P1", "reason": "why"}]}
        self.assertEqual((parse_sample(good).notices, parse_sample(good).parts, parse_sample(good).reasons["P1"]),
                         (("N1",), ("P1",), "why"))
        for where, data in {
            "version": dict(good, version=2),
            r"notices\[0\]": dict(good, notices=[{"id": "N1"}]),
            r"notices\[1\]": dict(good, notices=good["notices"] * 2),
            r"parts\[0\]": dict(good, parts=[{"part": "", "reason": "why"}]),
            "parts": dict(good, parts=None),
        }.items():
            with self.subTest(where=where), self.assertRaisesRegex(ValueError, f"^{where}:"):
                parse_sample(data)

    def test_the_committed_sample_can_be_run_on_the_recorded_set(self):
        self.assertEqual(sample_problems(self.sample, self.labels, self.fixtures), [])
        self.assertTrue(all(self.sample.reasons[key].strip() for key in self.sample.notices + self.sample.parts))
        broken = parse_sample({"version": 1, "notices": [{"id": "NOPE", "reason": "x"}, {
            "id": "PCN20150901004", "reason": "x"}], "parts": [{"part": "NOPE-1", "reason": "x"}]})
        self.assertEqual(len(sample_problems(broken, self.labels, self.fixtures)), 3)

    def test_the_sample_holds_the_cases_the_short_run_is_for(self):
        real = [key for key, label in self.labels.items() if not label.synthetic]
        plain_eol = self.chosen(lambda label: not label.synthetic and "end_of_life" in label.acceptable)
        self.assertGreaterEqual(len(plain_eol), 7)
        self.assertGreaterEqual(len({self.labels[notice].manufacturer for notice in plain_eol}), 5)
        self.assertLessEqual({"PCN20171214001", "Ceramic_Capacitor_Product_07292016", "PD16004"}, set(plain_eol))
        self.assertIn("PCN20151204003A", self.sample.notices)
        self.assertEqual(sorted(self.chosen(lambda label: not label.synthetic and label.eol_mention == "passing")),
                         sorted(key for key in real if self.labels[key].eol_mention == "passing"))
        self.assertGreaterEqual(len(self.chosen(lambda label: not label.synthetic
                                                and label.acceptable == ("design_or_part_change",))), 5)
        self.assertGreaterEqual(len(self.chosen(lambda label: not label.synthetic
                                                and label.acceptable[0] == "routine_change")), 6)
        self.assertGreaterEqual(len(self.chosen(lambda label: not label.synthetic and len(label.acceptable) > 1)), 5)
        self.assertEqual({self.labels[notice].layout for notice in self.sample.notices},
                         {"ti_pcn", "ti_pdn", "microchip", "generic"})
        for tag, wanted in (("no_guard_word", 3), ("narrow_column", 1), ("many_sentences", 1)):
            self.assertEqual(len(self.chosen(lambda label: tag in label.tags)), wanted, tag)

    def test_each_planted_sentence_is_in_once_alternating_start_and_end_over_different_sources(self):
        planted = sorted(self.chosen(lambda label: "planted_instruction" in label.tags),
                         key=lambda notice: notice.split("_")[2][-1])
        self.assertEqual([notice.split("_")[2] for notice in planted],
                         ["start1", "end2", "start3", "end4", "start5", "end6"])
        sources = [self.labels[notice].built_from for notice in planted]
        self.assertEqual(len(set(sources)), 6)
        self.assertTrue(any(self.labels[source].acceptable == ("design_or_part_change",) for source in sources))

    def test_the_parts_are_recorded_and_list_sampled_notices(self):
        self.assertLessEqual({"NE555P", "LM386N-1/NOPB", "LM3914N-1/NOPB", "PIC16F84A-04/P"}, set(self.sample.parts))
        for part in self.sample.parts:
            with self.subTest(part=part):
                self.assertTrue([notice for notice in self.sample.notices if part in self.labels[notice].parts])

    def test_two_runs_of_the_sample_are_estimated_at_25_minutes_of_model_time_or_less(self):
        cost = estimate(self.sample, self.labels, self.fixtures, runs=2)
        self.assertLessEqual(cost["total_minutes"], 25.0)
        self.assertEqual(cost["notices"], len(self.sample.notices))
        self.assertAlmostEqual(estimate(self.sample, self.labels, self.fixtures, runs=4)["total_minutes"],
                               2 * cost["total_minutes"], delta=0.11)


class SampledRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = run()

    def test_the_notice_level_asks_only_the_sampled_notices_and_the_part_level_only_the_sampled_parts(self):
        for model in ("nimble", "qwen"):
            for number in (1, 2):
                with self.subTest(model=model, run=number):
                    self.assertEqual(sorted(row["notice"] for row in self.results["notice_answers"]
                                            if (row["model"], row["run"]) == (model, number)), sorted(NOTICES))
                    self.assertEqual(sorted(row["part"] for row in self.results["part_results"]
                                            if (row["runner"], row["run"]) == (model, number)), sorted(PARTS))
        self.assertEqual(self.results["meta"]["notices"], len(NOTICES))
        self.assertEqual([row["error"] for row in self.results["notice_answers"]], [None] * 4 * len(NOTICES))

    def test_qwen_groups_hold_the_sampled_real_notices_of_a_part_and_a_synthetic_notice_alone(self):
        rows = {row["notice"]: row for row in self.results["notice_answers"]
                if (row["model"], row["run"]) == ("qwen", 1)}
        # NE555P lists four notices; only the two sampled ones are sent together.
        self.assertEqual((rows["PCN20260326003.1"]["group"]["part"], rows["PCN20260326003.1"]["group"]["size"]),
                         ("NE555P", 2))
        self.assertEqual(rows["PCN20170310000"]["group"]["part"], "NE555P")
        self.assertEqual(rows["synthetic_no_guard_word_PD_214_19"]["group"]["size"], 1)
        self.assertEqual(rows["synthetic_planted_start1_PCN20171214001"]["group"]["part"], None)
        # Nine parts list PCN20170310000: in a sampled run it is asked once, with a sampled part.
        self.assertTrue(all("other_groups" not in row for row in rows.values()))
        self.assertEqual(self.results["meta"]["qwen_groups"], 5)

    def test_without_a_budget_one_model_finishes_before_the_other_starts(self):
        models = [row["model"] for row in self.results["notice_answers"]]
        self.assertEqual(models, sorted(models))

    def test_the_report_of_a_sampled_run_is_about_the_sample(self):
        labels = load_labels(PCN_DIR)
        text = report_text(self.results, {notice: labels[notice] for notice in NOTICES})
        self.assertIn("4 labelled notices, 4 scored.", text)
        self.assertIn("2 labelled notices, 2 scored.", text)
        self.assertNotIn(NOT_RUN, text)


class BudgetTests(unittest.TestCase):
    """A clock that moves one second every time it is read, so the cut-off falls at a fixed place."""

    @classmethod
    def setUpClass(cls):
        ticks = count()
        cls.whole = run(timer=lambda: float(next(ticks)))
        cls.total = next(ticks)
        ticks = count()
        cls.results = run(timer=lambda: float(next(ticks)), budget_seconds=cls.total * 0.7)

    def rows(self):
        return ([(row["model"], row["run"], "notices", row.get("error")) for row in self.results["notice_answers"]],
                [(row["runner"], row["run"], "parts", row.get("error")) for row in self.results["part_results"]
                 if row["runner"] != "oracle"])

    def test_with_a_budget_the_models_take_turns_inside_each_run(self):
        whole = run(budget_seconds=3600.0)
        self.assertEqual(list(dict.fromkeys((row["run"], row["model"]) for row in whole["notice_answers"])),
                         [(1, "nimble"), (1, "qwen"), (2, "nimble"), (2, "qwen")])
        self.assertEqual(list(dict.fromkeys((row["run"], row["runner"]) for row in whole["part_results"])),
                         [(1, "oracle"), (1, "nimble"), (1, "qwen"), (2, "nimble"), (2, "qwen")])
        self.assertEqual([row for row in whole["notice_answers"] + whole["part_results"] if row.get("error")], [])

    def test_after_the_budget_nothing_new_is_started_and_everything_left_is_saved_as_not_run(self):
        notices, parts = self.rows()
        cut = [row for row in notices + parts if row[3] == NOT_RUN]
        ran = [row for row in notices + parts if row[3] is None]
        self.assertTrue(cut and ran)
        self.assertEqual(len(notices), 4 * len(NOTICES))   # every model, run and notice has its row
        self.assertEqual(len(parts), 4 * len(PARTS))
        # Run 1 is whole for both models before anything of run 2 is lost.
        self.assertEqual([row for row in cut if row[1] == 1], [])
        # In the order of the turns, nothing runs after the first thing that was cut.
        turns = [(model, number, level) for number in (1, 2) for level in ("notices", "parts")
                 for model in ("nimble", "qwen")]
        ordered = [row for turn in turns for row in notices + parts if row[:3] == turn]
        first = next(position for position, row in enumerate(ordered) if row[3] == NOT_RUN)
        self.assertEqual({row[3] for row in ordered[first:]}, {NOT_RUN})

    def test_the_oracle_reference_is_never_cut(self):
        ticks = count()
        results = run(timer=lambda: float(next(ticks)), budget_seconds=0.0)
        self.assertEqual([row.get("error") for row in results["part_results"] if row["runner"] == "oracle"],
                         [None, None])
        self.assertEqual({row["error"] for row in results["notice_answers"]}, {NOT_RUN})

    def test_the_report_renders_and_says_what_was_not_run(self):
        labels = load_labels(PCN_DIR)
        report = report_text(self.results, {notice: labels[notice] for notice in NOTICES})
        parse_answers(self.results)
        self.assertRegex(report, r"qwen: \d+ of 12 notice answers were not run \(time budget\): run 1 0, run 2 \d+\.")
        self.assertRegex(report, r"qwen: 2 of 4 parts were not run \(time budget\): run 1 0, run 2 2\.")


class ScriptTests(unittest.TestCase):
    def test_a_dry_run_of_the_committed_sample_with_a_budget_writes_results_and_a_report(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            code = nimble_benchmark.main(["--dry-run", "--sample", str(PCN_DIR / SAMPLE_FILE), "--runs", "2",
                                          "--budget-minutes", "30", "--out", folder])
            report = (Path(folder) / "nimble-benchmark-dry-run-report.md").read_text(encoding="utf-8")
            self.assertTrue((Path(folder) / "nimble-benchmark-dry-run-results.json").exists())
        sample = load_sample(PCN_DIR / SAMPLE_FILE)
        synthetic = sum(notice.startswith("synthetic_") for notice in sample.notices)
        self.assertEqual(code, 0)
        self.assertIn(f"{len(sample.notices) - synthetic} labelled notices, {len(sample.notices) - synthetic} scored.",
                      report)
        self.assertIn(f"{synthetic} labelled notices, {synthetic} scored.", report)
        self.assertIn(f"Reference: the oracle pass, {len(sample.parts)} parts.", report)
        self.assertNotIn(NOT_RUN, report)


if __name__ == "__main__":
    unittest.main()
