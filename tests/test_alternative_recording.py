"""Recording the Alternative Finder's part set, and replaying it offline.

Offline. The "live" side of every recording here is the usual source and model
doubles, so no test reaches the network or the GPU.
"""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.finder import Sources, invoke_alternative_finder
from bom_scaffold.alternatives.model import W4ModelError
from bom_scaffold.alternatives.recording import (
    PART_SET,
    BudgetSpent,
    benchmark_parts,
    CallBudget,
    SCENARIOS,
    FinderRecording,
    NotRecorded,
    PartChoice,
    finder_request,
    lifecycle_for,
    load_part_set,
    read_json,
    record_part,
    saved_lifecycles,
    write_json,
)
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from tests.support import FakeDigiKey, FakeModel, FakeNexar
from tests.test_alternative_pipeline import ORIGINAL, fixture, substitutes


RECORDED_AT = "2026-10-16T09:00:00+00:00"
NEXAR_EMPTY = {"data": {"supMultiMatch": [{"parts": []}]}}


def lifecycle_outcome(*, light: bool = False) -> dict:
    issues = [{
        "kind": "operational",
        "code": "digikey_pcn_skipped",
        "message": "light check",
        "scope": "lookup_lifecycle:CC2400-RTB1",
    }] if light else []
    return {
        "status": "complete",
        "value": {"subject": dict(ORIGINAL), "risk_level": "High"},
        "issues": issues,
        "evidence": [{
            "evidence_id": "ev_pcn1",
            "subject": dict(ORIGINAL),
            "claim": "CC2400-RTB1 is discontinued. No replacement is named.",
            "source_locator": "https://www.digikey.com/pcn/1",
            "publisher": "DigiKey",
            "retrieved_at": "2026-09-18T12:00:00+00:00",
            "published_on": None,
            "effective_on": None,
            "limitations": [],
        }],
    }


CHOICE = PartChoice(
    subject=dict(ORIGINAL),
    category="rf",
    role="at_risk",
    expect="Obsolete",
    why="RF transceiver with a leaf category that offers parametric filters.",
)


def live_digikey(**overrides) -> FakeDigiKey:
    answers = {
        "substitutions": substitutes(("CC2500-RTB1", "Direct")),
        "product_details": fixture("digikey", "product_details.json"),
        "filter_options": fixture("digikey", "category_filter_options.json"),
        "keyword_search": fixture("digikey", "keyword_search_parametric.json"),
    }
    answers.update(overrides)
    return FakeDigiKey(**answers)


def live_model() -> FakeModel:
    # One scenario's worth of answers, twice: successors, filters, explanations.
    one = [
        {"successors": []},
        {"filters": {"1881": ["31"]}},
        W4ModelError("model_unavailable", "endpoint down"),
    ]
    return FakeModel(*one, *one)


def run_finder(request, *, digikey, nexar, model):
    cache = W4Cache(":memory:")
    try:
        stages: list = []
        outcome = invoke_alternative_finder(
            request,
            sources=Sources(cache=cache, digikey=digikey, nexar=nexar),
            model=model,
            cache=cache,
            stages=stages,
        )
    finally:
        cache.close()
    return outcome, stages


class RecordingTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.recording = FinderRecording(self.folder)

    def record(self, **overrides) -> dict:
        arguments = {
            "digikey": live_digikey(),
            "nexar": FakeNexar(similar_parts=NEXAR_EMPTY),
            "model": live_model(),
            "lifecycle": lifecycle_outcome(),
            "lifecycle_source": "assess_lifecycle",
            "now": lambda: RECORDED_AT,
        }
        arguments.update(overrides)
        part = record_part(CHOICE, **arguments)
        self.recording.save_part(part)
        return part


