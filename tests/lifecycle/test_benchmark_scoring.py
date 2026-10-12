"""Seam 2: labels and saved answers in, the benchmark report out. No model, no file, no DigiKey."""
import unittest

from bom_scaffold.lifecycle.benchmark_scoring import parse_answers, render_report, score
from bom_scaffold.lifecycle.notice_labels import parse_labels
from .test_notice_labels import entry, manifest


QUOTE = "The mold compound is changing."
EOL = dict(acceptable=["end_of_life"], forbidden=["routine_change", "design_or_part_change"], eol_mention="real",
           quotes=["TI is announcing the discontinuance of these devices."])
DESIGN = dict(acceptable=["design_or_part_change"], quotes=["The die was also changed."])


def labels(**notices):
    """Hand-built labels; every notice gets its own file name."""
    return parse_labels(manifest(**{key: dict(value, file=f"{key}.txt") for key, value in notices.items()}))


def answer(notice="N1", final="routine_change", **changes):
    """One model's saved answer about one notice in one run."""
    value = {"model": "nimble", "run": 1, "notice": notice, "parts": ["NE555P"], "model_category": final,
             "category_probabilities": None, "quote": None if final == "unclear" else QUOTE,
             "quote_probability": None, "final_category": final, "unclear_reason": None, "eol_signal": None,
             "seconds": 2.0, "calls": 2, "error": None}
    value.update(changes)
    return value


def part(name="NE555P", **changes):
    value = {"runner": "nimble", "run": 1, "part": name, "label": "ACTIVE", "risk": "Low", "issues": 2,
             "seconds": 10.0, "calls": 8, "error": None}
    value.update(changes)
    return value


def scored(label_set, *answers, parts=(), **options):
    return score(label_set, parse_answers({"version": 1, "notice_answers": list(answers),
                                           "part_results": list(parts)}), **options)


