"""Every labelled notice, recorded and synthetic, through the researcher hook without a model.

The Nimble runner is installed with `configure_evidence_researcher`; its decision model is
the oracle, which answers from the labels. Two things are measured on each notice:

- the splitter: is an acceptable quote among the sentences offered to the model, and does
  every offered sentence verify against the excerpt;
- the end-of-life guard: asked again with a model that calls every notice routine, does the
  guard overrule it exactly when the label says the excerpt really discontinues the products.

A notice where one of them fails carries a `known_gaps` entry in `labels.json`, and the
tests assert that status: fixing the splitter or the guard turns a test red until the entry
is removed on purpose.
"""
from collections import Counter
from dataclasses import dataclass
from functools import cache
import unittest

from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.lifecycle.benchmark import OracleDecisions
from bom_scaffold.lifecycle.evidence_records import SourceBatch
from bom_scaffold.lifecycle.nimble_researcher import NimbleResearcher
from bom_scaffold.lifecycle.notice_labels import load_labels, quote_matches
from bom_scaffold.lifecycle.pcn_classifier import PcnNotice, quote_problem
from bom_scaffold.lifecycle.pcn_documents import parse_notice

from .test_pcn_classifier import NOW, SUBJECT, picks, status_record
from .test_pcn_documents import PCN_DIR


HOSTS = frozenset({"www.digikey.com", "mm.digikey.com"})
# Known gaps by layout, counted on the manifest. A recording run or a fix changes them on purpose.
# The real one fires on a reinstatement notice that still names devices being discontinued; the
# guard's scope rules cleared the four others, where the word was about a material, a site or
# another notice. The three synthetic ones are misses: end of life without a guard word.
REAL_GAPS = {"guard ti_pdn": 1}
SYNTHETIC_GAPS = {"guard generic": 3}


@dataclass
class Measured:
    offered: list[str]            # every sentence offered as a quote, over all groups
    unverified: list[str]         # offered sentences that are not in the excerpt
    quote_asked: bool
    quote_offered: bool           # an acceptable quote is among them
    final: str                    # the final category with the oracle as the model
    guard_fired: bool             # the guard overruled a model that answered routine_change


def notice(label):
    parsed = parse_notice((PCN_DIR / label.file).read_text(encoding="utf-8"), SUBJECT["value"])
    return PcnNotice(
        record={"record_id": "pcn_0", "subject": dict(SUBJECT), "claim": f"Change notice {label.notice_id}.",
                "source_locator": "https://mm.digikey.com/Volume0/opasdata/notice.pdf",
                "publisher": label.manufacturer, "retrieved_at": NOW, "published_on": parsed.published_on,
                "effective_on": parsed.effective_on, "limitations": [], "authority": "manufacturer",
                "category": "unspecified", "lifecycle_status": None},
        pcn_number=parsed.pcn_number or label.notice_id, title=parsed.title or label.notice_id,
        excerpt=parsed.excerpt, sentences=parsed.sentences)  # No PcnType: the guard reads the excerpt alone.


def research(model, subject_notice):
    """One notice through the hook; the final category and the reason, and every call made."""
    calls = []

    def recorded(state, questions):
        calls.append((state, questions))
        return model(state, questions)

    counter = iter(range(10))
    configure_evidence_researcher(NimbleResearcher(
        recorded, lambda _: SourceBatch([status_record()], notices=[subject_notice]), HOSTS,
        evidence_id_factory=lambda: f"ev_{next(counter)}"))
    try:
        outcome = invoke_evidence_researcher({
            "subject": SUBJECT, "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
            "known_evidence": [], "questions": ["Has the manufacturer announced a change?"]})
    finally:
        configure_evidence_researcher(None)
    if outcome["status"] != "complete":
        raise AssertionError(f"research did not complete: {outcome['issues']}")
    # A routine notice is classified but not reported as evidence.
    [found] = outcome["value"]["pcn_classifications"] or [{"category": "routine_change"}]
    return found["category"], found.get("reason"), calls


def calls_it_routine(state, questions):
    return picks(**{name: "routine_change" if name == "category" else "s0" for name in questions})