class RoundTripTests(RecordingTestCase):
    def test_replaying_a_recording_gives_the_live_result_in_both_scenarios(self) -> None:
        self.record()

        for scenario, requirements in SCENARIOS.items():
            request = finder_request(CHOICE.subject, lifecycle_outcome(), requirements)
            live, live_stages = run_finder(
                request,
                digikey=live_digikey(),
                nexar=FakeNexar(similar_parts=NEXAR_EMPTY),
                model=live_model(),
            )
            replayed, replayed_stages = run_finder(
                request,
                digikey=self.recording.replay_digikey(CHOICE.subject),
                nexar=self.recording.replay_nexar(CHOICE.subject),
                model=self.recording.replay_model(CHOICE.subject),
            )

            self.assertEqual(replayed_stages, live_stages, scenario)
            self.assertEqual(
                [c["proposed"]["value"] for c in replayed["value"]["candidates"]],
                [c["proposed"]["value"] for c in live["value"]["candidates"]],
                scenario,
            )
            self.assertEqual(
                Counter(i["code"] for i in replayed["issues"]),
                Counter(i["code"] for i in live["issues"]),
                scenario,
            )

    def test_the_lifecycle_input_is_part_of_the_recording(self) -> None:
        self.record()

        source, outcome = self.recording.lifecycle(CHOICE.subject)

        self.assertEqual(source, "assess_lifecycle")
        self.assertEqual(outcome, lifecycle_outcome())

    def test_a_source_error_is_replayed_as_the_same_error(self) -> None:
        self.record(digikey=live_digikey(
            substitutions=DigiKeyNoRecord("digikey_no_record", "no substitutes")
        ))

        with self.assertRaises(DigiKeyNoRecord) as raised:
            self.recording.replay_digikey(CHOICE.subject).substitutions("CC2400-RTB1")
        self.assertEqual(raised.exception.code, "digikey_no_record")

    def test_a_failed_call_is_replayed_as_a_failure_not_an_empty_answer(self) -> None:
        self.record(digikey=live_digikey(
            substitutions=DigiKeyError("digikey_timeout", "slow")
        ))

        with self.assertRaises(DigiKeyError) as raised:
            self.recording.replay_digikey(CHOICE.subject).substitutions("CC2400-RTB1")
        self.assertNotIsInstance(raised.exception, DigiKeyNoRecord)
        self.assertEqual(raised.exception.code, "digikey_timeout")

    def test_a_request_outside_the_recording_is_a_gap(self) -> None:
        self.record()

        with self.assertRaises(NotRecorded):
            self.recording.replay_digikey(CHOICE.subject).product_details("NOT-ASKED")
        with self.assertRaises(NotRecorded):
            self.recording.replay_model(CHOICE.subject).complete_json(
                [{"role": "user", "content": "never asked"}],
                schema={},
                schema_name="w4_successors",
            )
        with self.assertRaises(NotRecorded):
            self.recording.replay_digikey({"kind": "mpn", "value": "X", "namespace": "Y"})

    def test_an_unconfigured_nexar_records_no_nexar_calls(self) -> None:
        part = self.record(nexar=None)

        self.assertEqual(part["calls"]["nexar"], [])
        self.assertIsNone(self.recording.replay_nexar(CHOICE.subject))


