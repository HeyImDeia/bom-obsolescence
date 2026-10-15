"""Regression guard on the public BOM corpus (tests/data/public_boms).

The three flexible-ingestion measures (.scratch/flexible-ingestion/spec.md) must
never drop below the recorded numbers. Raise them when a change improves them.
"""
import unittest

from scripts.corpus_measures import corpus_files, measure_corpus

try:
    import openpyxl
    import python_calamine
except ImportError:
    openpyxl = python_calamine = None

# Recorded with scripts/corpus_measures.py; update both when a change raises them.
FILES_WITH_COLUMNS = 11   # of 20 files
LOOKUP_LINES = 863        # of 1334 BOM Lines
RESOLVED_LINES = 561      # of 1334 BOM Lines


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