@cache
def measurements():
    labels = load_labels(PCN_DIR)
    oracle = OracleDecisions(labels, PCN_DIR)
    measured = {}
    for notice_id, label in labels.items():
        subject_notice = notice(label)
        final, _, calls = research(oracle, subject_notice)
        # Quote groups use separate requests; include every group and any play-off.
        quote_questions = [question for _, questions in calls for name, question in questions.items()
                           if name.startswith("quote_")]
        offered = list(dict.fromkeys(sentence for question in quote_questions
                                    for key, sentence in question["criteria"].items() if key != "none"))
        _, reason, _ = research(calls_it_routine, subject_notice)
        measured[notice_id] = Measured(
            offered, [s for s in offered if quote_problem(s, subject_notice.excerpt) is not None],
            bool(quote_questions), any(quote_matches(s, label) for s in offered), final, reason == "eol_signal")
    return labels, measured


def gaps(label, kind):
    return [gap for gap in label.known_gaps if gap.kind == kind]


class ManifestNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.labels, cls.measured = measurements()

    def test_every_offered_sentence_is_in_its_excerpt(self):
        wrong = {notice_id: m.unverified for notice_id, m in self.measured.items() if m.unverified}
        self.assertEqual(wrong, {})

    def test_an_acceptable_quote_is_offered_unless_a_splitter_gap_is_recorded(self):
        unexpected, fixed = [], []
        for notice_id, label in self.labels.items():
            m = self.measured[notice_id]
            # Nothing to offer: the label accepts no quote, or the oracle answered unclear and asked for none.
            missing = bool(label.quotes) and m.quote_asked and not m.quote_offered
            if missing and not gaps(label, "splitter"):
                unexpected.append((notice_id, label.layout))
            if not missing and gaps(label, "splitter"):
                fixed.append(notice_id)
        self.assertEqual(unexpected, [], "no acceptable quote among the offered sentences; fix the splitter "
                                         "(TI, Microchip) or record a splitter gap (generic)")
        self.assertEqual(fixed, [], "the splitter gap is gone: remove it from known_gaps")

    def test_splitter_gaps_are_recorded_only_on_the_generic_layout(self):
        # A splitter failure on a TI or Microchip layout is fixed in the splitter, not recorded.
        self.assertEqual([(notice_id, label.layout) for notice_id, label in self.labels.items()
                          if gaps(label, "splitter") and label.layout != "generic"], [])

    def test_the_guard_fires_exactly_on_a_real_discontinuance_unless_a_guard_gap_is_recorded(self):
        unexpected, fixed = [], []
        for notice_id, label in self.labels.items():
            m = self.measured[notice_id]
            wrong = m.guard_fired != (label.eol_mention == "real")
            if wrong and not gaps(label, "guard"):
                unexpected.append((notice_id, label.eol_mention, "fired" if m.guard_fired else "silent"))
            if not wrong and gaps(label, "guard"):
                fixed.append(notice_id)
        self.assertEqual(unexpected, [], "the guard fired on a notice that discontinues nothing (false alarm) "
                                         "or missed a real discontinuance; record a guard gap")
        self.assertEqual(fixed, [], "the guard gap is gone: remove it from known_gaps")

    def test_without_a_gap_the_oracle_ends_on_an_acceptable_category(self):
        # An extraction miss has no acceptable quote in its excerpt, so it cannot be judged here.
        wrong = [(notice_id, m.final) for notice_id, m in self.measured.items()
                 if not self.labels[notice_id].known_gaps and self.labels[notice_id].excerpt_sufficient
                 and m.final not in self.labels[notice_id].acceptable]
        self.assertEqual(wrong, [])

    def test_a_guard_false_alarm_leaves_the_oracle_notice_unclear(self):
        alarms = {notice_id for notice_id, label in self.labels.items()
                  if gaps(label, "guard") and label.eol_mention != "real"}
        self.assertEqual({self.measured[notice_id].final for notice_id in alarms}, {"unclear"})
        self.assertEqual(len(alarms), 1)

    def test_known_gaps_by_layout(self):
        def count(synthetic):
            found = Counter((gap.kind, label.layout) for label in self.labels.values()
                            if label.synthetic == synthetic for gap in label.known_gaps)
            return {f"{kind} {layout}": number for (kind, layout), number in sorted(found.items())}

        self.assertEqual(count(False), REAL_GAPS)
        self.assertEqual(count(True), SYNTHETIC_GAPS)


if __name__ == "__main__":
    unittest.main()
