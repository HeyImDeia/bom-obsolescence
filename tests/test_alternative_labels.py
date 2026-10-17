"""The answer key's grading rule, on hand-made DigiKey products.

Offline. Each product is the shape DigiKey's ProductDetails answers with, cut down
to the fields the rule reads.
"""
import json
from pathlib import Path
import tempfile
import unittest

from bom_scaffold.alternatives.labels import (
    DIGIKEY_TYPED, DROP_IN, FUNCTIONAL, NOTICE, RULES, SPEC_RULE, UNKNOWN, WRONG, build_labels,
    first_number, grade, label_part, notice_successors, number_range, record_label_calls,
)
from bom_scaffold.alternatives.recording import BudgetSpent, FinderRecording, PartChoice
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from tests.support import FakeDigiKey


def product(category: int, **values: str) -> dict:
    """A product in ``category``; keyword names are "p<ParameterId>"."""
    return {
        "Category": {"CategoryId": 1, "ChildCategories": [{"CategoryId": category, "ChildCategories": []}]},
        "Parameters": [
            {"ParameterId": int(name[1:]), "ValueText": text} for name, text in values.items()
        ],
    }


def ldo(**changes: str) -> dict:
    values = {
        "p255": "Positive", "p41": "Fixed", "p1065": "1", "p573": "35V", "p1779": "5V",
        "p1429": "-", "p2065": "2V @ 1A (Typ)", "p129": "1A", "p477": "6.5 mA",
        "p252": "0°C ~ 125°C", "p69": "Through Hole", "p16": "TO-220-3",
    }
    values.update(changes)
    return product(699, **values)


def capacitor(**changes: str) -> dict:
    values = {
        "p2049": "0.1 µF", "p3": "±10%", "p14": "50V", "p17": "X7R",
        "p252": "-55°C ~ 125°C", "p69": "Surface Mount, MLCC", "p16": "0603 (1608 Metric)",
    }
    values.update(changes)
    return product(60, **values)


class GradeTest(unittest.TestCase):
    def test_the_same_part_is_a_drop_in(self):
        self.assertEqual(grade(ldo(), ldo()).grade, DROP_IN)

    def test_better_values_are_still_a_drop_in(self):
        better = ldo(p573="40V", p2065="1.1V @ 1A", p129="1.5A", p252="-40°C ~ 125°C")
        self.assertEqual(grade(ldo(), better).grade, DROP_IN)

    def test_a_worse_key_value_is_wrong_and_named(self):
        result = grade(ldo(), ldo(p129="500mA"))
        self.assertEqual(result.grade, WRONG)
        self.assertEqual([v.name for v in result.deciding()], ["Current - Output"])

    def test_a_fixed_output_voltage_must_match(self):
        self.assertEqual(grade(ldo(), ldo(p1779="3.3V")).grade, WRONG)

    def test_an_adjustable_output_reaching_lower_serves(self):
        adjustable = dict(p41="Adjustable", p1779="1.25V", p1429="30V")
        self.assertEqual(grade(ldo(**adjustable), ldo(**{**adjustable, "p1779": "0.8V"})).grade, DROP_IN)

    def test_a_different_package_is_functional(self):
        result = grade(ldo(), ldo(p69="Surface Mount", p16="TO-252-3, DPAK"))
        self.assertEqual(result.grade, FUNCTIONAL)
        self.assertEqual({v.name for v in result.deciding()}, {"Package / Case", "Mounting Type"})

    def test_one_shared_package_alias_is_the_same_package(self):
        original = ldo(p16="TO-226-3, TO-92-3 Long Body")
        self.assertEqual(grade(original, ldo(p16="TO-226-3, TO-92-3 (TO-226AA)")).grade, DROP_IN)

    def test_a_value_the_candidate_does_not_publish_is_unknown(self):
        result = grade(ldo(), ldo(p129="-"))
        self.assertEqual(result.grade, UNKNOWN)
        self.assertEqual([v.name for v in result.deciding()], ["Current - Output"])

    def test_a_value_the_original_does_not_publish_asks_nothing(self):
        self.assertEqual(grade(ldo(p2065="-"), ldo(p2065="5V @ 1A")).grade, DROP_IN)

    def test_a_missing_package_is_unknown(self):
        self.assertEqual(grade(ldo(), ldo(p16="-")).grade, UNKNOWN)

    def test_another_category_is_wrong(self):
        self.assertEqual(grade(ldo(), capacitor()).grade, WRONG)

    def test_the_searched_category_stands_in_for_a_missing_one(self):
        candidate = ldo()
        del candidate["Category"]
        self.assertEqual(grade(ldo(), candidate, candidate_category=60).grade, WRONG)
        self.assertEqual(grade(ldo(), candidate, candidate_category=699).grade, DROP_IN)

    def test_a_category_with_no_rule_is_unknown(self):
        self.assertEqual(grade(product(1, p16="SOT-23"), product(1, p16="SOT-23")).grade, UNKNOWN)

    def test_values_differing_only_in_extra_noise_are_irrelevant(self):
        # Quiescent current is not a key parameter: a higher one does not make it wrong.
        self.assertEqual(grade(ldo(), ldo(p477="8 mA")).grade, DROP_IN)


