"""invoke_alternative_finder, both passes, and the smoke command.

Offline. Sources and the model are doubles, so no test reaches the network or
the GPU.
"""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bom_scaffold.alternatives import smoke
from bom_scaffold.alternatives.finder import (
    Sources,
    invoke_alternative_finder,
    near_miss_pass,
    rank_near_misses,
)
from bom_scaffold.contracts import AlternativeSearchResult, Evidence, ReplacementCandidate
from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.discovery import candidate_id
from bom_scaffold.alternatives.model import W4ModelError
from tests.support import FakeDigiKey, FakeModel, FakeNexar


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORIGINAL = {"kind": "mpn", "value": "CC2400-RTB1", "namespace": "Texas Instruments"}


def fixture(*parts: str) -> dict:
    return json.loads(FIXTURES.joinpath(*parts).read_text(encoding="utf-8"))


def substitutes(*items: tuple[str, str]) -> dict:
    return {
        "ProductSubstitutesCount": len(items),
        "ProductSubstitutes": [
            {
                "SubstituteType": substitute_type,
                "ManufacturerProductNumber": mpn,
                "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
                "DigiKeyProductNumber": f"296-{mpn}-ND",
                "QuantityAvailable": 100,
                "ProductUrl": f"https://www.digikey.com/en/products/detail/{mpn}",
                "Description": "IC RF TXRX",
            }
            for mpn, substitute_type in items
        ],
    }


def request_for(**extra) -> dict:
    base = {
        "original": dict(ORIGINAL),
        "lifecycle": {"status": "complete", "value": None, "issues": [], "evidence": []},
        "context": {
            "scope": "smoke",
            "requirements": ["2.4 GHz"],
            "source_notes": "",
        },
        "known_specifications": [],
        "questions": [],
    }
    base.update(extra)
    return base


def candidate_record(candidate_id: str, mpn: str, evidence_ids=()) -> ReplacementCandidate:
    return {
        "candidate_id": candidate_id,
        "original": dict(ORIGINAL),
        "proposed": {"kind": "mpn", "value": mpn, "namespace": "Texas Instruments"},
        "reason": "template reason",
        "specifications": [],
        "evidence_ids": list(evidence_ids),
    }


def assessment(failed=(), passed=(), unknown=()) -> dict:
    return {
        "status": "complete",
        "value": {
            "checks_failed": list(failed),
            "checks_passed": list(passed),
            "checks_unknown": list(unknown),
        },
        "issues": [],
        "evidence": [],
    }


class PipelineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)

    def sources(self, **kwargs) -> Sources:
        return Sources(cache=self.cache, **kwargs)


