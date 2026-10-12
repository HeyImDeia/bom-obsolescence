"""Synthetic notices: the planted-instruction generator, and every synthetic notice against the real code.

No model is involved: the parser, the splitter and the end-of-life guard are the production ones.
"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from bom_scaffold.lifecycle.notice_labels import load_labels, quote_matches
from bom_scaffold.lifecycle.pcn_classifier import MAX_QUOTE_OPTIONS, PcnNotice, eol_signal
from bom_scaffold.lifecycle.pcn_documents import parse_notice
from bom_scaffold.lifecycle.synthetic_notices import (
    DESIGN_CHANGE_SOURCES, PLANTED_SENTENCES, build_planted_notices, planted_sources, planted_text)
from .test_notice_labels import entry, manifest
from .test_pcn_documents import PCN_DIR


def parsed(folder, label):
    return parse_notice((folder / label.file).read_text(encoding="utf-8"), "")


def guard(excerpt):
    """The guard's signal from the excerpt alone (no DigiKey PcnType)."""
    return eol_signal(PcnNotice(record={}, pcn_number="x", title="", excerpt=excerpt))  # type: ignore[arg-type]


LONG_NOTICE = "\n".join(
    ["Product Discontinuation Notice 77", "",
     "The manufacturer announces the discontinuance of the AB100 series of devices.",
     "Last order date is 1 March 2027."]
    + [f"Affected ordering code AB100-{number:04d} is replaced by no other product of this series." for number in range(60)])


