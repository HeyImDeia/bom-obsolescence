"""The benchmark's pieces with fake models, on the recorded fixtures. No model, no DigiKey."""
from dataclasses import replace
from datetime import date
from functools import cache
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from bom_scaffold.clients.model_client import ModelClientError
from bom_scaffold.lifecycle.benchmark import (
    FakeNimble, FakeQwen, OracleDecisions, nimble_notice, notice_groups, report_text, run_benchmark, with_second_run,
)
from bom_scaffold.lifecycle.benchmark_scoring import parse_answers
from bom_scaffold.lifecycle.notice_labels import load_labels, quote_matches
from bom_scaffold.lifecycle.notice_recording import NoticeFixtures
from bom_scaffold.lifecycle.pcn_classifier import classify_notices_nimble
from bom_scaffold.lifecycle.pcn_documents import parse_notice

from .test_pcn_classifier import DESIGN_QUOTE, FakeDecisionModel, ne555p_notices


PCN_DIR = Path(__file__).resolve().parents[1] / "data/lifecycle/pcn"
NOW = "2026-10-12T08:00:00+00:00"
TODAY = date(2026, 10, 12)
PARTS = ["NE555P", "LM3914N-1/NOPB"]


def fixtures():
    return NoticeFixtures(PCN_DIR)


def labels():
    return load_labels(PCN_DIR)


@cache
def oracle_for(*notice_ids):
    return OracleDecisions(labels(), PCN_DIR, only=notice_ids)


def ne555p_design_notice():
    parsed = parse_notice((PCN_DIR / "PCN20260326003.1.txt").read_text(encoding="utf-8"), "NE555P")
    return {"title": parsed.title, "text": parsed.excerpt}, parsed.sentences


class OracleTests(unittest.TestCase):
    def test_category_and_quote_come_from_the_label(self):
        oracle = oracle_for("PCN20260326003.1")
        state, sentences = ne555p_design_notice()
        [answer] = oracle(state, {"category": {"type": "choice", "criteria": {
            "end_of_life": "", "design_or_part_change": "", "routine_change": "", "unclear": ""}}}).values()
        self.assertEqual(answer["choice"], "design_or_part_change")
        self.assertEqual(answer["probabilities"]["design_or_part_change"], 1.0)
        options = {**{f"s{i}": s for i, s in enumerate(sentences)}, "none": "no sentence in the notice states this"}
        picked = oracle(state, {"quote_0": {"type": "choice", "criteria": options}})["quote_0"]["choice"]
        self.assertEqual(options[picked], DESIGN_QUOTE)

    def test_none_when_no_offered_sentence_is_acceptable_and_unknown_text_is_an_error(self):
        oracle = oracle_for("PCN20260326003.1")
        state, _ = ne555p_design_notice()
        answer = oracle(state, {"quote_0": {"type": "choice", "criteria": {"s0": "Product Folder Current",
                                                                         "none": "no sentence"}}})
        self.assertEqual(answer["quote_0"]["choice"], "none")
        with self.assertRaises(LookupError):
            oracle({"title": "x", "text": "A notice nobody labelled."}, {"category": {"criteria": {}}})

    def test_through_the_production_classifier_every_kept_quote_is_acceptable(self):
        known = labels()
        groups = notice_groups(fixtures(), known, NOW, parts=PARTS)
        oracle = OracleDecisions(known, PCN_DIR, only=[notice_id for _, group in groups for notice_id, _ in group])
        for part, group in groups:
            for notice_id, notice in group:
                [decision] = classify_notices_nimble(oracle, [notice])
                if decision.quote is not None:
                    self.assertTrue(quote_matches(decision.quote, known[notice_id]), notice_id)
                    self.assertIn(decision.model_category, known[notice_id].acceptable)


class NoticeGroupTests(unittest.TestCase):
    def test_every_labelled_text_is_in_some_part_group_newest_first(self):
        known = labels()
        groups = notice_groups(fixtures(), known, NOW)
        ids = {notice_id for _, group in groups for notice_id, _ in group}
        self.assertEqual(ids, set(known))
        ne555p = dict(groups)["NE555P"]
        self.assertEqual([notice_id for notice_id, _ in ne555p],
                         ["PCN20260326003.1", "PCN20250212004.1", "PCN20210114000.1", "PCN20170310000"])
        self.assertEqual(ne555p[0][1].pcn_type, "PCN Design/Specification")
        self.assertEqual(ne555p[0][1].title, "NE555 Timers Design Change")


