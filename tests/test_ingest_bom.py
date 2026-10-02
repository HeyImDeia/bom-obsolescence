import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bom_scaffold.bom.ingestion import ingest_bom
from tests.support import RAW, build_workbook, by_line_id, issue_codes

try:
    import openpyxl
except ImportError:
    openpyxl = None

try:
    import python_calamine
except ImportError:
    python_calamine = None


def fields(line):
    return [role["field"] if role else None for role in line["column_roles"]]


class TextFileTests(unittest.TestCase):
    def test_semicolon_file_keeps_raw_cells_headers_and_locations(self):
        outcome = ingest_bom(str(RAW / "semicolon_value_column.csv"))
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("no_part_identifier_column", issue_codes(outcome))
        self.assertEqual(len(outcome["value"]), 7)
        line = by_line_id(outcome["value"])["semicolon_value_column.csv#3"]
        self.assertEqual(line["source_file"], "semicolon_value_column.csv")
        self.assertEqual(line["source_location"], "semicolon_value_column.csv row 3")
        self.assertEqual(line["headers"], ["Designator", "Qty", "Value", "Package"])
        self.assertEqual(line["raw_cells"], ["U1", "1", "MT3608(SOT23-6)", "SOT23-6"])
        self.assertEqual(fields(line), ["reference_designators", "quantity", "value", "package"])

    def test_title_blank_and_section_rows_are_located_not_read(self):
        outcome = ingest_bom(str(RAW / "title_sections_mouser.csv"))
        codes = issue_codes(outcome)
        self.assertIn("row_above_header", codes)
        self.assertEqual(codes.count("section_row"), 2)
        self.assertEqual(
            [line["line_id"] for line in outcome["value"]],
            ["title_sections_mouser.csv#5", "title_sections_mouser.csv#6",
             "title_sections_mouser.csv#7", "title_sections_mouser.csv#9"])
        sections = [i["source_location"] for i in outcome["issues"] if i["code"] == "section_row"]
        self.assertEqual(sections, ["title_sections_mouser.csv row 4", "title_sections_mouser.csv row 8"])

    def test_multiline_quoted_headers_and_shifted_row(self):
        outcome = ingest_bom(str(RAW / "multiline_headers_supplier.csv"))
        self.assertEqual(outcome["status"], "complete")
        first = outcome["value"][0]
        self.assertEqual(first["headers"][0].replace("\r\n", "\n"), "Manufacturer\nPart Number")
        self.assertEqual(fields(first)[:8], ["part_identifier", "manufacturer", "distributor", "distributor_pn",
                                             "quantity", "reference_designators", "unit_cost", "notes"])
        self.assertEqual(len(first["raw_cells"]), 9)
        shifted = [i["source_location"] for i in outcome["issues"] if i["code"] == "cells_beyond_header"]
        self.assertEqual(shifted, ["multiline_headers_supplier.csv row 8"])
        self.assertEqual(by_line_id(outcome["value"])["multiline_headers_supplier.csv#4"]["raw_cells"][0],
                         "LPC1758FBD80,551")

    def test_jlcpcb_layout(self):
        outcome = ingest_bom(str(RAW / "jlcpcb_comment_lcsc.csv"))
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("no_quantity_column", issue_codes(outcome))
        self.assertEqual(fields(outcome["value"][0]), ["value", "reference_designators", "package", "distributor_pn"])


class TemporaryFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def assertNoValue(self, outcome, status, code):
        self.assertEqual(outcome["status"], status)
        self.assertIsNone(outcome["value"])
        self.assertIn(code, issue_codes(outcome))

    def test_missing_file(self):
        self.assertNoValue(ingest_bom(str(self.folder / "absent.csv")), "failed", "file_not_found")

    def test_unsupported_extensions(self):
        for name in ("bom.pdf", "bom.xml", "noextension"):
            with self.subTest(name=name):
                self.assertNoValue(ingest_bom(self.write(name, b"x")), "unsupported", "unsupported_format")

    def test_empty_files(self):
        self.assertNoValue(ingest_bom(self.write("empty.csv", b"")), "failed", "empty_file")
        self.assertNoValue(ingest_bom(self.write("commas.csv", b",,,\r\n,,,\r\n")), "failed", "empty_file")

    def test_binary_content_with_text_extension(self):
        self.assertNoValue(ingest_bom(self.write("fake.csv", b"PK\x03\x04\x00\x00binary")), "failed", "binary_content")

    def test_table_that_is_not_a_bom(self):
        outcome = ingest_bom(self.write("people.csv", b"Name,Email\nAda,ada@example.com\nAlan,alan@example.com\n"))
        self.assertNoValue(outcome, "unsupported", "no_bom_table")
        self.assertIn("not_a_bom_table", issue_codes(outcome))

    def test_header_without_lines(self):
        outcome = ingest_bom(self.write("header.csv", b"Part Number,Qty\n"))
        self.assertNoValue(outcome, "failed", "no_bom_lines")
        self.assertIn("no_data_rows", issue_codes(outcome))

    def test_non_utf8_file_is_read_with_a_visible_fallback(self):
        data = "Part Number,Qty,Description\nGRM155R61H104KE19D,2,CAP 100µF\n".encode("cp1252")
        outcome = ingest_bom(self.write("latin.csv", data))
        self.assertEqual(outcome["status"], "complete")
        self.assertIn("encoding_fallback", issue_codes(outcome))
        self.assertEqual(outcome["value"][0]["raw_cells"][2], "CAP 100µF")

    def test_utf8_byte_order_mark_is_not_part_of_the_header(self):
        outcome = ingest_bom(self.write("bom.csv", "﻿Part Number,Qty\nLM358DR,1\n".encode("utf-8")))
        self.assertEqual(outcome["value"][0]["headers"], ["Part Number", "Qty"])

    def test_tab_separated_file(self):
        outcome = ingest_bom(self.write("bom.tsv", b"Part Number\tQty\nLM358DR\t1\n"))
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["value"][0]["raw_cells"], ["LM358DR", "1"])

    def test_line_id_column_is_kept_only_when_unique(self):
        good = ingest_bom(self.write("ids.csv", b"line_id,Part Number,Qty\nA-1,LM358DR,1\nA-2,BSS138,2\n"))
        self.assertEqual([line["line_id"] for line in good["value"]], ["A-1", "A-2"])
        repeated = ingest_bom(self.write("dup.csv", b"line_id,Part Number,Qty\nA-1,LM358DR,1\nA-1,BSS138,2\n"))
        self.assertEqual([line["line_id"] for line in repeated["value"]], ["dup.csv#2", "dup.csv#3"])
        self.assertIn("line_id_column_not_usable", issue_codes(repeated))

    def test_workbook_without_openpyxl_is_unsupported(self):
        path = self.write("board.xlsx", b"")
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            outcome = ingest_bom(path)
        self.assertNoValue(outcome, "unsupported", "xlsx_reader_missing")
        self.assertEqual(outcome["issues"][0]["kind"], "operational")

    @unittest.skipIf(openpyxl is None, "openpyxl is not installed")
    def test_damaged_workbook(self):
        self.assertNoValue(ingest_bom(self.write("broken.xlsx", b"not a zip file")), "failed", "file_unreadable")

    @unittest.skipIf(python_calamine is None, "python-calamine is not installed")
    def test_damaged_calamine_files(self):
        for name in ("broken.xls", "broken.xlsb", "broken.ods"):
            with self.subTest(name=name):
                self.assertNoValue(ingest_bom(self.write(name, b"not a spreadsheet")), "failed", "file_unreadable")

    def test_calamine_formats_without_the_package_are_unsupported(self):
        path = self.write("board.ods", b"")
        with mock.patch.dict(sys.modules, {"python_calamine": None}):
            outcome = ingest_bom(path)
        self.assertNoValue(outcome, "unsupported", "spreadsheet_reader_missing")
        self.assertEqual(outcome["issues"][0]["kind"], "operational")