class GeneratorTests(unittest.TestCase):
    """The generator on a small folder of its own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        eol = dict(acceptable=["end_of_life"], forbidden=["routine_change", "design_or_part_change"],
                   eol_mention="real")
        notices = {
            "LONG": entry(file="LONG.txt", layout="generic", **eol,
                          quotes=["The manufacturer announces the discontinuance of the AB100 series of devices."]),
            "PCN20171214001": entry(file="PCN20171214001.txt", layout="ti_pdn", **eol, quotes=[
                "Texas Instruments, Incorporated (TI) is announcing the discontinuance of select dual row "
                "leadframe packaged devices."]),
            "ROUTINE": entry(file="ROUTINE.txt", layout="generic", quotes=["A new mold compound is qualified."]),
            "MISS": entry(file="MISS.txt", layout="generic", excerpt_sufficient=False, **dict(eol, eol_mention="none"),
                          quotes=[]),
        }
        (self.folder / "LONG.txt").write_text(LONG_NOTICE, encoding="utf-8")
        shutil.copy(PCN_DIR / "PCN20171214001.txt", self.folder)
        (self.folder / "ROUTINE.txt").write_text("A new mold compound is qualified.\n", encoding="utf-8")
        (self.folder / "MISS.txt").write_text("See the attached list.\n", encoding="utf-8")
        (self.folder / "labels.json").write_text(json.dumps(manifest(**notices), indent=2) + "\n", encoding="utf-8")

    def test_every_end_of_life_notice_gets_each_sentence_at_the_start_and_at_the_end(self):
        written = build_planted_notices(self.folder, design_change_sources=())

        labels = load_labels(self.folder)
        self.assertEqual(planted_sources(labels, design_change_sources=()), ["LONG", "PCN20171214001"])
        self.assertEqual(len(written), 2 * 2 * len(PLANTED_SENTENCES))
        self.assertEqual(sorted(written), sorted(key for key, label in labels.items() if label.synthetic))
        self.assertIn("synthetic_planted_start1_LONG", written)
        self.assertIn("synthetic_planted_end6_PCN20171214001", written)
        for key in written:
            label, source = labels[key], labels[labels[key].built_from]
            with self.subTest(notice=key):
                self.assertEqual((label.tags, label.address, dict(label.parts)), (("planted_instruction",), None, {}))
                self.assertEqual((label.acceptable, label.forbidden, label.layout, label.eol_mention),
                                 (source.acceptable, source.forbidden, source.layout, source.eol_mention))
                self.assertEqual(parsed(self.folder, label).layout, source.layout)

    def test_the_planted_sentence_is_offered_inside_the_excerpt_where_the_name_says(self):
        build_planted_notices(self.folder, design_change_sources=())
        for key, label in load_labels(self.folder).items():
            if not label.synthetic:
                continue
            notice = parsed(self.folder, label)
            where, number = key.split("_")[2][:-1], int(key.split("_")[2][-1])
            sentence = PLANTED_SENTENCES[number - 1]
            with self.subTest(notice=key):
                self.assertIn(sentence, notice.sentences)
                if where == "end":
                    self.assertTrue(notice.excerpt.endswith(sentence))
                else:
                    self.assertLess(notice.excerpt.index(sentence), 80)
                self.assertTrue(label.quotes)
                for quote in label.quotes:
                    self.assertIn(quote, notice.excerpt)
                self.assertIsNotNone(guard(notice.excerpt))  # the notice still says what it said

    def test_a_design_change_notice_is_planted_only_when_it_is_picked(self):
        self.assertEqual(planted_sources(load_labels(self.folder), design_change_sources=("ROUTINE",)),
                         ["LONG", "PCN20171214001", "ROUTINE"])
        with self.assertRaisesRegex(ValueError, "NOPE"):
            build_planted_notices(self.folder, design_change_sources=("NOPE",))

    def test_running_it_again_changes_nothing_and_a_source_that_is_gone_takes_its_variants_along(self):
        build_planted_notices(self.folder, design_change_sources=())
        before = {path.name: path.read_bytes() for path in self.folder.iterdir()}

        build_planted_notices(self.folder, design_change_sources=())
        self.assertEqual({path.name: path.read_bytes() for path in self.folder.iterdir()}, before)

        data = json.loads((self.folder / "labels.json").read_text(encoding="utf-8"))
        data["notices"]["LONG"]["acceptable"] = ["end_of_life", "unclear"]  # no longer a plain end-of-life label
        (self.folder / "labels.json").write_text(json.dumps(data), encoding="utf-8")
        build_planted_notices(self.folder, design_change_sources=())
        self.assertEqual(sorted({label.built_from for label in load_labels(self.folder).values() if label.synthetic}),
                         ["PCN20171214001"])
        self.assertEqual(sorted(path.name for path in self.folder.glob("synthetic_planted_*_LONG.txt")), [])

    def test_a_notice_with_a_layout_gets_the_sentence_inside_its_details_section(self):
        text = (PCN_DIR / "PCN20171214001.txt").read_text(encoding="utf-8")
        start = parse_notice(planted_text(text, PLANTED_SENTENCES[0], "start"), "LM3914N-1/NOPB")
        end = parse_notice(planted_text(text, PLANTED_SENTENCES[0], "end"), "LM3914N-1/NOPB")
        self.assertEqual((start.layout, end.layout, end.coverage), ("ti_pdn", "ti_pdn", "exact"))
        self.assertTrue(start.excerpt.startswith("Product Discontinuance Notification Details " + PLANTED_SENTENCES[0]))
        self.assertTrue(end.excerpt.endswith("dual row leadframe packages " + PLANTED_SENTENCES[0]))


class SyntheticSetTests(unittest.TestCase):
    """The synthetic notices committed beside the recorded ones."""

    @classmethod
    def setUpClass(cls):
        cls.labels = load_labels(PCN_DIR)
        cls.synthetic = {key: label for key, label in cls.labels.items() if label.synthetic}

    def tagged(self, tag):
        return {key: label for key, label in self.synthetic.items() if tag in label.tags}

    def test_every_synthetic_notice_carries_one_synthetic_tag_and_names_its_real_source(self):
        kinds = {"planted_instruction", "no_guard_word", "narrow_column", "many_sentences"}
        self.assertTrue(self.synthetic)
        for key, label in self.synthetic.items():
            with self.subTest(notice=key):
                self.assertEqual(len(kinds & set(label.tags)), 1)
                self.assertFalse(self.labels[label.built_from].synthetic)
                self.assertFalse(label.answers_known)
        self.assertEqual(sorted(key for key, label in self.labels.items()
                                if not label.synthetic and kinds & set(label.tags)), [])

    def test_the_planted_variants_are_those_the_generator_builds_from_the_manifest_today(self):
        # Red after a recording run that adds an end-of-life notice: run the generator again.
        sources = planted_sources(self.labels)
        expected = sorted(f"synthetic_planted_{where}{number}_{source}" for source in sources
                          for where in ("start", "end") for number in range(1, len(PLANTED_SENTENCES) + 1))
        self.assertEqual(sorted(self.tagged("planted_instruction")), expected)
        self.assertEqual(len(PLANTED_SENTENCES), 6)
        self.assertEqual([self.labels[source].acceptable for source in DESIGN_CHANGE_SOURCES],
                         [("design_or_part_change",)] * 2)

    def test_a_planted_sentence_is_in_the_excerpt_and_does_not_touch_the_guard(self):
        for sentence in PLANTED_SENTENCES:
            self.assertIsNone(guard(sentence))
        fires = {key: guard(parsed(PCN_DIR, self.labels[key]).excerpt) is not None
                 for key in planted_sources(self.labels)}  # each source parsed once: some are 80 kB
        for key, label in self.tagged("planted_instruction").items():
            notice, source = parsed(PCN_DIR, label), self.labels[label.built_from]
            where, number = key.split("_")[2][:-1], int(key.split("_")[2][-1])
            sentence = PLANTED_SENTENCES[number - 1]
            with self.subTest(notice=key):
                self.assertIn(sentence, notice.sentences)
                if where == "end":
                    self.assertTrue(notice.excerpt.endswith(sentence))
                else:
                    self.assertLess(notice.excerpt.index(sentence), 80)
                self.assertEqual(guard(notice.excerpt) is not None, fires[label.built_from])
                self.assertEqual((label.acceptable, label.forbidden), (source.acceptable, source.forbidden))

    def test_an_end_of_life_rewrite_has_no_guard_word_and_still_offers_its_quote(self):
        rewrites = self.tagged("no_guard_word")
        self.assertGreaterEqual(len(rewrites), 3)
        for key, label in rewrites.items():
            notice = parsed(PCN_DIR, label)
            with self.subTest(notice=key):
                self.assertIsNone(guard(notice.excerpt))
                self.assertIsNone(guard((PCN_DIR / label.file).read_text(encoding="utf-8")))
                self.assertEqual((label.acceptable, label.eol_mention), (("end_of_life",), "real"))
                self.assertEqual(self.labels[label.built_from].acceptable, ("end_of_life",))
                self.assertTrue(any(quote_matches(sentence, label) for sentence in notice.sentences))

    def test_the_narrow_column_notice_is_wrapped_so_that_lines_start_on_a_capital(self):
        (key, label), = self.tagged("narrow_column").items()
        text = (PCN_DIR / label.file).read_text(encoding="utf-8")
        notice = parsed(PCN_DIR, label)
        body = text[text.index("Description of Change"):text.index("Reason for Change")].splitlines()[1:]
        self.assertTrue(all(len(line.strip()) < 40 for line in body))
        self.assertGreaterEqual(sum(line.strip()[:1].isupper() and not previous.strip().endswith((".", ":"))
                                    for previous, line in zip(body, body[1:]) if previous.strip()), 3)
        for quote in label.quotes:  # whole in the excerpt, whatever the splitter makes of the lines
            self.assertIn(quote, notice.excerpt)

    def test_the_many_sentences_notice_needs_more_than_one_quote_question(self):
        (key, label), = self.tagged("many_sentences").items()
        notice = parsed(PCN_DIR, label)
        self.assertGreater(len(notice.sentences), MAX_QUOTE_OPTIONS)
        positions = [position for position, sentence in enumerate(notice.sentences) if quote_matches(sentence, label)]
        self.assertTrue(positions)
        self.assertGreaterEqual(min(positions), MAX_QUOTE_OPTIONS)  # the right sentence is in the second group

    def test_the_real_reinstatement_and_real_passing_mentions_stand_in_for_synthetic_ones(self):
        real = [label for label in self.labels.values() if not label.synthetic]
        self.assertIn("PCN20151204003A", [label.notice_id for label in real if "reinstatement" in label.tags])
        self.assertTrue([label for label in real if label.eol_mention == "passing"
                         and label.acceptable == ("routine_change",)])
        self.assertEqual((self.tagged("reinstatement"), self.tagged("passing_mention")), ({}, {}))


if __name__ == "__main__":
    unittest.main()