class Broken:
    """A model that fails on chosen calls (numbered from 0) and otherwise answers like `inner`."""
    def __init__(self, inner, failing, error):
        self.inner, self.failing, self.error, self.count = inner, failing, error, 0

    def __call__(self, *args):
        self.count += 1
        if self.count - 1 in self.failing:
            raise self.error
        return self.inner(*args)


class BenchmarkRunTests(unittest.TestCase):
    def test_quote_probability_comes_from_the_winning_group_when_later_groups_return_none(self):
        notice = ne555p_notices()[0]
        notice.excerpt = " ".join(f"Sentence number {i} of this notice." for i in range(30))
        notice.sentences = None
        model = FakeDecisionModel(
            {"category": {"choice": "design_or_part_change"}},
            {"quote_0": {"choice": "s3", "probabilities": {"s3": 0.8, "none": 0.2}}},
            {"quote_1": {"choice": "none", "probabilities": {"none": 1.0}}},
        )
        row = nimble_notice(model, notice)
        self.assertIsNone(row["error"])
        self.assertEqual(row["quote"], "Sentence number 3 of this notice.")
        self.assertEqual(row["quote_probability"], 0.8)
        self.assertEqual(row["calls"], 3)

    def run_it(self, **changes):
        self.saved = []
        options = dict(nimble=FakeNimble(), qwen=FakeQwen(), runs=2, now=NOW, today=TODAY, parts=PARTS,
                       checkpoint=lambda results: self.saved.append(json.dumps(results)))
        options.update(changes)
        return run_benchmark(fixtures(), labels(), **options)

    def test_dry_run_scores_through_the_saved_answer_format(self):
        events = []
        results = self.run_it(warm_up=lambda: events.append("warm-up"),
                              nimble=lambda state, questions: events.append("nimble") or FakeNimble()(state, questions),
                              qwen=lambda payload: events.append("qwen") or FakeQwen()(payload))
        saved = parse_answers(json.loads(json.dumps(results)))
        # One row per model, run and notice: five notices, two models, two runs.
        self.assertEqual(sorted({(a.model, a.run) for a in saved.notice_answers}),
                         [("nimble", 1), ("nimble", 2), ("qwen", 1), ("qwen", 2)])
        self.assertEqual(len(saved.notice_answers), 20)
        self.assertEqual({a.error for a in saved.notice_answers}, {None})
        # The oracle once, each model per run, for both parts.
        self.assertEqual(sorted((p.runner, p.run, p.part) for p in saved.part_results), sorted(
            [("oracle", 1, part) for part in PARTS]
            + [(runner, run, part) for runner in ("nimble", "qwen") for run in (1, 2) for part in PARTS]))
        oracle = {p.part: (p.label, p.risk, p.calls) for p in saved.part_results if p.runner == "oracle"}
        # A perfect classifier: NE555P has design and routine changes only, which leave it Low (10 calls for 4 notices:
        # category and quote each, and the technical facts for the two routine ones);
        # LM3914N-1/NOPB has a discontinuance notice.
        self.assertEqual(oracle["NE555P"], ("ACTIVE", "Low", 10))
        self.assertEqual(oracle["LM3914N-1/NOPB"][1], "High")
        for row in saved.part_results:
            self.assertIsNone(row.error)
            self.assertIsInstance(row.issues, int)
            self.assertGreaterEqual(row.seconds, 0)
        # One model at a time, after one warm-up: every Nimble request precedes every Qwen request.
        self.assertEqual(events[0], "warm-up")
        self.assertEqual(events.count("warm-up"), 1)
        self.assertEqual(events[1:], sorted(events[1:]))
        self.assertEqual(set(events[1:]), {"nimble", "qwen"})
        report = report_text(results, labels())
        self.assertIn("nimble", report)
        self.assertIn("qwen", report)
        self.assertEqual(json.loads(self.saved[-1]), json.loads(json.dumps(results)))
        self.assertEqual(results["meta"]["runs"], 2)

    def test_raw_answers_and_probabilities_are_kept_per_notice(self):
        results = self.run_it(qwen=None, runs=1)
        rows = {row["notice"]: row for row in results["notice_answers"]}
        row = rows["PCN20260326003.1"]
        self.assertEqual((row["model"], row["parts"], row["calls"]), ("nimble", ["NE555P"], 2))
        self.assertEqual(row["model_category"], row["raw_calls"][0]["answers"]["category"]["choice"])
        self.assertEqual(row["category_probabilities"], row["raw_calls"][0]["answers"]["category"]["probabilities"])
        self.assertEqual(row["quote"], DESIGN_QUOTE)  # The fake picks the first sentence offered.
        self.assertEqual(row["quote_probability"], 0.8)
        self.assertEqual(row["final_category"], "design_or_part_change")
        part = next(p for p in results["part_results"] if p["runner"] == "nimble" and p["part"] == "NE555P")
        self.assertEqual(part["calls"], 10)
        self.assertEqual(len(part["raw_calls"]), 10)
        self.assertEqual(part["research_status"], "complete")
        self.assertNotIn("qwen", {row["model"] for row in results["notice_answers"]})

    def test_qwen_is_asked_in_part_groups_of_up_to_six_and_keeps_its_own_category(self):
        seen = []

        def transport(payload):
            if payload.get("response_format", {}).get("json_schema", {}).get("name") == "pcn_classification":
                seen.append([n["notice_id"] for n in json.loads(payload["messages"][1]["content"])["notices"]])
            return FakeQwen(quotes=False)(payload)

        # ATMEGA168-20PU lists seven notices and shares three of them with ATTINY85-20PU (five).
        results = self.run_it(nimble=None, qwen=transport, runs=1, parts=["NE555P", "ATMEGA168-20PU", "ATTINY85-20PU"])
        # Parts in recorded order; every call is followed by its one repair.
        self.assertEqual([len(ids) for ids in seen[:8]], [6, 6, 1, 1, 5, 5, 4, 4])
        # The part-level pass then sends what the adapter selects: at most six per part.
        self.assertEqual([len(ids) for ids in seen[8:]], [6, 6, 5, 5, 4, 4])
        rows = [row for row in results["notice_answers"] if row["model"] == "qwen"]
        self.assertEqual(len(rows), 4 + 7 + 2)
        # A quote Python cannot verify makes the notice unclear; the model's own category is kept.
        row = next(row for row in rows if row["notice"] == "PCN20260326003.1")
        self.assertEqual((row["final_category"], row["unclear_reason"], row["model_category"], row["calls"]),
                         ("unclear", "quote_unverified", "design_or_part_change", 2))
        self.assertEqual(row["group"]["part"], "NE555P")
        self.assertEqual(row["group"]["size"], 4)
        # A notice listed by several parts is one row; its other groups are kept beside it.
        shared = [row for row in rows if row.get("other_groups")]
        self.assertEqual(sorted(row["notice"] for row in shared),
                         ["CAAN-29FIJC052", "GBNG-15KQFZ896", "KSRA-07KYGY179"])
        self.assertEqual({other["part"] for row in shared for other in row["other_groups"]}, {"ATTINY85-20PU"})
        self.assertTrue(all("final_category" in other and "part" in other
                            for row in shared for other in row["other_groups"]))

    def test_a_failing_notice_or_part_is_recorded_with_its_reason(self):
        outage = ModelClientError("model_timeout", "safe")
        results = self.run_it(nimble=Broken(FakeNimble(), {0, 9}, outage), qwen=None, runs=1, parts=["NE555P"])
        errors = [row.get("error") for row in results["notice_answers"]]
        self.assertEqual(errors, ["evidence_researcher_timeout", None, None, None])
        [part] = [p for p in results["part_results"] if p["runner"] == "nimble"]
        self.assertEqual((part["error"], part["research_status"]), ("evidence_researcher_timeout", "failed"))
        self.assertEqual(part["label"], "ACTIVE")
        parse_answers(json.loads(json.dumps(results)))

    def test_warm_up_failure_stops_before_any_timed_request(self):
        def no_model():
            raise ModelClientError("model_unavailable", "safe")

        asked = []
        with self.assertRaises(ModelClientError):
            self.run_it(warm_up=no_model, nimble=lambda *a: asked.append(a))
        self.assertEqual(asked, [])


