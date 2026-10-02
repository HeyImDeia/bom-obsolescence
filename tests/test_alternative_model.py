"""The model layer: pruning, schemas built from known values, and the gates.

Offline. The model is a double throughout; the live endpoint is used once, by
hand, in the smoke run. The pruning tests run against the full 414 KB filter
options recorded from production, because that is the payload that does not fit.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bom_scaffold.alternatives import model as alternative_model
from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.discovery import filter_options_for_model
from bom_scaffold.alternatives.model import (
    FILTER_OPTIONS_BUDGET,
    W4ModelError,
    approval_hits,
    choose_parametric_filters,
    explain_candidates,
    explanation_cache_key,
    explanation_schema,
    extract_successors,
    filter_schema,
    gap_options,
    mistyped_ids,
    prune_filter_options,
    stray_numbers,
    successor_schema,
    validate_text,
    verbatim_in,
    verdict_hits,
)
from tests.support import FakeModel


FIXTURES = Path(__file__).resolve().parent / "fixtures"


class _Clock:
    """A clock the test moves by hand, for the failure TTL."""

    def __init__(self) -> None:
        self.now = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


KNOWN = ["CC2400-RTB1", "CC2500-RTB1", "CC2640F128RGZT"]


def fixture(*parts: str) -> dict:
    return json.loads(FIXTURES.joinpath(*parts).read_text(encoding="utf-8"))


def evidence_record(evidence_id: str, claim: str, subject: str = "CC2500-RTB1") -> dict:
    return {
        "evidence_id": evidence_id,
        "subject": {"kind": "mpn", "value": subject, "namespace": "Texas Instruments"},
        "claim": claim,
        "source_locator": "https://www.digikey.com/x",
        "publisher": "DigiKey",
        "retrieved_at": "2026-09-18T12:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


def candidate_record(candidate_id: str, mpn: str, evidence_ids: list[str]) -> dict:
    return {
        "candidate_id": candidate_id,
        "original": {
            "kind": "mpn",
            "value": "CC2400-RTB1",
            "namespace": "Texas Instruments",
        },
        "proposed": {"kind": "mpn", "value": mpn, "namespace": "Texas Instruments"},
        "reason": "template reason",
        "specifications": [],
        "evidence_ids": evidence_ids,
    }


class ValidatorTests(unittest.TestCase):
    def test_approval_wording_is_caught(self) -> None:
        for text in (
            "This part is approved for the design.",
            "A guaranteed drop-in replacement.",
            "It is fully compatible with the original.",
            "A suitable replacement for the obsolete part.",
            "This is a good candidate.",
        ):
            with self.subTest(text=text):
                self.assertTrue(approval_hits(text), text)

    def test_suitable_replacement_is_banned_wording(self) -> None:
        self.assertIn(
            "suitable replacement",
            [hit.casefold() for hit in approval_hits("A suitable replacement.")],
        )

    def test_a_denial_is_not_approval(self) -> None:
        self.assertEqual(approval_hits("This is not approved for the design."), [])

    def test_plain_description_passes(self) -> None:
        text = 'DigiKey lists Package / Case = "32-VFQFN". Compatibility is unchecked.'
        self.assertEqual(approval_hits(text), [])

    def test_mistyped_identifiers_are_caught(self) -> None:
        # The eval's failure mode: a near-miss token read as a real part.
        self.assertEqual(mistyped_ids("Consider CC2500-RTB2 instead.", KNOWN), ["CC2500-RTB2"])

    def test_exact_identifiers_pass(self) -> None:
        self.assertEqual(mistyped_ids("Consider CC2500-RTB1 instead.", KNOWN), [])

    def test_unrelated_tokens_are_not_flagged(self) -> None:
        self.assertEqual(mistyped_ids("The 8-SOIC package is smaller.", KNOWN), [])

    def test_numbers_outside_the_evidence_are_caught(self) -> None:
        evidence = ['DigiKey lists Frequency = "2.4GHz"']
        self.assertEqual(stray_numbers("It runs at 5.8GHz.", evidence), [5.8])

    def test_numbers_present_in_the_evidence_pass(self) -> None:
        evidence = ['DigiKey lists Frequency = "2.4GHz"']
        self.assertEqual(stray_numbers("It runs at 2.4GHz.", evidence), [])

    def test_small_counting_numbers_are_allowed(self) -> None:
        self.assertEqual(stray_numbers("Two of the 3 sources listed it.", []), [])

    def test_digits_inside_a_part_number_are_not_invented_values(self) -> None:
        # The live smoke run rejected three good explanations over this: real
        # MPNs often carry no hyphen, so the eval's pattern left their digits
        # exposed and 2540, 256 and 2640 read as invented numbers.
        known = ["CC2540F256RHAR", "CC2640F128RGZT"]
        text = "CC2540F256RHAR and CC2640F128RGZT are listed as similar parts."

        self.assertEqual(stray_numbers(text, [], known), [])

    def test_an_invented_value_is_still_caught_next_to_a_part_number(self) -> None:
        known = ["CC2540F256RHAR"]
        text = 'CC2540F256RHAR runs at 5.8GHz.'

        self.assertEqual(stray_numbers(text, ['Frequency = "2.4GHz"'], known), [5.8])

    def test_an_invented_package_size_is_caught(self) -> None:
        # The eval scrubbed every hyphenated token, taking its digits with it,
        # so an invented pin count passed clean. Package size and pin count are
        # exactly the values W5 checks.
        self.assertEqual(
            validate_text(
                "Supplied in a 48-VFQFN package.",
                known_ids=["CC2400-RTB1"],
                allowed_values=["Package / Case 32-VFQFN Exposed Pad"],
            ),
            ["numbers not in the evidence: 48"],
        )

    def test_the_published_package_size_still_passes(self) -> None:
        self.assertEqual(
            validate_text(
                "Supplied in a 32-VFQFN Exposed Pad package.",
                known_ids=["CC2400-RTB1"],
                allowed_values=["Package / Case 32-VFQFN Exposed Pad"],
            ),
            [],
        )

    def test_a_part_number_in_the_evidence_is_still_scrubbed(self) -> None:
        # A hyphenated identifier the evidence does carry must not have its
        # digits counted as a claim about a value.
        self.assertEqual(
            stray_numbers(
                "CC2400-RTB1 is the original.",
                ["The original is CC2400-RTB1"],
                [],
            ),
            [],
        )

    def test_a_typo_in_an_unhyphenated_part_number_is_caught(self) -> None:
        # Not reachable with the eval's hyphen-only token pattern.
        self.assertEqual(
            mistyped_ids("Consider CC2640F128RGZU.", ["CC2640F128RGZT"]),
            ["CC2640F128RGZU"],
        )

    def test_a_correct_unhyphenated_part_number_passes(self) -> None:
        self.assertEqual(mistyped_ids("Consider CC2640F128RGZT.", ["CC2640F128RGZT"]), [])

    def test_package_codes_are_not_read_as_part_numbers(self) -> None:
        self.assertEqual(mistyped_ids("It ships in a 32-VFQFN package.", KNOWN), [])

    def test_verbatim_check_is_case_insensitive_but_exact(self) -> None:
        self.assertTrue(verbatim_in("CC2500-RTB1", "Replaced by cc2500-rtb1 going forward."))
        self.assertFalse(verbatim_in("CC2500-RTB1", "Replaced by CC2500 going forward."))

    def test_a_requirement_verdict_is_caught(self) -> None:
        # W5 owns every pass and fail, and the near-miss pass forbids text that
        # contradicts a failed check, so the explanation must not rule at all.
        for text in (
            "CC2500-RTB1 meets the requirement for 2.4 GHz operation.",
            "It satisfies the specifications.",
            "The part is compatible with the original.",
            "It will work as a replacement.",
        ):
            with self.subTest(text=text):
                self.assertTrue(verdict_hits(text), text)

    def test_describing_the_evidence_is_not_a_verdict(self) -> None:
        text = 'DigiKey lists Package / Case = "VQFN" and Frequency = "2.4GHz".'
        self.assertEqual(verdict_hits(text), [])
        self.assertEqual(approval_hits(text), [])

    def test_validate_text_reports_each_failure(self) -> None:
        problems = validate_text(
            "CC2500-RTB2 is an approved part running at 5.8GHz.",
            known_ids=KNOWN,
            allowed_values=['Frequency = "2.4GHz"'],
        )
        self.assertEqual(len(problems), 3)


class PruningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.options = filter_options_for_model(
            fixture("digikey", "category_filter_options.json")
        )

    def test_the_recorded_category_really_is_too_large(self) -> None:
        self.assertGreater(len(json.dumps(self.options)), 250_000)
        self.assertEqual(len(self.options), 21)

    def test_pruning_fits_the_budget(self) -> None:
        pruned = prune_filter_options(
            self.options,
            requirements=["2.4 GHz", "QFN package"],
            specifications=[("Frequency", "2.4GHz"), ("Package / Case", "32-VFQFN")],
        )

        self.assertLessEqual(len(json.dumps(pruned)), FILTER_OPTIONS_BUDGET)
        self.assertLessEqual(len(pruned), 6)
        self.assertTrue(all(len(option["values"]) <= 12 for option in pruned))

    def test_requirement_words_pull_the_right_filters_forward(self) -> None:
        pruned = prune_filter_options(
            self.options,
            requirements=["2.4 GHz operation"],
            specifications=[("Frequency", "2.4GHz"), ("Package / Case", "32-VFQFN")],
        )

        names = [option["parameter_name"] for option in pruned]
        self.assertIn("Frequency", names)
        self.assertIn("Package / Case", names)

    def test_matching_values_are_offered_first(self) -> None:
        pruned = prune_filter_options(
            self.options,
            requirements=["2.4 GHz"],
            specifications=[("Frequency", "2.4GHz")],
        )

        frequency = next(o for o in pruned if o["parameter_name"] == "Frequency")
        self.assertIn(
            "2.4GHz", [value["value_name"] for value in frequency["values"][:3]]
        )

    def test_no_identifier_is_invented_by_pruning(self) -> None:
        offered = {
            (str(option["parameter_id"]), str(value["value_id"]))
            for option in self.options
            for value in option["values"]
        }

        pruned = prune_filter_options(self.options, requirements=["2.4 GHz"])

        for option in pruned:
            for value in option["values"]:
                self.assertIn(
                    (str(option["parameter_id"]), str(value["value_id"])), offered
                )

    def test_the_budget_wins_over_generous_limits(self) -> None:
        pruned = prune_filter_options(
            self.options, requirements=["2.4 GHz"], max_filters=21, max_values=250
        )

        self.assertLessEqual(len(json.dumps(pruned)), FILTER_OPTIONS_BUDGET)

    def test_placeholder_values_are_never_offered(self) -> None:
        # DigiKey lists a dash where a part has no published value. Offering it
        # let the live run select "DigiKey Programmable = -", which matched
        # none of the category's 5181 parts.
        self.assertTrue(
            any(
                (value["value_name"] or "").strip() == "-"
                for option in self.options
                for value in option["values"]
            ),
            "the recording really does contain placeholders",
        )

        pruned = prune_filter_options(self.options, requirements=["2.4 GHz"])

        for option in pruned:
            for value in option["values"]:
                self.assertNotIn(
                    (value["value_name"] or "").strip(), {"-", "", "N/A"}
                )

    def test_a_filter_of_only_placeholders_is_dropped(self) -> None:
        options = [
            {
                "parameter_id": 1,
                "parameter_name": "Empty Parameter",
                "values": [{"value_id": "1", "value_name": "-", "product_count": 5}],
            }
        ]
        self.assertEqual(prune_filter_options(options, requirements=["anything"]), [])

    def test_an_empty_category_prunes_to_nothing(self) -> None:
        self.assertEqual(prune_filter_options([], requirements=["anything"]), [])


class ExtractSuccessorTests(unittest.TestCase):
    def notices(self) -> list[dict]:
        return [
            evidence_record("ev_pcn1", "TI recommends CC2500-RTB1 as the replacement."),
            evidence_record("ev_pcn2", "This product is not recommended for new designs."),
        ]

    def test_the_schema_enumerates_the_notice_ids(self) -> None:
        schema = successor_schema(["ev_pcn1", "ev_pcn2"])
        enum = schema["properties"]["successors"]["items"]["properties"]["evidence_id"]["enum"]
        self.assertEqual(enum, ["ev_pcn1", "ev_pcn2"])

    def test_a_verbatim_successor_is_accepted(self) -> None:
        model = FakeModel({"successors": [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}]})

        result = extract_successors(model, evidence=self.notices())

        self.assertEqual(result.value, [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}])
        self.assertEqual(result.issues, [])

    def test_a_part_number_not_in_the_text_is_discarded(self) -> None:
        model = FakeModel({"successors": [{"mpn": "CC2500-RTB2", "evidence_id": "ev_pcn1"}]})

        result = extract_successors(model, evidence=self.notices())

        self.assertEqual(result.value, [])
        self.assertEqual(result.issues[0]["code"], "w4_successor_not_verbatim")
        self.assertEqual(result.issues[0]["kind"], "operational")

    def test_a_successor_attributed_to_the_wrong_notice_is_discarded(self) -> None:
        model = FakeModel({"successors": [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn2"}]})

        result = extract_successors(model, evidence=self.notices())

        self.assertEqual(result.value, [])

    def test_no_replacement_named_is_a_normal_empty_answer(self) -> None:
        model = FakeModel({"successors": []})

        result = extract_successors(model, evidence=self.notices())

        self.assertEqual(result.value, [])
        self.assertEqual(result.issues, [])

    def test_without_notices_the_model_is_not_called(self) -> None:
        model = FakeModel()

        result = extract_successors(model, evidence=[])

        self.assertEqual(result.value, [])
        self.assertEqual(model.requests, [])

    def test_an_endpoint_failure_does_not_raise(self) -> None:
        model = FakeModel(W4ModelError("model_unavailable", "endpoint down"))

        result = extract_successors(model, evidence=self.notices())

        self.assertEqual(result.value, [])
        self.assertEqual(result.issues[0]["code"], "model_unavailable")


class ChooseFiltersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.options = filter_options_for_model(
            fixture("digikey", "category_filter_options.json")
        )

    def answer_for(self, model_answer) -> tuple:
        model = FakeModel(model_answer)
        result = choose_parametric_filters(
            model,
            options=self.options,
            requirements=["2.4 GHz"],
            specifications=[("Frequency", "2.4GHz")],
        )
        return model, result

    def test_the_prompt_and_schema_are_built_from_pruned_options(self) -> None:
        model, _ = self.answer_for({"filters": {}})

        self.assertLess(len(model.prompt), 6000, "the full list never reaches the model")
        properties = model.last_schema["properties"]["filters"]["properties"]
        self.assertLessEqual(len(properties), 6)
        self.assertEqual(model.last_schema["properties"]["filters"]["additionalProperties"], False)

    def test_each_filter_enumerates_only_its_own_values(self) -> None:
        model, _ = self.answer_for({"filters": {}})

        properties = model.last_schema["properties"]["filters"]["properties"]
        offered = {
            str(option["parameter_id"]): {str(v["value_id"]) for v in option["values"]}
            for option in self.options
        }
        for parameter_id, spec in properties.items():
            self.assertTrue(set(spec["items"]["enum"]) <= offered[parameter_id])

    def offered_frequency(self) -> tuple[str, str]:
        """A parameter and value that survive pruning, as the model would see."""
        pruned = prune_filter_options(
            self.options,
            requirements=["2.4 GHz"],
            specifications=[("Frequency", "2.4GHz")],
        )
        frequency = next(o for o in pruned if o["parameter_name"] == "Frequency")
        return str(frequency["parameter_id"]), str(frequency["values"][0]["value_id"])

    def test_each_filter_array_is_bounded(self) -> None:
        # An unbounded enum array lets the grammar repeat values until
        # max_tokens runs out, which cost a live run its filter selection.
        model, _ = self.answer_for({"filters": {}})

        for spec in model.last_schema["properties"]["filters"]["properties"].values():
            self.assertLessEqual(spec["maxItems"], 4)
            self.assertGreaterEqual(spec["maxItems"], 1)

    def test_a_valid_selection_is_kept(self) -> None:
        parameter_id, value_id = self.offered_frequency()

        _, result = self.answer_for({"filters": {parameter_id: [value_id]}})

        self.assertEqual(result.value, {parameter_id: [value_id]})
        self.assertEqual(result.issues, [])

    def test_a_value_pruning_dropped_is_not_accepted_back(self) -> None:
        # Pruning defines what was offered. A value that exists in DigiKey's
        # full list but was never shown is still an unoffered value here.
        parameter_id, offered_value = self.offered_frequency()
        frequency = next(o for o in self.options if str(o["parameter_id"]) == parameter_id)
        dropped = next(
            str(value["value_id"])
            for value in frequency["values"]
            if str(value["value_id"]) != offered_value
            and str(value["value_id"]) not in self.offered_value_ids(parameter_id)
        )

        _, result = self.answer_for({"filters": {parameter_id: [dropped]}})

        self.assertEqual(result.value, {})
        self.assertEqual(result.issues[0]["code"], "w4_filter_value_not_offered")

    def offered_value_ids(self, parameter_id: str) -> set[str]:
        pruned = prune_filter_options(
            self.options,
            requirements=["2.4 GHz"],
            specifications=[("Frequency", "2.4GHz")],
        )
        option = next(o for o in pruned if str(o["parameter_id"]) == parameter_id)
        return {str(value["value_id"]) for value in option["values"]}

    def test_a_value_that_was_not_offered_is_discarded(self) -> None:
        parameter_id, _ = self.offered_frequency()

        _, result = self.answer_for({"filters": {parameter_id: ["999999999"]}})

        self.assertEqual(result.value, {})
        self.assertEqual(result.issues[0]["code"], "w4_filter_value_not_offered")

    def test_a_filter_that_was_not_offered_is_discarded(self) -> None:
        _, result = self.answer_for({"filters": {"424242": ["1"]}})

        self.assertEqual(result.value, {})
        self.assertEqual(result.issues[0]["code"], "w4_filter_not_offered")

    def test_an_endpoint_failure_skips_the_stage_without_raising(self) -> None:
        model = FakeModel(W4ModelError("model_unavailable", "endpoint down"))

        result = choose_parametric_filters(model, options=self.options)

        self.assertEqual(result.value, {})
        self.assertEqual(result.issues[0]["code"], "model_unavailable")

    def test_a_category_with_no_filters_reports_it(self) -> None:
        model = FakeModel()

        result = choose_parametric_filters(model, options=[])

        self.assertEqual(result.value, {})
        self.assertEqual(result.issues[0]["code"], "w4_no_filter_options")
        self.assertEqual(model.requests, [])


class ExplainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.evidence = [
            evidence_record("ev_1", 'DigiKey lists Frequency = "2.4GHz"'),
            evidence_record("ev_2", "DigiKey reported 1200 units available"),
        ]
        self.candidates = [candidate_record("cand_aaa", "CC2500-RTB1", ["ev_1", "ev_2"])]
        self.templates = {"cand_aaa": "Python template for CC2500-RTB1."}

    def explain(self, answer) -> tuple:
        model = FakeModel(answer)
        result = explain_candidates(
            model,
            candidates=self.candidates,
            evidence=self.evidence,
            templates=self.templates,
            requirements=["2.4 GHz"],
        )
        return model, result

    def test_the_schema_is_keyed_by_candidate_id(self) -> None:
        schema = explanation_schema(["cand_aaa", "cand_bbb"])
        candidates = schema["properties"]["candidates"]

        self.assertEqual(sorted(candidates["properties"]), ["cand_aaa", "cand_bbb"])
        self.assertEqual(sorted(candidates["required"]), ["cand_aaa", "cand_bbb"])
        self.assertFalse(candidates["additionalProperties"])

    def test_gap_options_come_from_the_evidence(self) -> None:
        options = gap_options(self.evidence)

        self.assertIn("Frequency", options)
        self.assertIn("distributor stock", options)

    def test_a_candidate_may_only_report_gaps_it_really_has(self) -> None:
        # Python trims evidence to fit the context, so a model asked what is
        # missing would otherwise report the trimmed attributes as absent.
        everything = self.evidence + [
            evidence_record("ev_3", 'DigiKey lists RAM Size = "8K"'),
        ]
        has_frequency_only = [self.evidence[0]]

        options = gap_options(everything, has_frequency_only)

        self.assertIn("RAM Size", options)
        self.assertIn("distributor stock", options)
        self.assertNotIn("Frequency", options, "it does publish this one")

    def test_a_candidate_missing_nothing_gets_the_sentinel(self) -> None:
        options = gap_options(self.evidence, self.evidence)
        self.assertNotIn("Frequency", options)

    def test_the_gap_list_is_an_enum_not_free_text(self) -> None:
        # Unconstrained, the live run answered with thirty repeated entries,
        # several naming attributes the evidence did publish.
        model = FakeModel({
            "candidates": {"cand_aaa": {"reason": "Listed by Nexar.",
                                        "missing_information": []}},
            "unresolved_questions": [],
        })
        explain_candidates(
            model,
            candidates=self.candidates,
            evidence=self.evidence,
            templates=self.templates,
        )

        entry = model.last_schema["properties"]["candidates"]["properties"]["cand_aaa"]
        self.assertIn("enum", entry["properties"]["missing_information"]["items"])

    def test_the_gap_list_is_bounded_but_never_uses_uniqueitems(self) -> None:
        # The server rejects uniqueItems with HTTP 400, "Grammar error:
        # Unimplemented keys". maxItems is what stops an enum repeating until
        # the completion budget runs out.
        schema = explanation_schema("cand_aaa cand_bbb".split(), {
            "cand_aaa": ["Frequency", "RAM Size"],
            "cand_bbb": ["Frequency"],
        })
        entry = schema["properties"]["candidates"]["properties"]["cand_aaa"]
        gaps = entry["properties"]["missing_information"]

        self.assertEqual(gaps["maxItems"], 2)
        self.assertNotIn("uniqueItems", json.dumps(schema))
        self.assertEqual(
            schema["properties"]["candidates"]["properties"]["cand_bbb"]["properties"][
                "missing_information"
            ]["items"]["enum"],
            ["Frequency"],
            "each candidate gets only its own gaps",
        )

    def test_repeated_gaps_are_collapsed(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {
                    "reason": "Listed by Nexar.",
                    "missing_information": ["Frequency", "Frequency", "lifecycle status"],
                }
            },
            "unresolved_questions": [],
        })

        self.assertEqual(
            result.value["missing_information"]["cand_aaa"],
            ["Frequency", "lifecycle status"],
        )

    def test_a_question_with_banned_wording_is_dropped(self) -> None:
        # Straight from the live run: questions reach the report too.
        _, result = self.explain({
            "candidates": {"cand_aaa": {"reason": "Listed by Nexar.",
                                        "missing_information": []}},
            "unresolved_questions": [
                "Is there a suitable replacement available in the market?",
                "Does the footprint match?",
            ],
        })

        self.assertEqual(result.value["unresolved_questions"], ["Does the footprint match?"])
        self.assertEqual(result.issues[0]["code"], "w4_question_rejected")

    def test_a_clean_explanation_is_kept(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {
                    "reason": 'DigiKey lists Frequency = "2.4GHz" for CC2500-RTB1.',
                    "missing_information": ["operating temperature"],
                }
            },
            "unresolved_questions": ["Does the footprint match?"],
        })

        self.assertIn("2.4GHz", result.value["explanations"]["cand_aaa"])
        self.assertEqual(
            result.value["missing_information"]["cand_aaa"], ["operating temperature"]
        )
        self.assertEqual(result.value["unresolved_questions"], ["Does the footprint match?"])
        self.assertEqual(result.issues, [])
        self.assertFalse(result.used_template)

    def assert_fell_back(self, result, code: str) -> None:
        self.assertEqual(
            result.value["explanations"]["cand_aaa"], self.templates["cand_aaa"]
        )
        self.assertTrue(result.used_template)
        self.assertEqual(result.issues[0]["code"], code)
        self.assertEqual(result.issues[0]["kind"], "operational")

    def test_a_mistyped_part_number_falls_back_to_the_template(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {"reason": "CC2500-RTB2 matches the original.",
                             "missing_information": []}
            },
            "unresolved_questions": [],
        })

        self.assert_fell_back(result, "w4_explanation_rejected")
        self.assertIn("mistyped", result.issues[0]["message"])

    def test_an_invented_number_falls_back_to_the_template(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {"reason": "It operates at 5.8GHz.", "missing_information": []}
            },
            "unresolved_questions": [],
        })

        self.assert_fell_back(result, "w4_explanation_rejected")
        self.assertIn("not in the evidence", result.issues[0]["message"])

    def test_a_requirement_verdict_falls_back_to_the_template(self) -> None:
        # The wording the live smoke run produced before the prompt was tightened.
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {
                    "reason": "CC2500-RTB1 meets the requirement for 2.4 GHz operation.",
                    "missing_information": [],
                }
            },
            "unresolved_questions": [],
        })

        self.assert_fell_back(result, "w4_explanation_rejected")
        self.assertIn("requirement verdict", result.issues[0]["message"])

    def test_approval_wording_falls_back_to_the_template(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {
                    "reason": "CC2500-RTB1 is a suitable replacement.",
                    "missing_information": [],
                }
            },
            "unresolved_questions": [],
        })

        self.assert_fell_back(result, "w4_explanation_rejected")
        self.assertIn("approval wording", result.issues[0]["message"])

    def test_an_empty_reason_falls_back_to_the_template(self) -> None:
        _, result = self.explain({
            "candidates": {"cand_aaa": {"reason": "   ", "missing_information": []}},
            "unresolved_questions": [],
        })

        self.assert_fell_back(result, "w4_explanation_missing")

    def test_a_rejected_explanation_never_drops_the_candidate(self) -> None:
        _, result = self.explain({
            "candidates": {
                "cand_aaa": {"reason": "An approved drop-in replacement at 5.8GHz.",
                             "missing_information": []}
            },
            "unresolved_questions": [],
        })

        self.assertIn("cand_aaa", result.value["explanations"])
        self.assertTrue(result.value["explanations"]["cand_aaa"])

    def test_an_endpoint_failure_leaves_every_candidate_explained(self) -> None:
        self.candidates.append(candidate_record("cand_bbb", "CC2640F128RGZT", ["ev_1"]))
        self.templates["cand_bbb"] = "Python template for CC2640F128RGZT."
        model = FakeModel(W4ModelError("model_unavailable", "endpoint down"))

        result = explain_candidates(
            model,
            candidates=self.candidates,
            evidence=self.evidence,
            templates=self.templates,
        )

        self.assertEqual(result.value["explanations"], self.templates)
        self.assertTrue(result.used_template)
        self.assertEqual(result.issues[0]["code"], "model_unavailable")

    def test_no_candidates_means_no_call(self) -> None:
        model = FakeModel()

        result = explain_candidates(
            model, candidates=[], evidence=self.evidence, templates={}
        )

        self.assertEqual(result.value["explanations"], {})
        self.assertEqual(model.requests, [])

    def explained(self, cache, model=None, answer=None):
        model = model or FakeModel(answer or {
            "candidates": {"cand_aaa": {"reason": "Listed by Nexar.",
                                        "missing_information": []}},
            "unresolved_questions": [],
        })
        result = explain_candidates(
            model,
            candidates=self.candidates,
            evidence=self.evidence,
            templates=self.templates,
            requirements=["2.4 GHz"],
            cache=cache,
        )
        return model, result

    def test_an_explained_part_is_not_explained_twice(self) -> None:
        # The GPU bills by the hour whether or not it is used.
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)

        first_model, first = self.explained(cache)
        second_model, second = self.explained(cache)

        self.assertEqual(len(first_model.requests), 1)
        self.assertEqual(second_model.requests, [], "the second run costs no GPU")
        self.assertEqual(second.value, first.value)

    def test_bumping_the_prompt_version_invalidates_the_answer(self) -> None:
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)
        self.explained(cache)

        with mock.patch.object(alternative_model, "PROMPT_VERSION", "2026-09-19.0"):
            model, _ = self.explained(cache)

        self.assertEqual(len(model.requests), 1, "a new prompt version re-asks")

    def test_changed_evidence_invalidates_the_answer(self) -> None:
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)
        self.explained(cache)

        # The same part, but stock moved from 1200 units to 0.
        self.evidence = [
            self.evidence[0],
            evidence_record("ev_2", "DigiKey reported 0 units available"),
        ]
        model, _ = self.explained(cache)

        self.assertEqual(len(model.requests), 1)

    def test_a_different_model_invalidates_the_answer(self) -> None:
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)
        self.explained(cache)

        model, _ = self.explained(cache, model=FakeModel({
            "candidates": {"cand_aaa": {"reason": "Listed by Nexar.",
                                        "missing_information": []}},
            "unresolved_questions": [],
        }, model="some-other-model"))

        self.assertEqual(len(model.requests), 1)

    def test_retrieval_time_alone_does_not_invalidate(self) -> None:
        # Re-fetching unchanged data must not buy a second answer.
        first = explanation_cache_key(self.candidates, self.evidence)
        for record in self.evidence:
            record["retrieved_at"] = "2026-10-01T09:00:00+00:00"

        self.assertEqual(explanation_cache_key(self.candidates, self.evidence), first)

    def test_a_templated_answer_is_not_cached_as_good(self) -> None:
        # Otherwise one bad answer freezes the template in place for the TTL.
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)
        rejected = {
            "candidates": {"cand_aaa": {"reason": "An approved drop-in replacement.",
                                        "missing_information": []}},
            "unresolved_questions": [],
        }
        self.explained(cache, answer=rejected)

        entry = cache.get(
            "model",
            "explanations",
            explanation_cache_key(
                self.candidates, self.evidence, requirements=["2.4 GHz"]
            ),
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, "failed")
        self.assertNotIn(
            "explanations", entry.payload, "a template is never stored as the answer"
        )
        # The reason, not only the code, so a cached rejection explains itself.
        self.assertIn("approval wording", " ".join(entry.payload["rejections"]))

    def test_a_cached_rejection_repeats_its_reason(self) -> None:
        cache = W4Cache(":memory:")
        self.addCleanup(cache.close)
        rejected = {
            "candidates": {"cand_aaa": {"reason": "An approved drop-in replacement.",
                                        "missing_information": []}},
            "unresolved_questions": [],
        }
        self.explained(cache, answer=rejected)

        model, result = self.explained(cache, answer=rejected)

        self.assertEqual(model.requests, [], "no second call for the same bad answer")
        self.assertTrue(result.used_template)
        self.assertIn("approval wording", result.issues[0]["message"])

    def test_the_key_follows_the_evidence_that_reaches_the_prompt(self) -> None:
        # Trimming walks evidence_ids in order, so the order decides which
        # records survive. Digesting the claims as an unordered set would hand
        # one key to two different prompts.
        many = [
            evidence_record(f"ev_{index}", f'DigiKey lists Attribute{index} = "{"v" * 80}"')
            for index in range(20)
        ]
        forward = [candidate_record("cand_aaa", "CC2500-RTB1", [r["evidence_id"] for r in many])]
        reversed_order = [
            candidate_record(
                "cand_aaa", "CC2500-RTB1", [r["evidence_id"] for r in reversed(many)]
            )
        ]

        self.assertNotEqual(
            explanation_cache_key(forward, many),
            explanation_cache_key(reversed_order, many),
        )

    def test_the_key_also_covers_evidence_the_prompt_omits(self) -> None:
        # The validators read every claim, so a change outside the packet can
        # still change whether an answer is accepted.
        many = [
            evidence_record(f"ev_{index}", f'DigiKey lists Attribute{index} = "{"v" * 80}"')
            for index in range(20)
        ]
        candidates = [
            candidate_record("cand_aaa", "CC2500-RTB1", [r["evidence_id"] for r in many])
        ]
        before = explanation_cache_key(candidates, many)

        many[-1]["claim"] = 'DigiKey lists Attribute19 = "changed"'

        self.assertNotEqual(explanation_cache_key(candidates, many), before)

    def test_the_requirements_are_part_of_the_key(self) -> None:
        # The requirements go into the prompt, so a different brief is a
        # different question and must not reuse the old answer.
        self.assertNotEqual(
            explanation_cache_key(self.candidates, self.evidence, requirements=["2.4 GHz"]),
            explanation_cache_key(self.candidates, self.evidence, requirements=["5 GHz"]),
        )

    def test_a_recent_outage_is_remembered_briefly(self) -> None:
        clock = _Clock()
        cache = W4Cache(":memory:", now=clock)
        self.addCleanup(cache.close)
        self.explained(cache, model=FakeModel(W4ModelError("model_unavailable", "down")))

        during, result = self.explained(
            cache, model=FakeModel(W4ModelError("model_unavailable", "down"))
        )
        self.assertEqual(during.requests, [], "no retry while the failure is fresh")
        self.assertTrue(result.used_template)
        self.assertEqual(result.issues[0]["code"], "model_unavailable")

        clock.advance(minutes=11)
        after, _ = self.explained(cache)
        self.assertEqual(len(after.requests), 1, "past the failure TTL it tries again")

    def test_the_prompt_stays_inside_the_context_with_a_full_candidate_set(self) -> None:
        # Eight candidates, each with the evidence a real ProductDetails yields.
        candidates = []
        evidence = []
        templates = {}
        for index in range(8):
            ids = []
            for spec in range(20):
                record = evidence_record(
                    f"ev_{index}_{spec}",
                    f'DigiKey lists Parameter {spec} = "some fairly long value {spec}"',
                )
                evidence.append(record)
                ids.append(record["evidence_id"])
            candidate_id = f"cand_{index:03d}"
            candidates.append(candidate_record(candidate_id, f"PART-{index}", ids))
            templates[candidate_id] = "template"

        model = FakeModel({
            "candidates": {
                candidate["candidate_id"]: {"reason": "Listed by DigiKey.",
                                            "missing_information": []}
                for candidate in candidates
            },
            "unresolved_questions": [],
        })
        explain_candidates(
            model, candidates=candidates, evidence=evidence, templates=templates
        )

        # Roughly four characters to a token, against an 8,192-token window
        # shared with the schema and the completion.
        self.assertLess(len(model.prompt), 9000)
        self.assertIn("further published values omitted", model.prompt)


if __name__ == "__main__":
    unittest.main()
