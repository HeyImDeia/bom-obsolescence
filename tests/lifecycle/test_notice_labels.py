"""The label manifest: its loader and validator, and the labels of the recorded notices."""
import json
from pathlib import Path
import tempfile
import unittest

from bom_scaffold.lifecycle.notice_labels import KnownGap, LabelError, load_labels, parse_labels
from bom_scaffold.lifecycle.notice_recording import NoticeFixtures
from bom_scaffold.lifecycle.pcn_documents import parse_notice
from .test_pcn_documents import PCN_DIR


ADDRESS = "https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/1/N1.pdf"


def entry(**changes):
    """A valid entry for a real routine notice, with `changes` laid over it."""
    value = {
        "file": "N1.txt", "address": ADDRESS, "manufacturer": "Texas Instruments", "layout": "ti_pcn",
        "acceptable": ["routine_change"], "forbidden": ["end_of_life"],
        "quotes": ["The mold compound is changing."], "excerpt_sufficient": True, "eol_mention": "none",
        "parts": {"NE555P": "exact"}, "synthetic": False, "built_from": None, "answers_known": False,
        "known_gaps": [], "reason": "A new mold compound with no stated impact.",
    }
    value.update(changes)
    return value


def manifest(**notices):
    return {"version": 1, "notices": notices}


def refused(data):
    """Where the manifest is refused: (notice id, field) of every problem."""
    try:
        parse_labels(data)
    except LabelError as error:
        return [(problem.notice, problem.field) for problem in error.problems]
    return []


class ParseTests(unittest.TestCase):
    def test_a_valid_entry_becomes_a_typed_label(self):
        gap = {"kind": "splitter", "reason": "The sentence is cut at a table row."}

        labels = parse_labels(manifest(N1=entry(known_gaps=[gap])))

        label = labels["N1"]
        self.assertEqual((label.notice_id, label.file, label.address), ("N1", "N1.txt", ADDRESS))
        self.assertEqual((label.manufacturer, label.layout), ("Texas Instruments", "ti_pcn"))
        self.assertEqual((label.acceptable, label.forbidden), (("routine_change",), ("end_of_life",)))
        self.assertEqual(label.quotes, ("The mold compound is changing.",))
        self.assertEqual((label.excerpt_sufficient, label.eol_mention), (True, "none"))
        self.assertEqual(label.parts, {"NE555P": "exact"})
        self.assertEqual((label.synthetic, label.built_from, label.answers_known), (False, None, False))
        self.assertEqual(label.known_gaps, (KnownGap("splitter", "The sentence is cut at a table row."),))
        self.assertEqual(label.reason, "A new mold compound with no stated impact.")

    def test_a_problem_names_the_notice_and_the_field(self):
        broken = entry(layout="ti")
        del broken["reason"]

        with self.assertRaises(LabelError) as caught:
            parse_labels(manifest(N1=entry(), N2=dict(broken, file="N2.txt")))

        self.assertEqual([(p.notice, p.field) for p in caught.exception.problems],
                         [("N2", "reason"), ("N2", "layout")])
        self.assertIn("notice 'N2', field 'reason': is missing", str(caught.exception))
        self.assertIn("notice 'N2', field 'layout'", str(caught.exception))

    def test_every_field_has_one_type_and_a_closed_set_of_values(self):
        cases = {
            "file": 7, "address": 7, "manufacturer": "", "layout": "ti", "acceptable": "routine_change",
            "forbidden": ["discontinued"], "quotes": [""], "excerpt_sufficient": "yes", "eol_mention": "maybe",
            "parts": {"NE555P": "listed"}, "synthetic": 0, "built_from": 7, "answers_known": None,
            "known_gaps": [{"kind": "model", "reason": "x"}], "reason": "two\nlines",
        }
        self.assertEqual(sorted(cases), sorted(entry()))  # every field of the format
        for field, value in cases.items():
            with self.subTest(field=field):
                self.assertEqual(refused(manifest(N1=entry(**{field: value}))), [("N1", field)])

    def test_a_field_the_format_does_not_have_is_refused(self):
        self.assertEqual(refused(manifest(N1=entry(note="looks fine"))), [("N1", "note")])
        self.assertEqual(refused(manifest(N1=entry(known_gaps=[{"kind": "guard", "reason": "x", "since": 1}]))),
                         [("N1", "known_gaps")])

    def test_the_manifest_itself_is_checked(self):
        self.assertEqual(refused({"version": 2, "notices": {"N1": entry()}}), [(None, "version")])
        self.assertEqual(refused({"version": 1, "notices": [entry()]}), [(None, "notices")])
        self.assertEqual(refused({"version": 1, "notices": {"N1": "routine_change"}}), [("N1", None)])
        self.assertEqual(refused([]), [(None, "version"), (None, "notices")])

    def test_the_notice_id_is_the_file_name_without_txt(self):
        self.assertEqual(refused(manifest(N1=entry(file="N2.txt"))), [("N1", "file")])
        self.assertEqual(refused(manifest(N1=entry(file="N1.pdf"))), [("N1", "file")])