class FirstPassTests(PipelineTestCase):
    def digikey(self) -> FakeDigiKey:
        return FakeDigiKey(
            substitutions=substitutes(("CC2500-RTB1", "Direct")),
            product_details=fixture("digikey", "product_details.json"),
            filter_options=fixture("digikey", "category_filter_options.json"),
            keyword_search=fixture("digikey", "keyword_search_parametric.json"),
        )

    def test_the_model_text_replaces_the_template_in_both_places(self) -> None:
        # The id is deterministic, so the answer can be written in advance.
        expected_id = candidate_id(ORIGINAL, "CC2500-RTB1", "Texas Instruments")
        written = 'The sources publish Package / Case for this part.'
        model = FakeModel(
            {"successors": [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}]},
            {"filters": {}},
            {
                "candidates": {expected_id: {"reason": written, "missing_information": []}},
                "unresolved_questions": ["Does the footprint match?"],
            },
        )
        request = request_for()
        request["lifecycle"]["evidence"] = [{
            "evidence_id": "ev_pcn1",
            "subject": dict(ORIGINAL),
            "claim": "No replacement part is named in this notice.",
            "source_locator": "https://www.digikey.com/pcn/1",
            "publisher": "DigiKey",
            "retrieved_at": "2026-09-18T12:00:00+00:00",
            "published_on": None,
            "effective_on": None,
            "limitations": [],
        }]

        outcome = invoke_alternative_finder(
            request,
            sources=self.sources(
                digikey=self.digikey(),
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=model,
            cache=self.cache,
        )

        self.assertEqual(
            [request["schema_name"] for request in model.requests],
            ["w4_successors", "w4_filters", "w4_explanations"],
        )
        candidate = outcome["value"]["candidates"][0]
        self.assertEqual(candidate["candidate_id"], expected_id)
        self.assertEqual(candidate["reason"], written, "the template was replaced")
        self.assertEqual(outcome["value"]["explanations"][expected_id], written)
        self.assertIn("Does the footprint match?", outcome["value"]["unresolved_questions"])

    def test_a_successor_the_notice_does_not_name_is_refused(self) -> None:
        # The model proposed it; the text does not contain it; it is discarded
        # before any lookup, and the cascade carries on.
        model = FakeModel(
            {"successors": [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}]},
            {"filters": {}},
            W4ModelError("model_unavailable", "x"),
        )
        request = request_for()
        request["lifecycle"]["evidence"] = [{
            "evidence_id": "ev_pcn1",
            "subject": dict(ORIGINAL),
            "claim": "No replacement part is named in this notice.",
            "source_locator": "https://www.digikey.com/pcn/1",
            "publisher": "DigiKey",
            "retrieved_at": "2026-09-18T12:00:00+00:00",
            "published_on": None,
            "effective_on": None,
            "limitations": [],
        }]

        outcome = invoke_alternative_finder(
            request,
            sources=self.sources(
                digikey=self.digikey(),
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=model,
            cache=self.cache,
        )

        self.assertIn(
            "w4_successor_not_verbatim", [issue["code"] for issue in outcome["issues"]]
        )
        self.assertTrue(outcome["value"]["candidates"], "discovery carried on")

    def test_without_a_model_every_candidate_keeps_a_template(self) -> None:
        outcome = invoke_alternative_finder(
            request_for(),
            sources=self.sources(
                digikey=self.digikey(),
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=None,
            cache=self.cache,
        )

        self.assertEqual(outcome["status"], "partial")
        candidates = outcome["value"]["candidates"]
        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertTrue(candidate["reason"])
            self.assertIn("suitability has not been checked", candidate["reason"])
        self.assertIn(
            "w4_model_unavailable", [issue["code"] for issue in outcome["issues"]]
        )

    def test_a_model_that_is_down_never_costs_a_candidate(self) -> None:
        model = FakeModel(
            W4ModelError("model_unavailable", "endpoint down"),
            W4ModelError("model_unavailable", "endpoint down"),
            W4ModelError("model_unavailable", "endpoint down"),
        )

        outcome = invoke_alternative_finder(
            request_for(),
            sources=self.sources(
                digikey=self.digikey(),
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=model,
            cache=self.cache,
        )

        self.assertEqual(outcome["status"], "partial")
        self.assertTrue(outcome["value"]["candidates"])
        self.assertIn(
            "model_unavailable", [issue["code"] for issue in outcome["issues"]]
        )

    def test_the_parametric_stage_uses_the_leaf_category(self) -> None:
        digikey = self.digikey()
        trace: list[str] = []

        invoke_alternative_finder(
            request_for(),
            sources=self.sources(
                digikey=digikey,
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=FakeModel({"successors": []}, {"filters": {}}, W4ModelError("model_unavailable", "x")),
            cache=self.cache,
            trace=trace,
        )

        self.assertIn("parametric: leaf category 879 (RF Transceiver ICs)", trace)

    def test_an_unsupported_identity_stops_before_any_source(self) -> None:
        outcome = invoke_alternative_finder(
            request_for(original={"kind": "other", "value": "x", "namespace": None}),
            sources=self.sources(),
            model=None,
            cache=self.cache,
        )

        self.assertEqual(outcome["status"], "unsupported")
        self.assertIsNone(outcome["value"])

    def test_the_result_still_matches_the_contract(self) -> None:
        outcome = invoke_alternative_finder(
            request_for(),
            sources=self.sources(
                digikey=self.digikey(),
                nexar=FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}}),
            ),
            model=None,
            cache=self.cache,
        )

        self.assertEqual(
            sorted(outcome["value"]), sorted(AlternativeSearchResult.__annotations__)
        )
        for candidate in outcome["value"]["candidates"]:
            self.assertEqual(
                sorted(candidate), sorted(ReplacementCandidate.__annotations__)
            )
        for record in outcome["evidence"]:
            self.assertEqual(sorted(record), sorted(Evidence.__annotations__))


class NearMissTests(PipelineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.candidates = [
            candidate_record("cand_two", "PART-TWO"),
            candidate_record("cand_one", "PART-ONE"),
        ]
        self.checks = {
            "cand_two": assessment(failed=["package: 32-VFQFN", "temperature range"]),
            "cand_one": assessment(
                failed=["package: 32-VFQFN"], passed=["frequency"], unknown=["lead free"]
            ),
        }
        self.request = request_for(candidates=self.candidates, checks=self.checks)

    def test_the_near_miss_pass_is_chosen_by_the_request(self) -> None:
        trace: list[str] = []
        model = FakeModel({
            "candidates": {
                "cand_one": {"reason": "The package differs from the original.",
                             "missing_information": ["lead free"]},
                "cand_two": {"reason": "Two checks failed, including the package.",
                             "missing_information": []},
            },
            "unresolved_questions": [],
        })

        outcome = invoke_alternative_finder(
            self.request, sources=self.sources(), model=model, cache=self.cache, trace=trace
        )

        self.assertIn("entry: candidates and checks present, near-miss pass", trace)
        self.assertEqual(outcome["status"], "complete")

    def test_fewest_failed_checks_rank_first(self) -> None:
        ranked = rank_near_misses(self.candidates, self.checks)
        self.assertEqual(
            [candidate["candidate_id"] for candidate in ranked], ["cand_one", "cand_two"]
        )

    def test_an_explanation_may_not_talk_a_failed_check_into_passing(self) -> None:
        model = FakeModel({
            "candidates": {
                "cand_one": {"reason": "The package matches the original closely.",
                             "missing_information": []},
                "cand_two": {"reason": "Two checks failed.", "missing_information": []},
            },
            "unresolved_questions": [],
        })

        outcome = near_miss_pass(self.request, model=model, cache=self.cache)

        explanation = outcome["value"]["explanations"]["cand_one"]
        self.assertIn("did not pass its checks", explanation, "the template stands")
        self.assertIn(
            "w4_near_miss_rejected", [issue["code"] for issue in outcome["issues"]]
        )

    def test_a_failed_check_is_never_reversed(self) -> None:
        model = FakeModel({
            "candidates": {
                "cand_one": {"reason": "The package differs from the original.",
                             "missing_information": []},
                "cand_two": {"reason": "Two checks failed.", "missing_information": []},
            },
            "unresolved_questions": [],
        })

        outcome = near_miss_pass(self.request, model=model, cache=self.cache)

        # W5's checks are untouched by anything W4 writes.
        self.assertEqual(
            self.checks["cand_one"]["value"]["checks_failed"], ["package: 32-VFQFN"]
        )
        self.assertTrue(outcome["value"]["candidates"])

    def test_without_a_model_the_template_names_the_failures(self) -> None:
        outcome = near_miss_pass(self.request, model=None, cache=self.cache)

        explanation = outcome["value"]["explanations"]["cand_one"]
        self.assertIn("package: 32-VFQFN", explanation)
        self.assertIn("human decision", explanation)
        self.assertEqual(outcome["status"], "partial")

    def test_unknown_checks_become_missing_information(self) -> None:
        outcome = near_miss_pass(self.request, model=None, cache=self.cache)

        self.assertEqual(
            outcome["value"]["missing_information"]["cand_one"], ["lead free"]
        )

    def test_every_candidate_keeps_an_explanation(self) -> None:
        model = FakeModel(W4ModelError("model_unavailable", "down"))

        outcome = near_miss_pass(self.request, model=model, cache=self.cache)

        for candidate in self.candidates:
            self.assertTrue(
                outcome["value"]["explanations"][candidate["candidate_id"]]
            )


class SmokeCommandTests(unittest.TestCase):
    def test_it_runs_offline_and_reports_what_it_did(self) -> None:
        buffer = io.StringIO()
        with mock.patch.dict(
            "os.environ", {"W4_CACHE_PATH": ":memory:"}, clear=False
        ), redirect_stdout(buffer):
            code = smoke.main([
                "--mpn", "CC2400-RTB1",
                "--manufacturer", "Texas Instruments",
                "--no-model",
                "--cache", ":memory:",
            ])

        output = buffer.getvalue()
        self.assertEqual(code, 1, "no source could run, so the search failed")
        self.assertIn("model:    disabled by --no-model", output)
        self.assertIn("entry: CC2400-RTB1 (Texas Instruments)", output)
        self.assertIn("w4_live_calls_disabled", output)

    def test_the_request_it_builds_matches_the_contract(self) -> None:
        request = smoke.build_request(
            "CC2400-RTB1", "Texas Instruments", ["2.4 GHz"], ["footprint?"]
        )

        self.assertEqual(request["original"], ORIGINAL)
        self.assertEqual(request["context"]["requirements"], ["2.4 GHz"])
        self.assertEqual(request["questions"], ["footprint?"])
        self.assertNotIn("candidates", request, "the first pass carries no candidates")


if __name__ == "__main__":
    unittest.main()