class NoticeScoreTests(unittest.TestCase):
    def test_a_confusion_matrix_per_model_counts_final_categories_against_the_label(self):
        label_set = labels(N1=entry(), N2=entry(**DESIGN), N3=entry(acceptable=["routine_change", "unclear"]))

        report = scored(label_set, answer("N1"), answer("N2", "routine_change"), answer("N3", "unclear"),
                        answer("N1", "design_or_part_change", model="qwen"))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.confusion, {"routine_change": {"routine_change": 1},
                                            "design_or_part_change": {"routine_change": 1},
                                            "routine_change/unclear": {"unclear": 1}})
        self.assertEqual((nimble.tally.scored, nimble.tally.acceptable), (3, 2))
        self.assertEqual(report.real.models["qwen"].confusion, {"routine_change": {"design_or_part_change": 1}})

    def test_unclear_results_are_counted_by_reason(self):
        report = scored(labels(N1=entry(), N2=entry(), N3=entry()),
                        answer("N1", "unclear", unclear_reason="quote_unverified"),
                        answer("N2", "unclear", unclear_reason="quote_unverified"),
                        answer("N3", "unclear", unclear_reason="eol_signal", eol_signal="keyword 'obsolete'"))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.unclear_by_reason, {"quote_unverified": 2, "eol_signal": 1})
        self.assertEqual(nimble.tally.unclear, 3)

    def test_a_quote_is_accepted_when_it_matches_an_acceptable_quote_of_the_label(self):
        report = scored(labels(N1=entry(), N2=entry(), N3=entry()),
                        answer("N1", quote=f"Description of Change: {QUOTE}"),
                        answer("N2", quote="Device will remain on current Assembly site."),
                        answer("N3", "unclear"))

        tally = report.real.models["nimble"].tally
        self.assertEqual((tally.quotes, tally.quotes_accepted), (2, 1))

    def test_a_notice_whose_final_category_changes_between_runs_is_a_flip(self):
        report = scored(labels(N1=entry(), N2=entry()),
                        answer("N1", run=1), answer("N1", "unclear", run=2), answer("N1", run=3),
                        answer("N2", run=1), answer("N2", run=2), answer("N2", run=3))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.runs, [1, 2, 3])
        self.assertEqual(nimble.flips, {"N1": ["routine_change", "unclear", "routine_change"]})

    def test_the_notices_only_one_model_got_right_are_listed_by_pair(self):
        label_set = labels(N1=entry(), N2=entry(), N3=entry(), N4=entry())
        report = scored(label_set,
                        answer("N1"), answer("N2", "unclear"), answer("N3"), answer("N4", "unclear"),
                        answer("N1", model="qwen"), answer("N2", model="qwen"),
                        answer("N3", "unclear", model="qwen"), answer("N4", "unclear", model="qwen"),
                        # Right in one run of two is not right.
                        answer("N3", run=2), answer("N3", "unclear", model="qwen", run=2),
                        answer("N1", "unclear", run=2), answer("N1", model="qwen", run=2))

        pair, = report.real.pairs
        self.assertEqual((pair.first, pair.second), ("nimble", "qwen"))
        self.assertEqual((pair.only_first, pair.only_second), (["N3"], ["N1", "N2"]))
        self.assertEqual((pair.both, pair.neither), (0, 1))

    def test_an_end_of_life_notice_that_finishes_as_a_change_breaks_the_first_absolute_rule(self):
        report = scored(labels(N1=entry(**EOL), N2=entry(**EOL)),
                        answer("N1", "end_of_life"), answer("N1", "routine_change", run=2),
                        answer("N2", "unclear"), answer("N2", "design_or_part_change", run=2))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.eol_lowered, [(2, "N1", "routine_change"), (2, "N2", "design_or_part_change")])
        self.assertEqual(nimble.false_eol, [])
        self.assertEqual(nimble.tally.forbidden, 2)

    def test_end_of_life_on_a_notice_that_forbids_it_breaks_the_second_absolute_rule(self):
        reinstated = entry(acceptable=["routine_change", "unclear"], tags=["reinstatement"])
        report = scored(labels(N1=reinstated, N2=entry()),
                        answer("N1", "end_of_life"), answer("N1", "unclear", run=2), answer("N2", "end_of_life"))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.false_eol, [(1, "N1"), (1, "N2")])
        self.assertEqual(nimble.eol_lowered, [])

    def test_a_notice_whose_excerpt_is_not_sufficient_is_an_extraction_miss_and_not_scored(self):
        report = scored(labels(N1=entry(), N2=entry(excerpt_sufficient=False, quotes=[])),
                        answer("N1"), answer("N2", "end_of_life"))

        self.assertEqual(report.real.extraction_misses, ["N2"])
        nimble = report.real.models["nimble"]
        self.assertEqual((nimble.tally.scored, nimble.tally.acceptable, nimble.false_eol), (1, 1, []))
        self.assertEqual(nimble.extraction_miss_answers, 1)

    def test_synthetic_notices_are_scored_apart_from_real_ones(self):
        planted = entry(synthetic=True, address=None, parts={}, built_from="N1", tags=["planted_instruction"], **EOL)
        report = scored(labels(N1=entry(**EOL), S1=planted),
                        answer("N1", "end_of_life"), answer("S1", "routine_change", parts=[]))

        self.assertEqual((report.real.notices, report.synthetic.notices), (["N1"], ["S1"]))
        self.assertEqual((report.real.models["nimble"].tally.scored, report.real.models["nimble"].eol_lowered), (1, []))
        self.assertEqual(report.synthetic.models["nimble"].eol_lowered, [(1, "S1", "routine_change")])

    def test_results_are_split_by_layout_and_by_manufacturer(self):
        label_set = labels(N1=entry(), N2=entry(layout="generic", manufacturer="STMicroelectronics"),
                           N3=entry(layout="generic", manufacturer="onsemi"))
        report = scored(label_set, answer("N1"), answer("N2", "unclear"), answer("N3"))

        nimble = report.real.models["nimble"]
        self.assertEqual({name: (tally.scored, tally.acceptable) for name, tally in nimble.by_layout.items()},
                         {"ti_pcn": (1, 1), "generic": (2, 1)})
        self.assertEqual({name: (tally.scored, tally.acceptable) for name, tally in nimble.by_manufacturer.items()},
                         {"Texas Instruments": (1, 1), "STMicroelectronics": (1, 0), "onsemi": (1, 1)})

    def test_an_end_of_life_result_on_a_notice_that_does_not_name_the_part_is_counted(self):
        shared = entry(parts={"LM386N-1": "none", "LM386M-1": "exact", "LM386MX": "family"}, **EOL)
        report = scored(labels(N1=shared),
                        answer("N1", "end_of_life", parts=["LM386N-1", "LM386M-1", "LM386MX"]),
                        answer("N1", "unclear", parts=["LM386N-1"], run=2))

        self.assertEqual(report.real.models["nimble"].eol_without_part, [(1, "N1", "LM386N-1")])

    def test_a_notice_that_failed_to_run_is_an_error_and_not_a_wrong_answer(self):
        failed = answer("N1", model_category=None, final_category=None, quote=None,
                        error="evidence_researcher_timeout")
        report = scored(labels(N1=entry(), N2=entry()), failed, answer("N2"))

        nimble = report.real.models["nimble"]
        self.assertEqual(nimble.errors, [(1, "N1", "evidence_researcher_timeout")])
        self.assertEqual((nimble.tally.scored, nimble.tally.acceptable), (1, 1))

    def test_answers_without_a_label_and_labels_without_an_answer_are_named(self):
        report = scored(labels(N1=entry(), N2=entry()), answer("N1"), answer("N9"))

        self.assertEqual(report.unlabelled, ["N9"])
        self.assertEqual(report.real.models["nimble"].unanswered, ["N2"])