class ReviewFindingTests(unittest.TestCase):
    def test_qwen_requests_name_the_clients_model_when_none_is_given(self):
        class Client(FakeQwen):
            model = "Qwen/another-build"

        named = []

        class Listening(Client):
            def __call__(self, payload):
                named.append(payload["model"])
                return super().__call__(payload)

        run_benchmark(fixtures(), labels(), nimble=None, qwen=Listening(), runs=1, now=NOW, today=TODAY,
                      parts=["NE555P"])
        self.assertEqual(set(named), {"Qwen/another-build"})  # Notice level and part level.
        named.clear()
        run_benchmark(fixtures(), labels(), nimble=None, qwen=Listening(), runs=1, now=NOW, today=TODAY,
                      parts=["NE555P"], qwen_model="Qwen/named-here")
        self.assertEqual(set(named), {"Qwen/named-here"})

    def test_a_wanted_notice_that_no_model_saw_says_why(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # A folder with two texts and no recorded part: neither notice is in any group.
        shutil.copy(PCN_DIR / "PCN20260326003.1.txt", folder.name)
        (Path(folder.name) / "blank.txt").write_text("  \n", encoding="utf-8")
        design = labels()["PCN20260326003.1"]
        some = {"PCN20260326003.1": design, "blank": replace(design, notice_id="blank", file="blank.txt")}
        results = run_benchmark(NoticeFixtures(Path(folder.name)), some, nimble=FakeNimble(), qwen=None, runs=1,
                                now=NOW, today=TODAY, notices=list(some))
        self.assertEqual({row["notice"]: row["error"] for row in results["notice_answers"]},
                         {"PCN20260326003.1": "not_listed", "blank": "no_excerpt"})


class SecondRunTests(unittest.TestCase):
    def test_a_second_rerun_keeps_the_first_reruns_meta(self):
        empty = {"version": 1, "notice_answers": [], "part_results": []}
        once = with_second_run({**empty, "meta": {"runs": 2}}, {**empty, "meta": {"n": 1}}, "rerun")
        twice = with_second_run(once, {**empty, "meta": {"n": 2}}, "third")
        self.assertEqual(twice["meta"], {"runs": 2, "second_runs": {"rerun": {"n": 1}, "third": {"n": 2}}})
        self.assertEqual(once["meta"]["second_runs"], {"rerun": {"n": 1}})

    def test_a_rerun_is_scored_beside_the_run_it_repeats_and_replaces_nothing(self):
        first = {"version": 1, "meta": {"runs": 1}, "notice_answers": [
            {"model": "qwen", "run": 1, "notice": "PCN20260326003.1", "final_category": "design_or_part_change"}],
            "part_results": [{"runner": "oracle", "run": 1, "part": "NE555P", "label": "ACTIVE", "risk": "Low"},
                             {"runner": "qwen", "run": 1, "part": "NE555P",
                              "error": "evidence_researcher_transport_failed"}]}
        second = {"version": 1, "meta": {"runs": 1}, "notice_answers": [
            {"model": "qwen", "run": 1, "notice": "PCN20260326003.1", "final_category": "unclear"}],
            "part_results": [{"runner": "oracle", "run": 1, "part": "NE555P", "label": "ACTIVE", "risk": "Low"},
                             {"runner": "qwen", "run": 1, "part": "NE555P", "label": "ACTIVE", "risk": "Low"}]}
        merged = with_second_run(first, second, "rerun")
        saved = parse_answers(merged)
        self.assertEqual([(a.model, a.final_category) for a in saved.notice_answers],
                         [("qwen", "design_or_part_change"), ("qwen-rerun", "unclear")])
        self.assertEqual([(p.runner, p.error, p.label) for p in saved.part_results], [
            ("oracle", None, "ACTIVE"), ("qwen", "evidence_researcher_transport_failed", None),
            ("qwen-rerun", None, "ACTIVE")])
        self.assertEqual(merged["meta"]["second_runs"], {"rerun": {"runs": 1}})
        self.assertEqual(len(first["part_results"]), 2)  # The inputs are not changed.
        self.assertIn("qwen-rerun", report_text(merged, {"PCN20260326003.1": labels()["PCN20260326003.1"]}))


if __name__ == "__main__":
    unittest.main()
