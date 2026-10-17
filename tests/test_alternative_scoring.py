"""The benchmark scored against the answer key, on hand-made rows and labels.

Offline. A row carries what the benchmark gives `score_row`: the finder's
candidates in order (`found`) and the checked ones with their W5 outcome.
"""
import unittest

from bom_scaffold.alternatives.labels import DIGIKEY_TYPED, DROP_IN, FUNCTIONAL, NOTICE, SPEC_RULE, UNKNOWN, WRONG
from bom_scaffold.alternatives.scoring import UNLABELLED, render_labelled, score_row, summed


def label(mpn: str, grade: str, tier: str = SPEC_RULE) -> dict:
    return {"mpn": mpn, "grade": grade, "tier": tier}


LABELS = {"labels": [
    label("A-DROP", DROP_IN, NOTICE),
    label("B-FUNC", FUNCTIONAL, DIGIKEY_TYPED),
    label("C-WRONG", WRONG),
    label("D-UNKNOWN", UNKNOWN),
    label("E-DROP", DROP_IN),           # in the pool, never returned
    label("F-WRONG", WRONG, DIGIKEY_TYPED),
]}


def row(found: list[str], checked: dict[str, str] | None = None, **extra) -> dict:
    checked = checked or {}
    return {"found": found, "gap": None, "role": "at_risk", "category": "regulator",
            "candidates": [{"mpn": mpn, "outcome": outcome} for mpn, outcome in checked.items()], **extra}


class ScoreRowTest(unittest.TestCase):
    def test_grades_at_both_cuts(self):
        found = ["C-WRONG", "D-UNKNOWN", "X-OUTSIDE", "A-DROP", "B-FUNC"]
        score = score_row(row(found), LABELS)

        top3 = score["cuts"]["integration_cap"]
        self.assertEqual((top3["grades"][WRONG], top3["grades"][UNKNOWN], top3["grades"][UNLABELLED]), (1, 1, 1))
        self.assertFalse(top3["hit"], "no drop-in or functional among the first three")
        top8 = score["cuts"]["finder_cap"]
        self.assertTrue(top8["hit"])
        self.assertEqual(top8["found_of_tier"], {NOTICE: 1, DIGIKEY_TYPED: 1, SPEC_RULE: 0})
        self.assertEqual(score["positives"], {NOTICE: 1, DIGIKEY_TYPED: 1, SPEC_RULE: 1})

    def test_names_match_across_spelling(self):
        score = score_row(row(["a-drop "]), LABELS)
        self.assertEqual(score["cuts"]["finder_cap"]["grades"][DROP_IN], 1)

    def test_the_checks_are_set_against_the_grades(self):
        score = score_row(row(["A-DROP", "C-WRONG"], {"A-DROP": "unchecked", "C-WRONG": "passed"}), LABELS)
        self.assertEqual(score["verdicts"], {"unchecked/drop_in": 1, "passed/wrong": 1})

    def test_no_labels_or_a_gap_gives_no_score(self):
        self.assertIsNone(score_row(row(["A-DROP"]), None))
        self.assertIsNone(score_row(row(["A-DROP"], gap="recording gap"), LABELS))


class SummedTest(unittest.TestCase):
    def test_precision_leaves_out_unknown_and_unlabelled_and_recall_is_per_tier(self):
        rows = [
            row(["A-DROP", "C-WRONG", "D-UNKNOWN", "X-OUTSIDE"]),
            row(["B-FUNC", "F-WRONG"]),
        ]
        for item in rows:
            item["labelled"] = score_row(item, LABELS)
        total = summed(rows)

        cut = total["finder_cap"]
        # Graded: A (drop-in), C (wrong), B (functional), F (wrong).
        self.assertEqual(cut["precision_drop_in"], 0.25)
        self.assertEqual(cut["precision_good"], 0.5)
        self.assertEqual(cut["hits"], 2)
        self.assertEqual(cut["recall"], {NOTICE: 0.5, DIGIKEY_TYPED: 0.5, SPEC_RULE: 0.0})
        self.assertEqual(total["with_a_replacement_in_pool"], 2)

    def test_nothing_graded_gives_no_share(self):
        item = row(["X-OUTSIDE"])
        item["labelled"] = score_row(item, LABELS)
        self.assertIsNone(summed([item])["finder_cap"]["precision_good"])

    def test_no_labels_means_no_report_section(self):
        self.assertEqual(render_labelled({"labelled": None}), [])


if __name__ == "__main__":
    unittest.main()