@unittest.skipIf(python_calamine is None, "python-calamine is not installed")
class OtherSpreadsheetFormatTests(unittest.TestCase):
    """board.xls / .xlsb / .ods were saved by Excel from the same workbook as build_workbook()."""

    def test_same_lines_as_the_xlsx_workbook(self):
        for extension in ("xls", "xlsb", "ods"):
            with self.subTest(extension=extension):
                name = f"board.{extension}"
                outcome = ingest_bom(str(RAW / name))
                self.assertEqual(outcome["status"], "complete", issue_codes(outcome))
                lines = by_line_id(outcome["value"])
                self.assertEqual(list(lines), [f"{name}#BOM!4", f"{name}#BOM!5", f"{name}#BOM!7", f"{name}#BOM!8",
                                               f"{name}#Mechanical!2", f"{name}#Mechanical!3"])
                first = lines[f"{name}#BOM!4"]
                self.assertEqual(first["source_location"], f'{name} sheet "BOM" row 4')
                self.assertEqual(first["raw_cells"], ["1", "2", "Yageo", "RC0402FR-0710KL", "RES 10K 1% 0402",
                                                      "Digi-Key", "311-10.0KLRCT-ND"])
                self.assertEqual(lines[f"{name}#BOM!7"]["raw_cells"][2:4], [None, "742792664"])
                self.assertEqual(fields(first), [None, "quantity", "manufacturer", "part_identifier",
                                                 "description", "distributor", "distributor_pn"])
                for code in ("not_a_bom_table", "row_above_header", "section_row", "repeated_header_row"):
                    self.assertIn(code, issue_codes(outcome))


@unittest.skipIf(openpyxl is None, "openpyxl is not installed")
class WorkbookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = Path(cls.tmp.name) / "board.xlsx"
        build_workbook(path)
        cls.outcome = ingest_bom(str(path))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_sheets_are_read(self):
        self.assertEqual(self.outcome["status"], "complete")
        self.assertEqual([line["line_id"] for line in self.outcome["value"]], [
            "board.xlsx#BOM!4", "board.xlsx#BOM!5", "board.xlsx#BOM!7", "board.xlsx#BOM!8",
            "board.xlsx#Mechanical!2", "board.xlsx#Mechanical!3"])

    def test_skipped_rows_and_sheets_are_reported(self):
        codes = issue_codes(self.outcome)
        for code in ("not_a_bom_table", "row_above_header", "section_row", "repeated_header_row", "empty_sheet"):
            self.assertIn(code, codes)
        repeated = next(i for i in self.outcome["issues"] if i["code"] == "repeated_header_row")
        self.assertEqual(repeated["source_location"], 'board.xlsx sheet "BOM" row 6')

    def test_cells_keep_displayed_text_and_blanks(self):
        lines = by_line_id(self.outcome["value"])
        first = lines["board.xlsx#BOM!4"]
        self.assertEqual(first["source_location"], 'board.xlsx sheet "BOM" row 4')
        self.assertEqual(first["raw_cells"],
                         ["1", "2", "Yageo", "RC0402FR-0710KL", "RES 10K 1% 0402", "Digi-Key", "311-10.0KLRCT-ND"])
        self.assertEqual(lines["board.xlsx#BOM!7"]["raw_cells"][2:4], [None, "742792664"])
        self.assertEqual(fields(first), [None, "quantity", "manufacturer", "part_identifier",
                                         "description", "distributor", "distributor_pn"])


if __name__ == "__main__":
    unittest.main()