class FormatTests(RecordingTestCase):
    def test_every_recorded_answer_is_dated(self) -> None:
        part = self.record()

        calls = part["calls"]["digikey"] + part["calls"]["nexar"] + part["model"]
        self.assertTrue(calls)
        for call in calls:
            self.assertEqual(call["retrieved_at"], RECORDED_AT, call.get("call"))

    def test_only_the_fields_the_finder_reads_are_kept(self) -> None:
        self.record()

        saved = read_json(next(self.folder.glob("parts/*.json.gz")))
        details = next(c for c in saved["calls"]["digikey"] if c["call"] == "product_details")
        product = details["answer"]["Product"]
        self.assertNotIn("UnitPrice", product)
        self.assertNotIn("PhotoUrl", product)
        self.assertEqual(product["Category"]["ChildCategories"][0]["CategoryId"], 879)
        self.assertNotIn("SeoDescription", product["Category"]["ChildCategories"][0])
        self.assertIn("ValueId", product["Parameters"][0])

    def test_a_category_filter_list_is_stored_once_and_referenced(self) -> None:
        self.record()

        saved = read_json(next(self.folder.glob("parts/*.json.gz")))
        options = next(
            c for c in saved["calls"]["digikey"] if c["call"] == "category_filter_options"
        )
        self.assertNotIn("answer", options)
        self.assertEqual(options["answer_file"], "categories/879.json.gz")
        stored = read_json(self.folder / "categories/879.json.gz")
        self.assertEqual(len(stored["FilterOptions"]["ParametricFilters"]), 21)
        self.assertNotIn("Products", stored)

    def test_model_answers_are_recorded_once_per_distinct_request(self) -> None:
        part = self.record()

        names = Counter(answer["schema_name"] for answer in part["model"])
        # The successor question is the same in both scenarios; the filters and
        # the explanations depend on the requirements.
        self.assertEqual(names["w4_successors"], 1)
        self.assertEqual(names["w4_filters"], 2)
        self.assertEqual(names["w4_explanations"], 2)
        failed = [answer for answer in part["model"] if "error" in answer]
        self.assertEqual({answer["error"]["code"] for answer in failed}, {"model_unavailable"})

    def test_parts_are_written_gzipped_and_a_plain_part_still_replays(self) -> None:
        self.record()
        packed = next(self.folder.glob("parts/*.json.gz"))
        self.assertEqual(read_json(packed)["subject"], CHOICE.subject)

        # Unpack it, as a person reading the file would: replay finds the plain file.
        plain = packed.with_name(packed.name.removesuffix(".gz"))
        write_json(plain, read_json(packed))
        packed.unlink()
        self.assertTrue(self.recording.has_part(CHOICE.subject))
        self.assertEqual(self.recording.part(CHOICE.subject)["subject"], CHOICE.subject)

        # Saving it again packs it and leaves no plain twin behind.
        self.recording.save_part(self.recording.part(CHOICE.subject))
        self.assertEqual([p.name for p in self.folder.glob("parts/*")], [packed.name])

    def test_the_same_part_written_twice_gives_the_same_bytes(self) -> None:
        self.record()
        packed = next(self.folder.glob("parts/*.json.gz"))
        before = packed.read_bytes()
        self.recording.save_part(self.recording.part(CHOICE.subject))
        self.assertEqual(packed.read_bytes(), before)

    def test_the_size_of_the_recording_is_reported(self) -> None:
        self.record()

        size = self.recording.size_bytes()
        on_disk = sum(path.stat().st_size for path in self.folder.rglob("*.json.gz"))
        self.assertEqual(size, on_disk)


class HealthTests(RecordingTestCase):
    def test_source_health_is_written_with_the_part(self) -> None:
        part = self.record(nexar=None, nexar_health="w4_nexar_disabled")

        self.assertEqual(part["health"]["nexar"], "w4_nexar_disabled")
        self.assertEqual(part["health"]["digikey"], "configured")
        self.assertTrue(part["health"]["model_reachable"])

    def test_a_model_that_never_answers_is_recorded_as_unreachable(self) -> None:
        down = W4ModelError("model_unavailable", "endpoint down")
        part = self.record(model=FakeModel(*[down] * 6))

        self.assertFalse(part["health"]["model_reachable"])

    def test_no_model_is_recorded_as_such(self) -> None:
        part = self.record(model=None, model_health="model_configuration_missing")

        self.assertEqual(part["model"], [])
        self.assertIsNone(part["health"]["model_reachable"])
        self.assertEqual(part["health"]["model"], "model_configuration_missing")