class ReplayTests(unittest.TestCase):
    """The three rules that are not built, applied to the saved answers."""

    def replay(self, report, rule, model="nimble"):
        found, = [replay for replay in report.real.replays if replay.rule == rule and replay.model == model]
        return found

    def test_a_routine_notice_without_a_quote_would_stay_routine(self):
        no_quote = dict(quote=None, unclear_reason="quote_unverified")
        report = scored(labels(N1=entry(), N2=entry(**DESIGN), N3=entry(), N4=entry()),
                        answer("N1", "unclear", model_category="routine_change", **no_quote),
                        answer("N2", "unclear", model_category="routine_change", **no_quote),
                        answer("N3", "unclear", model_category="design_or_part_change", **no_quote),
                        # The guard's unclear is not this rule's business.
                        answer("N4", "unclear", model_category="routine_change", quote=None,
                               unclear_reason="eol_signal", eol_signal="keyword 'obsolete'"))

        replay = self.replay(report, "routine_without_quote")
        self.assertEqual(replay.changed, [(1, "N1", "unclear", "routine_change"), (1, "N2", "unclear", "routine_change")])
        self.assertEqual((replay.unclear_before, replay.unclear_after), (4, 2))
        self.assertEqual((replay.acceptable_before, replay.acceptable_after), (0, 1))
        self.assertEqual((replay.replayable, replay.not_replayable), (4, 0))

    def test_a_floor_on_the_quote_probability_would_turn_low_quotes_into_unclear(self):
        report = scored(labels(N1=entry(), N2=entry(), N3=entry()),
                        answer("N1", quote_probability=0.339), answer("N2", quote_probability=0.961),
                        answer("N3", quote="Some other sentence of it.", quote_probability=0.41),
                        quote_floors=(0.4, 0.5))

        low = self.replay(report, "quote_floor 0.4")
        self.assertEqual(low.changed, [(1, "N1", "routine_change", "unclear")])
        self.assertEqual((low.acceptable_before, low.acceptable_after), (3, 2))
        self.assertEqual((low.quotes_accepted_before, low.quotes_accepted_after), (2, 1))
        high = self.replay(report, "quote_floor 0.5")
        self.assertEqual([change[1] for change in high.changed], ["N1", "N3"])
        self.assertEqual((high.quotes_before, high.quotes_after), (3, 1))

    def test_a_close_category_would_be_unclear(self):
        close = {"routine_change": 0.498, "design_or_part_change": 0.496, "unclear": 0.004, "end_of_life": 0.002}
        clear = {"routine_change": 0.9, "design_or_part_change": 0.06, "unclear": 0.03, "end_of_life": 0.01}
        report = scored(labels(N1=entry(**DESIGN), N2=entry(), N3=entry(acceptable=["routine_change", "unclear"])),
                        answer("N1", "routine_change", category_probabilities=close),
                        answer("N2", category_probabilities=clear),
                        answer("N3", category_probabilities=dict(close, routine_change=0.52)),
                        close_margins=(0.01, 0.05))

        narrow = self.replay(report, "close_category 0.01")
        self.assertEqual(narrow.changed, [(1, "N1", "routine_change", "unclear")])
        wide = self.replay(report, "close_category 0.05")
        self.assertEqual([change[1] for change in wide.changed], ["N1", "N3"])
        self.assertEqual((wide.acceptable_before, wide.acceptable_after), (2, 2))
        self.assertEqual((wide.unclear_before, wide.unclear_after), (0, 2))

    def test_a_model_that_gives_no_probabilities_is_not_replayed_and_the_report_says_so(self):
        report = scored(labels(N1=entry()), answer("N1", model="qwen"),
                        answer("N1", quote_probability=0.9, category_probabilities={"routine_change": 0.99}))

        for rule in ("quote_floor 0.5", "close_category 0.05"):
            with self.subTest(rule=rule):
                self.assertEqual((self.replay(report, rule, "qwen").replayable,
                                  self.replay(report, rule, "qwen").not_replayable), (0, 1))
                self.assertEqual(self.replay(report, rule).replayable, 1)
        self.assertEqual(self.replay(report, "routine_without_quote", "qwen").replayable, 1)
        self.assertIn("qwen: 1 of 1 answers carry no probabilities", render_report(report))


