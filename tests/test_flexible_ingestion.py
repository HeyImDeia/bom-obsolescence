"""Flexible BOM ingestion (.scratch/flexible-ingestion/spec.md), through the public functions.

A small BOM file goes in; the tests read only public outputs: accepted column
fields, identity state and selection, approved alternates, issue codes and
lookup subjects.
"""
import csv
import tempfile
import unittest
from pathlib import Path

from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity
from tests.support import issue_codes


class BomFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def ingest(self, rows, name="bom.csv"):
        path = self.folder / name
        with open(path, "w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows(rows)
        outcome = ingest_bom(str(path))
        self.assertIsNotNone(outcome["value"], issue_codes(outcome))
        return outcome["value"]

    def identities(self, rows):
        return [prepare_identity(line, []) for line in self.ingest(rows)]

    def accepted_fields(self, rows):
        """Header -> accepted field for the file's columns (None when not accepted)."""
        line = self.ingest(rows)[0]
        return {header: role["field"] if role and role["status"] == "accepted" else None
                for header, role in zip(line["headers"], line["column_roles"])}


class HeaderWordRuleTests(BomFileTests):
    def test_mfr_p_n_header_is_read_as_the_part_number(self):
        identities = self.identities([
            ["Mfr. P/N", "Manufacturer", "Qty"],
            ["LM358DR", "Texas Instruments", "2"],
            ["STM32F103C8T6", "STMicroelectronics", "1"],
            ["GRM155R71C104KA88D", "Murata", "10"],
        ])
        self.assertEqual([i["value"]["state"] for i in identities], ["resolved"] * 3)
        self.assertEqual(identities[0]["value"]["selected"],
                         {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"})

    def test_maker_and_number_words_give_a_part_number_column(self):
        for header in ("Manuf. Part Code", "Mfg Part #", "Part # (Mfg)"):
            with self.subTest(header=header):
                fields = self.accepted_fields([
                    [header, "Qty"], ["LM358DR", "2"], ["STM32F103C8T6", "1"], ["RC0402FR-0710KL", "4"]])
                self.assertEqual(fields[header], "part_identifier")

    def test_distributor_and_number_words_give_a_distributor_number_column(self):
        for header in ("Vendor P/N", "Supplier Part #", "LCSC P/N"):
            with self.subTest(header=header):
                fields = self.accepted_fields([
                    ["MPN", header, "Qty"],
                    ["LM358DR", "595-LM358DR", "2"], ["STM32F103C8T6", "C8734", "1"],
                    ["RC0402FR-0710KL", "311-10.0KLRCT-ND", "4"]])
                self.assertEqual(fields[header], "distributor_pn")
                self.assertEqual(fields["MPN"], "part_identifier")

    def test_supplier_alone_stays_a_distributor_and_manufacturer_alone_is_never_a_part_number(self):
        fields = self.accepted_fields([
            ["Part Code", "Manufacturer", "Supplier", "Qty"],
            ["LM358DR", "Texas Instruments", "Mouser", "2"],
            ["STM32F103C8T6", "STMicroelectronics", "Digi-Key", "1"],
            ["RC0402FR-0710KL", "Yageo", "Mouser", "4"]])
        self.assertEqual(fields["Supplier"], "distributor")
        self.assertEqual(fields["Manufacturer"], "manufacturer")
        self.assertNotEqual(fields["Part Code"], "distributor_pn")

    def test_an_exact_alias_wins_over_header_words(self):
        fields = self.accepted_fields([
            ["Mfr P/N", "Manufacturer Part Number", "Manufacturer"],
            ["LM358DT", "LM358DR", "Texas Instruments"],
            ["STM32F103CBT6", "STM32F103C8T6", "STMicroelectronics"],
            ["RC0402FR-071KL", "RC0402FR-0710KL", "Yageo"]])
        self.assertEqual(fields["Manufacturer Part Number"], "part_identifier")
        self.assertNotEqual(fields["Mfr P/N"], "part_identifier")


class ContentVerifiedColumnTests(BomFileTests):
    def test_unnamed_column_of_known_manufacturers_lets_lines_resolve(self):
        identities = self.identities([
            ["MPN", "", "Qty"],
            ["LM358DR", "Texas Instruments", "2"],
            ["STM32F103C8T6", "STMicroelectronics", "1"],
            ["GRM155R71C104KA88D", "Murata", "10"],
            ["RC0402FR-0710KL", "Yageo", "4"],
        ])
        self.assertEqual([i["value"]["state"] for i in identities], ["resolved"] * 4)
        self.assertEqual(identities[1]["value"]["selected"],
                         {"kind": "mpn", "value": "STM32F103C8T6", "namespace": "STMicroelectronics"})

    def test_column_with_odd_header_and_known_manufacturers_is_the_manufacturer(self):
        fields = self.accepted_fields([
            ["Manuf.", "MPN", "Qty"],
            ["Texas Instruments", "LM358DR", "2"], ["STMicroelectronics", "STM32F103C8T6", "1"],
            ["Murata", "GRM155R71C104KA88D", "10"], ["Yageo", "RC0402FR-0710KL", "4"]])
        self.assertEqual(fields["Manuf."], "manufacturer")

    def test_unnamed_column_of_prefix_rule_part_numbers_is_the_part_number(self):
        fields = self.accepted_fields([
            ["Ref", "Stuff", "Qty"],
            ["U1", "STM32F103C8T6", "1"], ["C1", "GRM155R71C104KA88D", "10"],
            ["R1", "RC0402FR-0710KL", "4"], ["U2", "ATMEGA328P-AU", "1"]])
        self.assertEqual(fields["Stuff"], "part_identifier")

    def test_supplier_column_with_manufacturer_like_values_stays_a_distributor(self):
        for header in ("Supplier", "Supplier Co."):
            with self.subTest(header=header):
                fields = self.accepted_fields([
                    ["MPN", header, "Qty"],
                    ["LM358DR", "Texas Instruments", "2"], ["STM32F103C8T6", "STMicroelectronics", "1"],
                    ["GRM155R71C104KA88D", "Murata", "10"], ["RC0402FR-0710KL", "Yageo", "4"]])
                self.assertNotEqual(fields[header], "manufacturer")

    def test_a_field_taken_by_a_header_matched_column_is_not_replaced(self):
        fields = self.accepted_fields([
            ["Manufacturer", "Second Maker", "MPN"],
            ["Texas Instruments", "STMicroelectronics", "LM358DR"],
            ["STMicroelectronics", "Texas Instruments", "STM32F103C8T6"],
            ["Murata", "Yageo", "GRM155R71C104KA88D"]])
        self.assertEqual(fields["Manufacturer"], "manufacturer")
        self.assertNotEqual(fields["Second Maker"], "manufacturer")


def mpn(value, namespace):
    return {"kind": "mpn", "value": value, "namespace": namespace}


class ApprovedAlternateColumnTests(BomFileTests):
    def test_second_numbered_pair_becomes_an_approved_alternate(self):
        [identity] = self.identities([
            ["MPN 1", "Mfr 1", "MPN 2", "Mfr 2", "Qty"],
            ["LM358DR", "Texas Instruments", "LM358DT", "STMicroelectronics", "2"],
        ])
        result = identity["value"]
        self.assertEqual((result["state"], result["selected"]), ("resolved", mpn("LM358DR", "Texas Instruments")))
        self.assertEqual(result["approved_alternates"], [mpn("LM358DT", "STMicroelectronics")])

    def test_alternate_pairs_with_the_manufacturer_of_the_same_number(self):
        [identity] = self.identities([
            ["MPN 1", "MPN 2", "Manufacturer 1", "Manufacturer 2"],
            ["LM358DR", "LM358DT", "Texas Instruments", "STMicroelectronics"],
        ])
        self.assertEqual(identity["value"]["selected"], mpn("LM358DR", "Texas Instruments"))
        self.assertEqual(identity["value"]["approved_alternates"], [mpn("LM358DT", "STMicroelectronics")])

    def test_unnumbered_alternate_pairs_with_the_nearest_manufacturer_before_it(self):
        [identity] = self.identities([
            ["Manufacturer", "MPN", "Manufacturer", "MPN", "Qty"],
            ["Texas Instruments", "LM358DR", "STMicroelectronics", "LM358DT", "2"],
        ])
        self.assertEqual(identity["value"]["selected"], mpn("LM358DR", "Texas Instruments"))
        self.assertEqual(identity["value"]["approved_alternates"], [mpn("LM358DT", "STMicroelectronics")])

    def test_alternates_change_neither_state_selection_nor_lookup_subject(self):
        from bom_scaffold.bom.ingestion import lookup_subject
        rows = [["MPN", "Manufacturer", "Alt MPN", "Alt Manufacturer"],
                ["LM358DR", "Texas Instruments", "LM358DT", "STMicroelectronics"],
                ["STM32F103C8T6", "", "GD32F103C8T6", "GigaDevice"],
                ["10k", "", "RC0402FR-0710KL", "Yageo"]]
        with_alternates = self.identities(rows)
        without = self.identities([row[:2] for row in rows])
        for a, b in zip(with_alternates, without):
            self.assertEqual((a["value"]["state"], a["value"]["selected"]), (b["value"]["state"], b["value"]["selected"]))
            self.assertEqual(lookup_subject(a), lookup_subject(b))
        self.assertEqual(lookup_subject(with_alternates[1]), mpn("STM32F103C8T6", None))
        self.assertEqual([len(i["value"].get("approved_alternates", [])) for i in with_alternates], [1, 1, 1])
        self.assertNotIn("approved_alternates", without[0]["value"])

    def test_content_verified_column_on_a_taken_field_is_not_an_alternate(self):
        fields = self.accepted_fields([
            ["MPN", "Manufacturer", "Col X", "Alt MPN"],
            ["LM358DR", "Texas Instruments", "Murata", "LM358DT"],
            ["STM32F103C8T6", "STMicroelectronics", "Yageo", "STM32F103CBT6"],
            ["GRM155R71C104KA88D", "Murata", "TDK", "GRM155R71C104KA01D"]])
        self.assertIsNone(fields["Col X"])
        self.assertEqual(fields["Alt MPN"], "alternate_part_identifier")


class SeveralPartNumbersInOneCellTests(BomFileTests):
    def identity(self, cell, manufacturer="Texas Instruments"):
        [identity] = self.identities([["MPN", "Manufacturer"], [cell, manufacturer]])
        return identity

    def test_slash_separated_cell_gives_primary_and_alternate_shown_in_the_report(self):
        from bom_scaffold.reporting import render_report
        from tests.test_reporting import _part, _run
        identity = self.identity("LM358DR / LM358DT")
        result = identity["value"]
        self.assertEqual((result["state"], result["selected"]), ("resolved", mpn("LM358DR", "Texas Instruments")))
        self.assertEqual(result["approved_alternates"], [mpn("LM358DT", "Texas Instruments")])
        self.assertIn("alternates_in_cell", issue_codes(identity))
        part = _part(with_candidate=False)
        part["identity"] = identity
        report = render_report(_run([part]), "markdown")["value"]
        self.assertIn("Approved alternates in BOM: LM358DT (Texas Instruments)", report)

    def test_comma_and_space_separated_cell_splits(self):
        identity = self.identity("GRM155R61H104KE19D, CL05B104KO5NNNC", manufacturer="")
        result = identity["value"]
        self.assertEqual(result["candidates"], [mpn("GRM155R61H104KE19D", None)])
        self.assertEqual(result["approved_alternates"], [mpn("CL05B104KO5NNNC", None)])
        self.assertIn("alternates_in_cell", issue_codes(identity))

    def test_comma_inside_a_part_number_and_values_do_not_split(self):
        pmeg = self.identity("PMEG2005CT,215", manufacturer="NXP")
        self.assertEqual(pmeg["value"]["selected"], mpn("PMEG2005CT,215", "NXP Semiconductors"))
        value = self.identity("10k / 1%", manufacturer="")
        for identity in (pmeg, value):
            self.assertNotIn("approved_alternates", identity["value"])
            self.assertNotIn("alternates_in_cell", issue_codes(identity))
        self.assertEqual(value["value"]["state"], "unresolved")

    def test_slash_without_spaces_belongs_to_the_part_number(self):
        # Real MPNs from the corpora: Kingbright, Littelfuse and Bourns ordering codes.
        for cell in ("APTD1608SECK/J4-PF", "1206L035/16YR", "CR0805-J/-000ELF"):
            with self.subTest(cell=cell):
                identity = self.identity(cell, manufacturer="Bourns")
                self.assertEqual(identity["value"]["selected"]["value"], cell)
                self.assertNotIn("approved_alternates", identity["value"])

    def test_repeated_part_numbers_in_a_cell_are_listed_once(self):
        identity = self.identity("LM358DR; LM358DT; LM358DT; LM358DR")
        self.assertEqual(identity["value"]["approved_alternates"], [mpn("LM358DT", "Texas Instruments")])


class PartNumberFromDescriptionTests(BomFileTests):
    def assertExtracted(self, identity, value):
        from bom_scaffold.bom.ingestion import lookup_subject
        result = identity["value"]
        self.assertEqual((result["state"], result["selected"]), ("ambiguous", None), result["explanation"])
        self.assertEqual([c["value"] for c in result["candidates"]], [value])
        self.assertIn("identifier_from_description", issue_codes(identity))
        self.assertEqual(lookup_subject(identity), mpn(value, None))

    def test_part_number_in_the_description_of_a_file_without_a_part_number_column(self):
        [identity] = self.identities([["Description", "Qty"], ["IC MCU STM32F103C8T6 LQFP48", "1"]])
        self.assertExtracted(identity, "STM32F103C8T6")

    def test_part_number_column_with_an_empty_or_value_only_cell(self):
        identities = self.identities([
            ["MPN", "Description", "Value", "Qty"],
            ["", "IC MCU STM32F103C8T6 LQFP48", "", "1"],
            ["10k", "IC MCU STM32F103C8T6 LQFP48", "", "1"],
            ["", "Microcontroller", "STM32F103C8T6", "1"],
            ["LM358DR", "Op amp", "", "1"],
        ])
        for identity in identities[:3]:
            self.assertExtracted(identity, "STM32F103C8T6")
        self.assertNotIn("identifier_from_description", issue_codes(identities[3]))

    def test_values_packages_and_designators_are_not_part_numbers(self):
        for description in ("RES 10K 1% 0402", "CAP CER 100NF 50V X7R 0603 C12", "Header 2.54mm 1x6 SOT-23",
                            # Real descriptions from the public corpus:
                            "Micro-JST 7PIN 2mm", "Header, 12-Pin", "MICRO USB B, RECEPTACLE, SMT, RA, 5WAY",
                            'CONN HEADER .05" 10POS DUAL T/H', "RES,1M,+/-1%,1/16W,SMD0402",
                            "24MHz crystal, SMD, 5x3.2mm", "DRIVER, MOSFET, HALF BRIDGE, WSON-8, 1A",
                            "Rectifier Diode, Single, 40 V, 1 A, SOD-123FL, 2, 550 mV", "MOSFET N-CH 30V 13A SO8FL",
                            "MOTOR DRIVER, 3PH, 56HTSSOP", "Crystal 8MHz Surface Mount 4-SMD", "CONN_01X02",
                            "160k+560k in parallel"):
            with self.subTest(description=description):
                [identity] = self.identities([["MPN", "Description"], ["", description]])
                self.assertEqual((identity["value"]["state"], identity["value"]["candidates"]), ("unresolved", []))
                self.assertNotIn("identifier_from_description", issue_codes(identity))

    def test_two_part_number_tokens_give_no_candidate_and_say_why(self):
        [identity] = self.identities([["MPN", "Description"], ["", "Op amp LM358DR or TLV9002IDR"]])
        result = identity["value"]
        self.assertEqual((result["state"], result["candidates"]), ("unresolved", []))
        self.assertIn("LM358DR", result["explanation"])
        self.assertIn("TLV9002IDR", result["explanation"])

    def test_notes_are_never_read(self):
        [identity] = self.identities([["MPN", "Notes", "Qty"], ["", "replaces STM32F103C8T6", "1"]])
        self.assertEqual((identity["value"]["state"], identity["value"]["candidates"]), ("unresolved", []))


def lookup_naming(mpn_value, *manufacturers):
    from tests.support import evidence_record
    records = [evidence_record(f"ev-{i}", "mpn", mpn_value, name) for i, name in enumerate(manufacturers, 1)]
    return {"status": "complete", "value": records, "issues": [], "evidence": []}


class ManufacturerHintTieBreakTests(BomFileTests):
    def confirm(self, rows, *manufacturers, with_line=True):
        from bom_scaffold.bom.ingestion import confirm_manufacturer, lookup_subject
        [line] = self.ingest(rows)
        identity = prepare_identity(line, [])
        subject = lookup_subject(identity)
        self.assertEqual(subject["namespace"], None)
        found = lookup_naming(subject["value"], *manufacturers)
        return confirm_manufacturer(identity, found, line) if with_line else confirm_manufacturer(identity, found)

    def test_manufacturer_named_in_the_description_breaks_the_tie(self):
        confirmed = self.confirm([["Description", "Qty"], ["MCU STM32F103C8T6 STMicroelectronics", "1"]],
                                 "STMicroelectronics International NV", "Generic Clone Co")
        result = confirmed["value"]
        self.assertEqual((result["state"], result["selected"]), ("resolved", mpn("STM32F103C8T6", "STMicroelectronics")))
        self.assertIn("manufacturer_from_lookup", issue_codes(confirmed))
        self.assertNotIn("manufacturer_conflict", issue_codes(confirmed))

    def test_prefix_rule_hint_breaks_the_tie(self):
        confirmed = self.confirm([["MPN", "Qty"], ["STM32F103C8T6", "1"]],
                                 "Generic Clone Co", "STMicroelectronics", with_line=False)
        result = confirmed["value"]
        self.assertEqual((result["state"], result["selected"]), ("resolved", mpn("STM32F103C8T6", "STMicroelectronics")))
        self.assertIn("manufacturer_from_lookup", issue_codes(confirmed))

    def test_a_manufacturer_the_bom_states_is_never_replaced_by_the_lookup(self):
        rows = [["Manufacturer", "Description", "Qty"], ["STMicroelectronics", "IC MCU STM32F103C8T6 LQFP48", "1"]]
        confirmed = self.confirm(rows, "GigaDevice")
        self.assertEqual((confirmed["value"]["state"], confirmed["value"]["selected"]), ("ambiguous", None))
        self.assertIn("manufacturer_conflict", issue_codes(confirmed))
        agreed = self.confirm(rows, "STMicroelectronics", "GigaDevice")
        self.assertEqual(agreed["value"]["selected"], mpn("STM32F103C8T6", "STMicroelectronics"))
        self.assertNotIn("manufacturer_from_lookup", issue_codes(agreed))

    def test_hint_matching_two_or_no_reported_manufacturers_keeps_the_conflict(self):
        cases = [
            ([["MPN", "Description"], ["LM358DR", "Op amp, Texas Instruments or STMicroelectronics"]],
             ("Texas Instruments", "STMicroelectronics", "onsemi")),
            # NE555DR has no prefix rule, and Murata is not among the reported manufacturers.
            ([["MPN", "Description"], ["NE555DR", "Timer by Murata"]], ("Texas Instruments", "onsemi")),
        ]
        for rows, manufacturers in cases:
            with self.subTest(manufacturers=manufacturers):
                confirmed = self.confirm(rows, *manufacturers)
                self.assertEqual((confirmed["value"]["state"], confirmed["value"]["selected"]), ("ambiguous", None))
                self.assertIn("manufacturer_conflict", issue_codes(confirmed))


if __name__ == "__main__":
    unittest.main()