class LifecycleSourceTests(unittest.TestCase):
    def write_run(self, folder: Path, run_id: str, lifecycle: dict) -> None:
        run = folder / run_id
        run.mkdir()
        run.joinpath("run.json").write_text(json.dumps({
            "run_id": run_id,
            "parts": [{"lifecycle": lifecycle}, {"lifecycle": {
                "status": "not_attempted", "value": None, "issues": [], "evidence": [],
            }}],
        }), encoding="utf-8")

    def test_a_full_check_in_a_saved_run_is_reused(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            self.write_run(Path(name), "20260924-full", lifecycle_outcome())
            calls = []

            source, outcome = lifecycle_for(
                CHOICE.subject, saved_lifecycles(Path(name)), calls.append
            )

        self.assertEqual(source, "run:20260924-full")
        self.assertEqual(outcome, lifecycle_outcome())
        self.assertEqual(calls, [], "no live lifecycle call")

    def test_a_light_check_is_not_reused(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            self.write_run(Path(name), "20260924-light", lifecycle_outcome(light=True))

            source, outcome = lifecycle_for(
                CHOICE.subject,
                saved_lifecycles(Path(name)),
                lambda subject: {**lifecycle_outcome(), "status": "partial"},
            )

        self.assertEqual(source, "assess_lifecycle")
        self.assertEqual(outcome["status"], "partial")


class CallBudgetTests(RecordingTestCase):
    def test_every_digikey_call_is_counted(self) -> None:
        budget = CallBudget(None)
        part = self.record(digikey=budget.wrap(live_digikey()))
        self.assertEqual(budget.used, len(part["calls"]["digikey"]))
        self.assertTrue(budget.can_start(10_000), "no limit")

    def test_a_run_stops_between_parts_with_a_reserve(self) -> None:
        budget = CallBudget(10)
        budget.used = 6
        self.assertTrue(budget.can_start(4))
        self.assertFalse(budget.can_start(5))

    def test_a_part_that_runs_past_the_limit_raises_and_is_not_saved(self) -> None:
        budget = CallBudget(1)
        with self.assertRaises(BudgetSpent):
            self.record(digikey=budget.wrap(live_digikey()))
        self.assertFalse(self.recording.has_part(CHOICE.subject))
        self.assertEqual(budget.used, 1)


class BenchmarkPartsTests(RecordingTestCase):
    def test_drawn_parts_join_the_set_once_recorded(self) -> None:
        other = PartChoice(subject={"kind": "mpn", "value": "NOT-YET-1", "namespace": "TI"},
                           category="rf", role="at_risk", expect="Obsolete", why="drawn")
        drawn = [CHOICE, other]
        (self.folder / "parts.json").write_text("[]", encoding="utf-8")
        (self.folder / "parts_drawn.json").write_text(
            json.dumps([vars(choice) for choice in drawn]), encoding="utf-8")
        self.assertEqual(benchmark_parts(self.folder), [])

        self.record()
        self.assertEqual(benchmark_parts(self.folder), [CHOICE])


class PartSetTests(unittest.TestCase):
    def test_the_part_set_meets_the_size_rule(self) -> None:
        parts = load_part_set(PART_SET)

        roles = Counter(part.role for part in parts)
        self.assertGreaterEqual(roles["at_risk"], 20)
        self.assertTrue(3 <= roles["control"] <= 5)
        self.assertEqual(set(roles), {"at_risk", "control"})

    def test_the_part_set_spans_the_categories(self) -> None:
        parts = load_part_set(PART_SET)

        self.assertLessEqual(
            {"passive", "regulator", "op_amp", "logic", "mcu", "rf", "interface"},
            {part.category for part in parts if part.role == "at_risk"},
        )

    def test_every_part_says_why_it_was_chosen(self) -> None:
        parts = load_part_set(PART_SET)

        values = [part.subject["value"] for part in parts]
        self.assertEqual(len(values), len(set(values)))
        for part in parts:
            self.assertTrue(part.why.strip(), part.subject["value"])
            self.assertTrue(part.subject.get("namespace"), part.subject["value"])


if __name__ == "__main__":
    unittest.main()