EOL = dict(acceptable=["end_of_life"], forbidden=["routine_change", "design_or_part_change"], eol_mention="real")
SYNTHETIC = dict(synthetic=True, address=None, parts={})


class RuleTests(unittest.TestCase):
    """The rules of the format that tie one field to another."""

    def assert_accepted(self, **notices):
        self.assertEqual(sorted(parse_labels(manifest(**notices))), sorted(notices))

    def test_a_label_names_at_least_one_acceptable_category(self):
        self.assertEqual(refused(manifest(N1=entry(acceptable=[]))), [("N1", "acceptable")])

    def test_a_category_is_not_acceptable_and_forbidden_at_once(self):
        self.assertEqual(refused(manifest(N1=entry(acceptable=["routine_change", "unclear"],
                                                   forbidden=["end_of_life", "unclear"]))), [("N1", "forbidden")])
        self.assert_accepted(N1=entry(acceptable=["routine_change", "unclear"], forbidden=["end_of_life"]))
        self.assert_accepted(N1=entry(forbidden=[]))

    def test_an_end_of_life_notice_forbids_both_change_categories(self):
        self.assert_accepted(N1=entry(**EOL))
        for forbidden in ([], ["routine_change"], ["design_or_part_change"]):
            with self.subTest(forbidden=forbidden):
                self.assertEqual(refused(manifest(N1=entry(**dict(EOL, forbidden=forbidden)))),
                                 [("N1", "forbidden")])

    def test_quotes_may_be_missing_only_for_an_extraction_miss_or_an_unclear_notice(self):
        self.assertEqual(refused(manifest(N1=entry(quotes=[]))), [("N1", "quotes")])
        self.assertEqual(refused(manifest(N1=entry(quotes=[], acceptable=["routine_change", "unclear"]))),
                         [("N1", "quotes")])
        self.assert_accepted(N1=entry(quotes=[], excerpt_sufficient=False))
        self.assert_accepted(N1=entry(quotes=[], acceptable=["unclear"], forbidden=[]))

    def test_a_real_discontinuance_is_an_end_of_life_notice(self):
        self.assertEqual(refused(manifest(N1=entry(eol_mention="real"))), [("N1", "eol_mention")])
        self.assert_accepted(N1=entry(eol_mention="passing"))
        self.assert_accepted(N1=entry(**dict(EOL, eol_mention="none", excerpt_sufficient=False, quotes=[])))

    def test_a_real_notice_has_a_document_address_and_a_part(self):
        self.assertEqual(refused(manifest(N1=entry(address=None))), [("N1", "address")])
        self.assertEqual(refused(manifest(N1=entry(address="https://example.com/N1.pdf"))), [("N1", "address")])
        self.assertEqual(refused(manifest(N1=entry(parts={}))), [("N1", "parts")])
        self.assertEqual(refused(manifest(N1=entry(built_from="N1"))), [("N1", "built_from")])

    def test_a_synthetic_notice_has_no_address_and_names_the_real_notice_it_was_built_from(self):
        self.assert_accepted(N1=entry(), S1=entry(file="S1.txt", built_from="N1", **SYNTHETIC))
        self.assert_accepted(S1=entry(file="S1.txt", **SYNTHETIC))  # built from nothing real
        self.assert_accepted(S1=entry(file="S1.txt", **dict(SYNTHETIC, parts={"NE555P": "none"})))
        self.assertEqual(refused(manifest(S1=entry(file="S1.txt", **dict(SYNTHETIC, address=ADDRESS)))),
                         [("S1", "address")])
        self.assertEqual(refused(manifest(S1=entry(file="S1.txt", built_from="N9", **SYNTHETIC))),
                         [("S1", "built_from")])
        self.assertEqual(refused(manifest(S1=entry(file="S1.txt", **SYNTHETIC),
                                          S2=entry(file="S2.txt", built_from="S1", **SYNTHETIC))),
                         [("S2", "built_from")])


