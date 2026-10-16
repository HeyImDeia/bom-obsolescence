"""invoke_alternative_finder records each stage of the cascade as a structured entry.

Offline. Sources and the model are doubles, so no test reaches the network or
the GPU.
"""
import unittest
from unittest import mock

from bom_scaffold.alternatives import finder
from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.finder import SCOPE, Sources, invoke_alternative_finder
from bom_scaffold.alternatives.model import W4ModelError
from bom_scaffold.alternatives.stages import FIRST_PASS_STAGES, render_trace
from bom_scaffold.clients.digikey import DigiKeyError
from tests.support import FakeDigiKey, FakeModel, FakeNexar
from tests.test_alternative_pipeline import ORIGINAL, fixture, request_for, substitutes


NEXAR_EMPTY = {"data": {"supMultiMatch": [{"parts": []}]}}


def pcn_request(claim: str) -> dict:
    request = request_for()
    request["lifecycle"]["evidence"] = [{
        "evidence_id": "ev_pcn1",
        "subject": dict(ORIGINAL),
        "claim": claim,
        "source_locator": "https://www.digikey.com/pcn/1",
        "publisher": "DigiKey",
        "retrieved_at": "2026-09-18T12:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }]
    return request


class StageRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)

    def digikey(self, **overrides) -> FakeDigiKey:
        answers = {
            "substitutions": substitutes(("CC2500-RTB1", "Direct")),
            "product_details": fixture("digikey", "product_details.json"),
            "filter_options": fixture("digikey", "category_filter_options.json"),
            "keyword_search": fixture("digikey", "keyword_search_parametric.json"),
        }
        answers.update(overrides)
        return FakeDigiKey(**answers)

    def run_finder(self, request=None, *, digikey=None, nexar=None, model=None):
        stages: list = []
        trace: list[str] = []
        outcome = invoke_alternative_finder(
            request or request_for(),
            sources=Sources(cache=self.cache, digikey=digikey, nexar=nexar),
            model=model,
            cache=self.cache,
            stages=stages,
            trace=trace,
        )
        return outcome, {record.stage: record for record in stages}, stages, trace

    def test_every_first_pass_stage_is_recorded_once_in_order(self) -> None:
        _, _, stages, _ = self.run_finder(
            digikey=self.digikey(), nexar=FakeNexar(similar_parts=NEXAR_EMPTY)
        )

        names = [record.stage for record in stages]
        self.assertEqual(names[: len(FIRST_PASS_STAGES)], list(FIRST_PASS_STAGES))
        self.assertEqual(len(names), len(set(names)))

    def test_counts_follow_the_candidates_through_the_cascade(self) -> None:
        model = FakeModel(
            {"successors": []},
            {"filters": {"1881": ["31"]}},
            W4ModelError("model_unavailable", "x"),
        )
        _, by_stage, _, _ = self.run_finder(
            pcn_request("No replacement part is named in this notice."),
            digikey=self.digikey(),
            nexar=FakeNexar(similar_parts=NEXAR_EMPTY),
            model=model,
        )

        self.assertEqual(by_stage["entry"].status, "ok")
        self.assertEqual((by_stage["successors"].count_in, by_stage["successors"].count_out), (0, 0))
        self.assertEqual(by_stage["successors"].status, "empty")
        self.assertEqual(by_stage["substitutions"].status, "ok")
        self.assertEqual(by_stage["substitutions"].count_out, 1)
        self.assertEqual(by_stage["nexar"].status, "empty")
        self.assertEqual(by_stage["nexar"].count_out, 0)

        parametric = by_stage["parametric"]
        self.assertEqual(parametric.status, "ok")
        self.assertEqual(parametric.detail["category_id"], 879)
        self.assertEqual(parametric.detail["filters_offered"], 21)
        self.assertEqual(parametric.detail["filters_chosen"], 1)
        self.assertEqual(parametric.detail["products_returned"], 1)
        self.assertEqual(parametric.count_out, 1)

        merge = by_stage["merge"]
        self.assertEqual(merge.count_in, 2)
        cap = by_stage["cap"]
        self.assertEqual(cap.count_in, merge.count_out)
        self.assertEqual(cap.count_out, merge.count_out)

    def test_the_cap_reports_what_it_dropped(self) -> None:
        many = [(f"CC25{index:02d}-RTB1", "Direct") for index in range(11)]
        _, by_stage, _, _ = self.run_finder(
            digikey=self.digikey(substitutions=substitutes(*many))
        )

        self.assertEqual(by_stage["merge"].count_out, 11)
        self.assertEqual((by_stage["cap"].count_in, by_stage["cap"].count_out), (11, 8))

    def test_a_failed_source_and_an_empty_one_are_told_apart(self) -> None:
        _, failed, _, _ = self.run_finder(
            digikey=self.digikey(substitutions=DigiKeyError("digikey_timeout", "slow"))
        )
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)
        _, empty, _, _ = self.run_finder(
            digikey=self.digikey(substitutions=substitutes())
        )

        self.assertEqual(failed["substitutions"].status, "failed")
        self.assertEqual(failed["substitutions"].error_code, "digikey_timeout")
        self.assertEqual(empty["substitutions"].status, "empty")
        self.assertIsNone(empty["substitutions"].error_code)

    def test_a_source_that_is_switched_off_is_skipped_with_its_reason(self) -> None:
        _, by_stage, _, _ = self.run_finder(digikey=self.digikey(), nexar=None)

        nexar = by_stage["nexar"]
        self.assertEqual(nexar.status, "skipped")
        self.assertEqual(nexar.error_code, "w4_nexar_disabled")

    def test_a_source_that_could_not_be_built_keeps_its_configuration_code(self) -> None:
        missing = {
            "kind": "operational",
            "code": "nexar_configuration_missing",
            "message": "NEXAR_CLIENT_ID is not set.",
            "scope": f"{SCOPE}:sources:nexar",
        }
        sources = Sources(cache=self.cache, digikey=self.digikey())
        stages: list = []
        with mock.patch.object(finder, "NEXAR_ENABLED", True), mock.patch.object(
            finder, "build_sources", return_value=(sources, [missing])
        ):
            invoke_alternative_finder(
                request_for(), model=None, cache=self.cache, stages=stages
            )

        nexar = {record.stage: record for record in stages}["nexar"]
        self.assertEqual(nexar.status, "skipped")
        self.assertEqual(nexar.error_code, "nexar_configuration_missing")

    def test_live_calls_switched_off_skip_a_source_rather_than_fail_it(self) -> None:
        _, by_stage, _, _ = self.run_finder(digikey=None)

        for name in ("substitutions", "parametric"):
            self.assertEqual(by_stage[name].status, "skipped", name)
            self.assertEqual(by_stage[name].error_code, "w4_live_calls_disabled", name)

    def test_product_details_that_time_out_fail_the_parametric_stage(self) -> None:
        _, by_stage, _, _ = self.run_finder(
            digikey=self.digikey(product_details=DigiKeyError("digikey_timeout", "slow"))
        )

        self.assertEqual(by_stage["parametric"].status, "failed")
        self.assertEqual(by_stage["parametric"].error_code, "digikey_timeout")

    def test_a_stage_that_raises_is_failed_and_the_rest_not_reached(self) -> None:
        stages: list = []
        with mock.patch.object(finder, "merge_and_rank", side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                invoke_alternative_finder(
                    request_for(),
                    sources=Sources(cache=self.cache, digikey=self.digikey()),
                    model=None,
                    cache=self.cache,
                    stages=stages,
                )

        by_stage = {record.stage: record for record in stages}
        self.assertEqual(by_stage["merge"].status, "failed")
        self.assertEqual(by_stage["merge"].error_code, "w4_stage_raised")
        self.assertEqual(by_stage["cap"].status, "skipped")

    def test_parametric_without_a_model_is_skipped_and_says_so(self) -> None:
        _, by_stage, _, _ = self.run_finder(digikey=self.digikey(), model=None)

        parametric = by_stage["parametric"]
        self.assertEqual(parametric.status, "skipped")
        self.assertEqual(parametric.error_code, "w4_model_unavailable")
        self.assertEqual(parametric.detail["filters_offered"], 21)

    def test_a_verified_successor_skips_the_rest_of_the_cascade(self) -> None:
        successor = fixture("digikey", "product_details.json")
        successor["Product"]["ManufacturerProductNumber"] = "CC2500-RTB1"
        successor["Product"]["ProductStatus"] = {"Status": "Active"}
        digikey = self.digikey(product_details={
            "CC2400-RTB1": fixture("digikey", "product_details.json"),
            "CC2500-RTB1": successor,
        })
        model = FakeModel(
            {"successors": [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}]},
            {"filters": {}},
            W4ModelError("model_unavailable", "x"),
        )
        _, by_stage, _, _ = self.run_finder(
            pcn_request("CC2400-RTB1 is replaced by CC2500-RTB1."),
            digikey=digikey,
            model=model,
        )

        self.assertEqual(by_stage["successors"].status, "ok")
        self.assertEqual((by_stage["successors"].count_in, by_stage["successors"].count_out), (1, 1))
        for stage in ("substitutions", "nexar", "parametric",
                      "merge", "cap"):
            self.assertEqual(by_stage[stage].status, "skipped", stage)

    def test_an_unsupported_identity_skips_every_later_stage(self) -> None:
        _, by_stage, stages, _ = self.run_finder(
            request_for(original={"kind": "other", "value": "x", "namespace": None})
        )

        self.assertEqual(by_stage["entry"].status, "failed")
        self.assertEqual(by_stage["entry"].error_code, "w4_identity_unsupported")
        self.assertEqual(
            [record.stage for record in stages], list(FIRST_PASS_STAGES)
        )
        for record in stages[1:]:
            self.assertEqual(record.status, "skipped", record.stage)

    def test_the_text_trace_is_rendered_from_the_records(self) -> None:
        _, _, stages, trace = self.run_finder(
            digikey=self.digikey(), nexar=FakeNexar(similar_parts=NEXAR_EMPTY)
        )

        self.assertEqual(trace, render_trace(stages))
        self.assertIn("nexar: empty, 0 candidates", trace)


if __name__ == "__main__":
    unittest.main()