class CapacitorTest(unittest.TestCase):
    def test_capacitance_must_match_across_prefixes(self):
        self.assertEqual(grade(capacitor(), capacitor(p2049="100 nF")).grade, DROP_IN)
        self.assertEqual(grade(capacitor(), capacitor(p2049="0.22 µF")).grade, WRONG)

    def test_a_better_dielectric_serves_and_a_worse_one_does_not(self):
        self.assertEqual(grade(capacitor(), capacitor(p17="C0G, NP0")).grade, DROP_IN)
        self.assertEqual(grade(capacitor(), capacitor(p17="X5R")).grade, WRONG)

    def test_a_tighter_tolerance_and_higher_rating_serve(self):
        self.assertEqual(grade(capacitor(), capacitor(p3="±5%", p14="100V")).grade, DROP_IN)

    def test_a_narrower_temperature_range_is_wrong(self):
        self.assertEqual(grade(capacitor(), capacitor(p252="-55°C ~ 85°C")).grade, WRONG)


class ValueTest(unittest.TestCase):
    def test_numbers_in_base_units(self):
        cases = {
            "0.5 µV": 5e-7, "10 kOhms": 1e4, "3 MHz": 3e6, "2V @ 1A (Typ)": 2.0,
            "-102dBm": -102.0, "±10%": 10.0, "0.063W, 1/16W": 0.063, "64K x 8": 64e3,
            "512KB (512K x 8)": 512e3, "77mOhm @ 1A, 4.5V": 0.077, "5 mA": 5e-3,
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(first_number(text), value, delta=abs(value) * 1e-9)

    def test_ranges(self):
        self.assertEqual(number_range("-40°C ~ 85°C (TA)"), (-40.0, 85.0))
        self.assertEqual(number_range("3.3V"), (3.3, 3.3))
        self.assertIsNone(number_range("Yes"))

    def test_every_rule_names_its_category(self):
        for category, (name, keys) in RULES.items():
            with self.subTest(category=category):
                self.assertTrue(name)
                self.assertEqual(len({key.parameter_id for key in keys}), len(keys))


# --- the label set ---------------------------------------------------------

NOTICE_URL = "https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/1/PD16140.pdf"
# The onsemi layout: "EOL Part  Suggested Replacement Part", one pair per row.
NOTICE_TEXT = """Product Discontinuance #16140
Device to be Discontinued and Recommended Replacement Parts
EOL Part Suggested Replacement Part
MC7805BT MC7805BTG
MC7805CT MC7805CTG
"""


def named(mpn: str, base: dict) -> dict:
    return {**base, "ManufacturerProductNumber": mpn, "Manufacturer": {"Name": "onsemi"}}


def details(product: dict) -> dict:
    return {"call": "product_details", "args": [product["ManufacturerProductNumber"]], "kwargs": {},
            "answer": {"Product": product}, "retrieved_at": "2026-10-17T08:00:00+00:00"}


def recorded_part(*, calls: list, notices: list | None = None) -> dict:
    part = {
        "subject": {"kind": "mpn", "value": "MC7805CT", "namespace": "onsemi"},
        "recorded_at": "2026-10-17T08:00:00+00:00",
        "lifecycle": {"source": "assess_lifecycle", "outcome": {"status": "ok", "value": {"evidence": [
            {"evidence_id": "ev_notice", "source_locator": NOTICE_URL, "claim": "PCN Obsolescence/EOL"},
            {"evidence_id": "ev_status", "source_locator": "https://www.digikey.com/p/1", "claim": "Obsolete"},
        ]}}},
        "health": {"nexar": "w4_nexar_disabled", "model": None, "model_reachable": None},
        "calls": {"digikey": calls, "nexar": []},
        "model": [],
    }
    if notices is not None:
        part["notices"] = notices
    return part


ORIGINAL = named("MC7805CT", ldo())
SUBSTITUTES = {"call": "substitutions", "args": ["MC7805CT"], "kwargs": {"includes": None},
               "answer": {"ProductSubstitutes": [
                   {"ManufacturerProductNumber": "L7805CV", "SubstituteType": "Similar",
                    "Manufacturer": {"Name": "STMicroelectronics"}},
                   {"ManufacturerProductNumber": "LM7812CT", "SubstituteType": "Similar",
                    "Manufacturer": {"Name": "Texas Instruments"}},
               ]}, "retrieved_at": "2026-10-17T08:00:00+00:00"}
SEARCH = {"call": "keyword_search", "args": ["voltage regulator"], "kwargs": {"category_id": 699},
          "answer": {"Products": [
              named("MC7805CT", ldo()),  # searches return the original too
              named("LM340AT-5.0", ldo(p129="1.5A")),
              named("UA7805CKCS", ldo(p69="Surface Mount", p16="TO-263-3")),
          ]}, "retrieved_at": "2026-10-17T08:00:00+00:00"}
CHOICE = PartChoice(subject={"kind": "mpn", "value": "MC7805CT", "namespace": "onsemi"},
                    category="regulator", role="at_risk", expect="Obsolete", why="test part")


class NoticeSuccessorTest(unittest.TestCase):
    def test_the_originals_own_table_row_names_its_replacement(self):
        self.assertEqual(notice_successors(NOTICE_TEXT, "MC7805CT"), [["MC7805CTG"]])

    def test_a_naming_phrase_names_the_part_after_it(self):
        text = "The new ordering code is SQ3585CEV-T1_GE3 which has identical silicon."
        self.assertEqual(notice_successors(text, "SQ3585EV-T1_GE3"), [["SQ3585CEV-T1_GE3"]])

    def test_a_row_in_a_notice_with_no_replacement_column_names_nothing(self):
        self.assertEqual(notice_successors("Affected parts:\nMC7805CT MC7805BT\n", "MC7805CT"), [])

    def test_the_originals_family_on_its_row_is_not_a_successor(self):
        row = "Replacement Orderable Part#\nTDA8037TT/C1J 935301501118 TDA8037TT/C1 TDA8035HN/C1,118\n"
        self.assertEqual(notice_successors(row, "TDA8037TT/C1J"), [["TDA8035HN/C1,118"]])

    def test_a_list_of_other_parts_without_the_original_names_nothing(self):
        self.assertEqual(notice_successors(NOTICE_TEXT, "LM317T"), [])


class LabelPartTest(unittest.TestCase):
    def label(self, **arguments):
        result = label_part(recorded_part(**arguments), "MC7805CT")
        return result, {label["mpn"]: label for label in result["labels"]}

    def test_the_pool_is_graded_and_tiered_and_leaves_out_the_original(self):
        calls = [details(ORIGINAL), SUBSTITUTES, SEARCH,
                 details(named("L7805CV", ldo(p129="1.5A"))), details(named("LM7812CT", ldo(p1779="12V")))]
        result, labels = self.label(calls=calls)

        self.assertNotIn("MC7805CT", labels)
        self.assertEqual((labels["L7805CV"]["grade"], labels["L7805CV"]["tier"]), (DROP_IN, DIGIKEY_TYPED))
        self.assertEqual((labels["LM340AT-5.0"]["grade"], labels["LM340AT-5.0"]["tier"]), (DROP_IN, SPEC_RULE))
        self.assertEqual(labels["UA7805CKCS"]["grade"], FUNCTIONAL)
        self.assertEqual(labels["LM7812CT"]["grade"], WRONG)
        self.assertEqual(labels["LM7812CT"]["basis"][0]["parameter"], "Voltage - Output (Min/Fixed)")
        self.assertEqual(result["category"], 699)

    def test_a_source_claiming_equivalence_that_the_rule_calls_wrong_is_a_conflict(self):
        substitutes = json.loads(json.dumps(SUBSTITUTES))
        substitutes["answer"]["ProductSubstitutes"][1]["SubstituteType"] = "Direct"
        calls = [details(ORIGINAL), substitutes, details(named("L7805CV", ldo(p129="500mA"))),
                 details(named("LM7812CT", ldo(p1779="12V")))]
        result, labels = self.label(calls=calls)
        # L7805CV is only "Similar": wrong, but DigiKey never said it would serve.
        self.assertEqual(labels["L7805CV"]["grade"], WRONG)
        self.assertEqual([c["mpn"] for c in result["conflicts"]], ["LM7812CT"])

    def test_a_substitute_with_no_details_is_unknown_and_a_gap(self):
        result, labels = self.label(calls=[details(ORIGINAL), SUBSTITUTES])
        self.assertEqual(labels["L7805CV"]["grade"], UNKNOWN)
        self.assertEqual(sorted(result["gaps"]), ["L7805CV", "LM7812CT"])

    def test_a_notice_successor_counts_once_digikey_knows_it(self):
        notices = [{"evidence_id": "ev_notice", "url": NOTICE_URL, "text": NOTICE_TEXT}]
        _, labels = self.label(calls=[details(ORIGINAL)], notices=notices)
        self.assertEqual(labels, {})

        _, labels = self.label(calls=[details(ORIGINAL), details(named("MC7805CTG", ldo()))], notices=notices)
        self.assertEqual((labels["MC7805CTG"]["grade"], labels["MC7805CTG"]["tier"]), (DROP_IN, NOTICE))

    def test_a_name_in_another_category_on_the_originals_row_is_not_a_successor(self):
        row = "Replacement\nMC7805CT 74HC595D MC7805CTG\n"
        notices = [{"evidence_id": "ev_notice", "url": NOTICE_URL, "text": row}]
        calls = [details(ORIGINAL), details(named("74HC595D", capacitor())), details(named("MC7805CTG", ldo()))]
        _, labels = self.label(calls=calls, notices=notices)
        self.assertEqual(sorted(labels), ["MC7805CTG"])
        self.assertEqual(labels["MC7805CTG"]["tier"], NOTICE)

    def test_an_override_replaces_the_grade_and_keeps_the_rules(self):
        calls = [details(ORIGINAL), SUBSTITUTES, details(named("L7805CV", ldo())),
                 details(named("LM7812CT", ldo(p1779="12V")))]
        calls[1] = json.loads(json.dumps(SUBSTITUTES))
        calls[1]["answer"]["ProductSubstitutes"][1]["SubstituteType"] = "Direct"
        overrides = [{"part": "MC7805CT", "mpn": "LM7812CT", "grade": FUNCTIONAL, "reason": "test"}]
        result = label_part(recorded_part(calls=calls), "MC7805CT", overrides)
        label = next(l for l in result["labels"] if l["mpn"] == "LM7812CT")
        self.assertEqual((label["grade"], label["rule_grade"], label["override"]), (FUNCTIONAL, WRONG, "test"))
        self.assertTrue(result["conflicts"][0]["resolved_by_override"])


class LabelPassTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.recording = FinderRecording(Path(folder.name))
        self.recording.save_part(recorded_part(calls=[details(ORIGINAL), SUBSTITUTES]))

    def test_the_pass_reads_notices_and_looks_up_what_the_labels_need_once(self):
        digikey = FakeDigiKey(product_details={
            "L7805CV": {"Product": named("L7805CV", ldo())},
            "LM7812CT": {"Product": named("LM7812CT", ldo(p1779="12V"))},
            "MC7805CTG": {"Product": named("MC7805CTG", ldo())},
        })
        read = []

        def read_notice(url):
            read.append(url)
            return NOTICE_TEXT

        added = record_label_calls(self.recording, CHOICE, digikey=digikey, read_notice=read_notice,
                                   now=lambda: "2026-10-17T09:00:00+00:00")
        self.assertEqual(added, {"notices": 1, "digikey": 3})
        self.assertEqual(read, [NOTICE_URL], "only the change notice, not the product page")

        again = record_label_calls(self.recording, CHOICE, digikey=digikey, read_notice=read_notice)
        self.assertEqual(again, {"notices": 0, "digikey": 0})

        labels = build_labels(self.recording, [CHOICE])
        part = labels["parts"]["MC7805CT"]
        self.assertEqual(part["gaps"], [])
        self.assertEqual({l["mpn"]: l["tier"] for l in part["labels"]},
                         {"L7805CV": DIGIKEY_TYPED, "LM7812CT": DIGIKEY_TYPED, "MC7805CTG": NOTICE})
        self.assertEqual(labels["summary"]["parts_with_a_drop_in"], 1)

    def test_a_rate_limited_answer_stops_the_pass_and_saves_nothing(self):
        digikey = FakeDigiKey(product_details=DigiKeyError("digikey_rate_limited", "slow down"))
        with self.assertRaises(BudgetSpent):
            record_label_calls(self.recording, CHOICE, digikey=digikey, read_notice=lambda url: NOTICE_TEXT)
        self.assertNotIn("notices", self.recording.part(CHOICE.subject))

    def test_an_unreadable_notice_and_an_unknown_part_are_recorded_not_raised(self):
        digikey = FakeDigiKey(product_details={
            "L7805CV": DigiKeyNoRecord("digikey_no_record", "none"),
            "LM7812CT": DigiKeyNoRecord("digikey_no_record", "none"),
        })

        def read_notice(url):
            raise OSError("host could not be reached")

        added = record_label_calls(self.recording, CHOICE, digikey=digikey, read_notice=read_notice)
        self.assertEqual(added, {"notices": 1, "digikey": 2})
        part = self.recording.part(CHOICE.subject)
        self.assertIn("host could not be reached", part["notices"][0]["error"])


if __name__ == "__main__":
    unittest.main()
