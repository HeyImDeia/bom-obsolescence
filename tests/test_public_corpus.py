"""Regression guard on the public BOM corpus (tests/data/public_boms).

The three flexible-ingestion measures (.scratch/flexible-ingestion/spec.md) must
never drop below the recorded numbers. Raise them when a change improves them.

The corpus is also read *stratified*. One corpus-wide ratio hides which BOM shapes
the code handles and lets a single file swing the headline, so every file carries a
shape (see ``file_shape``) and the resolution floor is applied per shape. A shape is
read from the accepted columns, so it says nothing about whether the part numbers
are real orderable codes: olimex-* sit in "part number and manufacturer columns" and
still resolve nothing offline. Candidate quality is measure 4's question.

``eligible_lines`` (the lines a lookup would settle) is reported but not guarded:
cleaning a file of EDA symbol names that were read as part numbers legitimately
lowers it, and that is an improvement, which a floor cannot express.
"""
import unittest

from bom_scaffold.bom.ingestion import ingest_bom
from scripts.corpus_measures import SHAPES, corpus_files, measure_corpus, shape_summaries

try:
    import openpyxl
    import python_calamine
except ImportError:
    openpyxl = python_calamine = None

# Recorded with scripts/corpus_measures.py; update both when a change raises them.
FILES_WITH_COLUMNS = 11   # of 20 files
# LOOKUP_LINES was lowered 998 -> 926 on purpose, and it is not a regression. 72
# lines were EDA library and symbol names read as part numbers (R-EU_R0402_TI,
# C-EUC0603_DWS, LED/RED/0603, NPN-TRANSISTOR_SOT23); they are `unresolved` now
# (`eda_symbol_name`) instead of a lookup subject. They could never resolve, so
# measure 2 was the wrong floor to hold them: RESOLVED_LINES is the number a change
# must not lower, and it is unchanged at 696.
LOOKUP_LINES = 926        # of 1334 BOM Lines
RESOLVED_LINES = 696      # of 1334 BOM Lines

# Resolved lines per shape. All 696 offline resolutions come from the files that
# accept both a part-number and a manufacturer column; the other 9 files resolve
# none offline and depend on measure 4.
RESOLVED_BY_SHAPE = {
    "part number and manufacturer columns": 696,
    "part-number column, no manufacturer": 0,
    "no part-number column, candidates recovered": 0,
    "no identifier source": 0,
}


@unittest.skipIf(openpyxl is None or python_calamine is None,
                 "the corpus has .xlsx, .xls and .ods files; pip install -r requirements.txt")
class PublicCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = measure_corpus()

    def test_corpus_is_complete(self):
        self.assertEqual(len(corpus_files()), 20)
        self.assertEqual(sum(r.lines for r in self.results), 1334)

    def test_files_with_part_number_and_manufacturer_columns_do_not_drop(self):
        self.assertGreaterEqual(sum(1 for r in self.results if r.columns_accepted), FILES_WITH_COLUMNS)

    def test_lines_that_can_be_looked_up_do_not_drop(self):
        self.assertGreaterEqual(sum(r.lookup_lines for r in self.results), LOOKUP_LINES)

    def test_lines_that_resolve_from_the_bom_itself_do_not_drop(self):
        self.assertGreaterEqual(sum(r.resolved_lines for r in self.results), RESOLVED_LINES)

    def test_every_file_has_one_of_the_four_shapes(self):
        self.assertEqual({r.shape for r in self.results}, set(SHAPES))

    def test_each_shape_resolves_at_least_as_many_lines_as_recorded(self):
        totals = {summary.shape: summary.resolved_lines for summary in shape_summaries(self.results)}
        for shape, floor in RESOLVED_BY_SHAPE.items():
            with self.subTest(shape=shape):
                self.assertGreaterEqual(totals.get(shape, 0), floor)

    def test_the_shapes_partition_the_corpus(self):
        """No file may escape a shape, and the per-shape totals must add up."""
        summaries = shape_summaries(self.results)
        self.assertEqual(sum(summary.files for summary in summaries), len(self.results))
        self.assertEqual(sum(summary.lines for summary in summaries),
                         sum(r.lines for r in self.results))
        self.assertEqual(sum(summary.eligible_lines for summary in summaries),
                         sum(r.eligible_lines for r in self.results))

    def test_the_corpus_has_no_product_links(self):
        """So a suite rule: no change here can guard the vendor-link path.

        The corpus names no retail product link, so `bom_scaffold/sources/` is
        guarded by tests/data/raw/vendor_links.csv and tests/sources/test_vendor_link.py
        instead. If a file here ever gains a `part_url` column, this test fails on
        purpose: the corpus would then be part of that guard too.
        """
        linked = []
        for path in corpus_files():
            for line in ingest_bom(str(path))["value"] or []:
                roles = line.get("column_roles") or []
                if any(r and r["field"] == "part_url" for r in roles):
                    linked.append(f"{path.name}:{line['line_id']}")
        self.assertEqual(linked, [])
