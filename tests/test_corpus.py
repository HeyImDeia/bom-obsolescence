"""Whole-corpus checks on sami_bom.csv (2,511 rows from 46 source BOMs)."""
import csv
import unittest

from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity
from tests.support import CORPUS, by_line_id, issue_codes

STATES = {"resolved", "ambiguous", "unresolved", "unsupported"}


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outcome = ingest_bom(str(CORPUS))
        cls.lines = by_line_id(cls.outcome["value"] or [])
        cls.identities = {line_id: prepare_identity(line, []) for line_id, line in cls.lines.items()}
        with open(CORPUS, encoding="utf-8", newline="") as handle:
            cls.csv_rows = list(csv.reader(handle))

    def identity(self, line_id, state, code=None, selected=None):
        outcome = self.identities[line_id]
        result = outcome["value"]
        self.assertEqual(result["state"], state, f"{line_id}: {result['explanation']}")
        if code is not None:
            self.assertIn(code, issue_codes(outcome), f"{line_id}: {result['explanation']}")
        if selected is not None:
            self.assertEqual(result["selected"], {"kind": "mpn", "value": selected[0], "namespace": selected[1]})
        return outcome

    def test_every_row_becomes_a_traceable_line(self):
        self.assertEqual(self.outcome["status"], "complete", issue_codes(self.outcome))
        values = self.outcome["value"]
        self.assertEqual(len(values), len(self.csv_rows) - 1)
        for row_number, (line, row) in enumerate(zip(values, self.csv_rows[1:]), start=2):
            self.assertEqual(line["raw_cells"], row)
            self.assertEqual(line["headers"], self.csv_rows[0])
            self.assertEqual(line["line_id"], row[0])
            self.assertTrue(line["source_location"].startswith(f"sami_bom.csv row {row_number}; aggregated row citing original file"))
        self.assertEqual(
            values[0]["source_location"],
            'sami_bom.csv row 2; aggregated row citing original file "Bill of Materials-FMU3_REV_D(FMU3_REV_D).xlsx" '
            "(original sheet/row unknown)")

    def test_identity_columns_are_accepted(self):
        roles = dict(zip(self.csv_rows[0], next(iter(self.lines.values()))["column_roles"]))
        for header in ("line_id", "source_file", "part_identifier", "manufacturer", "distributor", "distributor_pn",
                       "quantity", "value", "package", "procurement_type", "field_provenance", "description"):
            with self.subTest(header=header):
                self.assertEqual((roles[header]["field"], roles[header]["status"]), (header, "accepted"))

    def test_every_identity_is_consistent(self):
        for line_id, outcome in self.identities.items():
            result = outcome["value"]
            with self.subTest(line_id=line_id):
                self.assertEqual(outcome["status"], "complete")
                self.assertEqual(result["line_id"], line_id)
                self.assertIn(result["state"], STATES)
                if result["state"] == "resolved":
                    self.assertIn(result["selected"], result["candidates"])
                    self.assertTrue(result["selected"]["namespace"])
                    self.assertEqual(result["selected"]["kind"], "mpn")
                else:
                    self.assertIsNone(result["selected"])
                carried = {record["evidence_id"] for record in outcome["evidence"]}
                self.assertTrue(set(result["evidence_ids"]) <= carried)
                for issue in outcome["issues"]:
                    self.assertTrue(issue["scope"].startswith("prepare_identity:line "))
                    self.assertEqual(issue["source_location"], self.lines[line_id]["source_location"])

    def test_resolved_parts(self):
        outcome = self.identity("BOM00001", "resolved", "distributor_pn_mismatch", ("CC0402ZRY5V7BB104", "Yageo"))
        self.assertEqual(outcome["value"]["observed"][1], {"kind": "distributor", "value": "810-C1005X7R1C104M", "namespace": None})
        self.identity("BOM00002", "resolved", selected=("C1005C0G1H080C050BA", "TDK"))
        self.assertNotIn("distributor_pn_mismatch", issue_codes(self.identity("BOM00003", "resolved")))
        self.identity("BOM00015", "resolved", selected=("PMEG2005CT,215", "NXP Semiconductors"))
        self.identity("BOM00054", "resolved", selected=("5015", "Keystone"))
        self.identity("BOM00059", "resolved", selected=("BM08B-SURS-TF(LF)(SN)", "JST"))
        observed = self.identity("BOM00073", "resolved", selected=("C1005X5R1V105K050BC", "TDK"))["value"]["observed"]
        self.assertEqual(observed[1], {"kind": "distributor", "value": "25AC8373", "namespace": "Newark"})
        self.assertNotIn("distributor_pn_mismatch", issue_codes(self.identity("BOM01407", "resolved")))

    def test_px4_joined_manufacturers_resolve_with_evidence(self):
        outcome = self.identity("BOM01595", "resolved", selected=("STM32F405RGT6", "STMicroelectronics"))
        self.assertEqual([r["source_locator"] for r in outcome["evidence"]],
                         ["https://github.com/pixhawk/Hardware/blob/master/A_PX4_PARTS_DATABASE.csv"])
        self.assertEqual(outcome["value"]["evidence_ids"], [outcome["evidence"][0]["evidence_id"]])
        self.identity("BOM01802", "resolved", selected=("ERJ-2RKF1001X", "Panasonic"))

    def test_ambiguous_parts(self):
        result = self.identity("BOM00047", "ambiguous", "identifier_whitespace_removed")["value"]
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "MIC5332-SSYMTTR", "namespace": "Microchip"}])
        result = self.identity("BOM00145", "ambiguous", "manufacturer_not_observed")["value"]
        self.assertIsNone(result["candidates"][0]["namespace"])
        self.assertIn("derived:mpn_prefix", result["explanation"])
        self.assertEqual(self.identity("BOM00435", "ambiguous")["value"]["candidates"][0]["value"], "MT3608(SOT23-6)")
        self.assertNotIn("distributor_pn_mismatch", issue_codes(self.identity("BOM01445", "ambiguous")))

    def test_unresolved_and_unsupported_lines(self):
        expected = {
            "BOM00021": ("unresolved", "description_only"), "BOM01463": ("unresolved", "description_only"),
            "BOM00395": ("unresolved", "value_only"), "BOM00408": ("unresolved", "value_only"),
            "BOM00128": ("unsupported", "document_row"), "BOM00129": ("unsupported", "document_row"),
            "BOM00130": ("unsupported", "document_row"),
            "BOM00154": ("unsupported", "board_feature"), "BOM00155": ("unsupported", "board_feature"),
            "BOM00168": ("unsupported", "board_feature"), "BOM00229": ("unsupported", "board_feature"),
            "BOM00289": ("unsupported", "board_feature"), "BOM00512": ("unsupported", "board_feature"),
            "BOM00559": ("unsupported", "board_feature"), "BOM00595": ("unsupported", "board_feature"),
            "BOM00206": ("unsupported", "placeholder_identifier"),
            "BOM00437": ("unsupported", "not_populated"), "BOM00447": ("unsupported", "not_populated"),
            "BOM01452": ("unsupported", "not_populated"), "BOM01472": ("unsupported", "not_populated"),
            "BOM01260": ("unsupported", "make_part"),
            "BOM01447": ("ambiguous", "identifier_from_distributor_number"),  # Mouser numbering states the part number
            "BOM01416": ("ambiguous", "identifier_is_distributor_number"),
        }
        for line_id, (state, code) in expected.items():
            with self.subTest(line_id=line_id):
                self.identity(line_id, state, code)


if __name__ == "__main__":
    unittest.main()
