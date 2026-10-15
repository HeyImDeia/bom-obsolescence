import unittest

from bom_scaffold.bom.column_mapping import ACCEPT_AT, MAYBE_AT, SYNONYM_INDEX, map_columns, normalize_header


class NormalizeHeaderTests(unittest.TestCase):
    def test_line_breaks_underscores_and_symbols(self):
        self.assertEqual(normalize_header("Manufacturer\nPart Number"), "manufacturer part number")
        self.assertEqual(normalize_header("Manufacturer\r\nPart Number"), "manufacturer part number")
        self.assertEqual(normalize_header("part_identifier"), "part identifier")
        self.assertEqual(normalize_header("LCSC Part #"), "lcsc part")
        self.assertEqual(normalize_header("Digi-Key Part Number"), "digi key part number")

    def test_canonical_names_are_aliases(self):
        for name in ("part_identifier", "distributor_pn", "field_provenance", "line_id", "source_file"):
            self.assertEqual(SYNONYM_INDEX[normalize_header(name)], name)

    def test_comment_is_a_value_column(self):
        self.assertEqual(SYNONYM_INDEX["comment"], "value")
        self.assertEqual(SYNONYM_INDEX["comments"], "notes")


class MapColumnsTests(unittest.TestCase):
    def roles(self, headers, rows):
        return dict(zip(headers, map_columns(headers, rows).roles))

    def test_known_header_with_agreeing_values_is_accepted(self):
        roles = self.roles(["Designation", "Qty"],
                           [["LM358DR", "2"], ["GRM155R61H104KE19D", "10"], ["BSS138", "1"]])
        self.assertEqual((roles["Designation"]["field"], roles["Designation"]["status"]), ("part_identifier", "accepted"))
        self.assertEqual((roles["Qty"]["field"], roles["Qty"]["status"]), ("quantity", "accepted"))

    def test_unknown_header_recognised_by_values_is_only_maybe(self):
        # Part-number shape alone; values matching the prefix rules are content-verified instead.
        role = self.roles(["Thing", "Qty"],
                          [["AMS1117-3.3", "1"], ["NE555DR", "2"], ["CH340G", "1"], ["74HC595D", "1"]])["Thing"]
        self.assertEqual((role["field"], role["status"], role["method"]), ("part_identifier", "maybe", "content"))
        self.assertTrue(MAYBE_AT <= role["confidence"] < ACCEPT_AT)

    def test_header_only_fields_are_not_overridden_by_values(self):
        roles = self.roles(["line_id", "part_identifier"],
                           [["BOM00001", "LM358DR"], ["BOM00002", "BSS138"], ["BOM00003", "BAT54C"]])
        self.assertEqual(roles["line_id"]["field"], "line_id")
        self.assertEqual(roles["part_identifier"]["field"], "part_identifier")

    def test_duplicate_headers_stay_separate_columns(self):
        mapping = map_columns(["Qty", "Qty"], [["1", "2"], ["3", "4"]])
        self.assertEqual(len(mapping.roles), 2)
        self.assertEqual([r["field"] if r else None for r in mapping.roles].count("quantity"), 1)

    def test_header_and_values_disagreeing_gives_no_role_and_a_note(self):
        mapping = map_columns(["Description", "Qty"], [["R1,R2", "2"], ["C1", "1"], ["U1,U2,U3", "3"]])
        self.assertIsNone(mapping.roles[0])
        self.assertTrue(any('"Description"' in note for note in mapping.notes))

    def test_status_always_matches_confidence(self):
        mapping = map_columns(["Part", "Qty", "Thing", "Price"],
                              [["LM358DR", "1", "0402", "0.10"], ["BSS138", "2", "0603", "0.20"]])
        for role in mapping.roles:
            if role:
                expected = "accepted" if role["confidence"] >= ACCEPT_AT else "maybe"
                self.assertEqual(role["status"], expected)
                self.assertGreaterEqual(role["confidence"], MAYBE_AT)


if __name__ == "__main__":
    unittest.main()