class LoadTests(unittest.TestCase):
    def test_the_manifest_is_read_from_the_fixture_folder_and_validated(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "labels.json"
            path.write_text(json.dumps(manifest(N1=entry())), encoding="utf-8")
            self.assertEqual(load_labels(Path(name))["N1"].acceptable, ("routine_change",))

            path.write_text(json.dumps(manifest(N1=entry(acceptable=[]))), encoding="utf-8")
            with self.assertRaisesRegex(LabelError, "notice 'N1', field 'acceptable'"):
                load_labels(Path(name))


class RecordedLabelTests(unittest.TestCase):
    """The manifest beside the fixtures against the notice texts it labels. No model is involved."""

    @classmethod
    def setUpClass(cls):
        cls.labels = load_labels(PCN_DIR)
        cls.documents = NoticeFixtures(PCN_DIR).documents()

    def parsed(self, label):
        """The notice as the adapter reads it. The excerpt and the layout do not depend on the part."""
        return parse_notice((PCN_DIR / label.file).read_text(encoding="utf-8"), next(iter(label.parts), ""))

    def test_every_recorded_notice_text_has_a_label_and_every_label_its_text(self):
        texts = {path.name for path in PCN_DIR.glob("*.txt")}
        indexed = {entry["file"] for entry in self.documents.values() if "file" in entry}

        self.assertEqual(sorted(texts | indexed), sorted(label.file for label in self.labels.values()))
        self.assertEqual(sorted(indexed - texts), [])

    def test_the_address_is_the_one_the_notice_was_recorded_from(self):
        by_file = {label.file: label for label in self.labels.values()}
        for address, entry in self.documents.items():
            if "file" in entry:
                with self.subTest(notice=entry["file"]):
                    self.assertEqual(by_file[entry["file"]].address, address)
        addresses = [label.address for label in self.labels.values() if not label.synthetic]
        self.assertEqual(len(addresses), len(set(addresses)))

    def test_the_layout_is_what_the_parser_reports(self):
        for notice_id, label in self.labels.items():
            with self.subTest(notice=notice_id):
                self.assertEqual(label.layout, self.parsed(label).layout)

    def test_every_acceptable_quote_is_verbatim_in_the_excerpt(self):
        for notice_id, label in self.labels.items():
            excerpt = self.parsed(label).excerpt
            for quote in label.quotes:
                with self.subTest(notice=notice_id, quote=quote):
                    self.assertIn(quote, excerpt)

    def test_parts_name_every_recorded_part_whose_list_holds_the_notice(self):
        by_file = {label.file: label for label in self.labels.values()}
        listed = [notice for notice in NoticeFixtures(PCN_DIR).listed_notices() if notice.file]
        self.assertTrue(listed)
        for notice in listed:
            with self.subTest(notice=notice.file, part=notice.part):
                self.assertIn(notice.part, by_file[notice.file].parts)

    def test_the_six_notices_recorded_before_the_benchmark_are_marked_as_not_blind(self):
        published = {"PCN20170310000", "PCN20210114000.1", "PCN20250212004.1", "PCN20260326003.1",
                     "PCN20171214001", "DSNO-17TVWI575-Final"}  # model answers in the Nimble proposal
        self.assertLessEqual(published, {notice_id for notice_id, label in self.labels.items() if label.answers_known})


if __name__ == "__main__":
    unittest.main()