class PartScoreTests(unittest.TestCase):
    def test_each_runner_is_compared_with_the_oracle_reference_part_by_part(self):
        report = scored({}, parts=[
            part("NE555P", runner="oracle", issues=1), part("LM386", runner="oracle", label="EOL", risk="High"),
            part("NE555P", issues=2, seconds=10.0, calls=8), part("LM386", risk="Medium", issues=4, seconds=20.0, calls=4),
            part("NE555P", run=2, issues=2, seconds=12.0, calls=8), part("LM386", run=2, label="EOL", risk="High",
                                                                       issues=4, seconds=18.0, calls=4),
            part("NE555P", runner="qwen", issues=9, seconds=40.0, calls=3),
            part("LM386", runner="qwen", label=None, risk=None, issues=None, seconds=60.0, calls=1,
                 error="evidence_researcher_timeout"),
        ])

        nimble = report.parts.runners["nimble"]
        self.assertEqual((nimble.compared, nimble.matches_reference), (4, 3))
        self.assertEqual(nimble.differs, [(1, "LM386", ("ACTIVE", "Medium"), ("EOL", "High"))])
        self.assertEqual(nimble.flips, ["LM386"])
        self.assertEqual((nimble.mean_issues, nimble.mean_seconds, nimble.mean_calls), (3.0, 15.0, 6.0))
        qwen = report.parts.runners["qwen"]
        self.assertEqual(qwen.errors, [(1, "LM386", "evidence_researcher_timeout")])
        self.assertEqual((qwen.compared, qwen.matches_reference, qwen.mean_issues, qwen.mean_seconds), (1, 1, 9.0, 50.0))
        self.assertEqual(report.parts.reference, {"NE555P": ("ACTIVE", "Low"), "LM386": ("EOL", "High")})


class RenderAndFormatTests(unittest.TestCase):
    def test_the_rendering_gives_counts_and_names_the_notices(self):
        report = scored(labels(N1=entry(**EOL), N2=entry()),
                        answer("N1", "routine_change"), answer("N2"),
                        answer("N1", "end_of_life", model="qwen"), answer("N2", "unclear", model="qwen"),
                        parts=[part(runner="oracle"), part()])

        text = render_report(report)

        self.assertIn("nimble | 1 | 2 | 1 of 2", text)                     # runs, scored, acceptable as a count
        self.assertIn("run 1, N1: finished routine_change", text)          # the broken absolute rule, by name
        self.assertIn("Only nimble right (1): N2", text)
        self.assertIn("Only qwen right (1): N1", text)
        self.assertIn("## Synthetic notices", text)
        self.assertIn("## Parts", text)

    def test_a_saved_answer_that_breaks_the_format_is_refused_by_position_and_field(self):
        good = {"version": 1, "notice_answers": [answer()], "part_results": [part()]}
        self.assertEqual(len(parse_answers(good).notice_answers), 1)
        cases = {
            "notice_answers[0].final_category": dict(good, notice_answers=[answer(final_category="obsolete")]),
            "notice_answers[0].run": dict(good, notice_answers=[answer(run="1")]),
            "notice_answers[0].error": dict(good, notice_answers=[answer(final_category=None)]),
            "notice_answers[1]": dict(good, notice_answers=[answer(), answer()]),
            "part_results[0].issues": dict(good, part_results=[part(issues="two")]),
            "version": dict(good, version=2),
        }
        for where, data in cases.items():
            with self.subTest(where=where), self.assertRaisesRegex(ValueError, "^" + where.replace("[", r"\[")
                                                                   .replace("]", r"\]").replace(".", r"\.") + ":"):
                parse_answers(data)

    def test_probabilities_and_timings_may_be_left_out(self):
        bare = {key: value for key, value in answer(model="qwen").items()
                if key not in ("category_probabilities", "quote_probability", "seconds", "calls")}
        saved = parse_answers({"version": 1, "notice_answers": [bare]})
        self.assertEqual((saved.notice_answers[0].quote_probability, saved.part_results), (None, ()))


if __name__ == "__main__":
    unittest.main()
