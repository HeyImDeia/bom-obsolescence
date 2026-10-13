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


class PartNumberFromUrlTests(BomFileTests):
    """A purchasing BOM keeps the part number in a Digi-Key product link (spec D11)."""

    NEW_URL = ("https://www.digikey.com/en/products/detail/on-semiconductor/1N5817RLG/"
               "1N5817RLGOSCT-ND/807254")
    OLD_URL = ("https://www.digikey.com/product-detail/en/on-semiconductor/1N5817RLG/"
               "1N5817RLGOSCT-ND/807254")

    def identity(self, url):
        [identity] = self.identities([["Source URL", "Qty"], [url, "1"]])
        return identity

    def test_the_source_url_column_is_its_own_role_and_alternates_are_left_unroled(self):
        fields = self.accepted_fields([
            ["Source URL", "Alternate Source URL", "Qty"],
            [self.NEW_URL, "https://www.digikey.com/en/products/detail/yageo/RC0402FR-0710KL/1", "1"],
            [self.OLD_URL, "https://www.digikey.com/en/products/detail/murata/GRM155/2", "2"],
            ["https://www.digikey.com/en/products/detail/onsemi/1N4148/3", "", "3"]])
        self.assertEqual(fields["Source URL"], "part_url")
        self.assertIsNone(fields["Alternate Source URL"])

    def test_a_part_number_in_either_products_detail_form(self):
        from bom_scaffold.bom.ingestion import lookup_subject
        for url in (self.NEW_URL, self.OLD_URL):
            with self.subTest(url=url):
                identity = self.identity(url)
                result = identity["value"]
                self.assertEqual((result["state"], result["selected"]), ("ambiguous", None), result["explanation"])
                self.assertEqual([c["value"] for c in result["candidates"]], ["1N5817RLG"])
                self.assertIn("identifier_from_url", issue_codes(identity))
                self.assertEqual(lookup_subject(identity), mpn("1N5817RLG", None))

    def test_a_digikey_number_in_the_url_is_a_distributor_never_a_candidate(self):
        from bom_scaffold.bom.ingestion import lookup_subject
        identity = self.identity(
            "https://www.digikey.com/en/products/detail/essentra-components/S1012E-20-ND/12345")
        result = identity["value"]
        self.assertEqual((result["state"], result["candidates"]), ("unresolved", []))
        self.assertEqual(result["observed"][-1],
                         {"kind": "distributor", "value": "S1012E-20-ND", "namespace": "Digi-Key"})
        self.assertNotIn("identifier_from_url", issue_codes(identity))
        self.assertIsNone(lookup_subject(identity))

    def test_marketplace_mouser_and_lcsc_urls_are_left_alone(self):
        for url in ("https://www.amazon.com/dp/B08XYZ1234",
                    "https://www.adafruit.com/product/1234",
                    "https://www.mouser.com/ProductDetail/Texas-Instruments/LM358DR?qs=abc",
                    "https://www.lcsc.com/product-detail/C1234.html"):
            with self.subTest(url=url):
                identity = self.identity(url)
                self.assertEqual((identity["value"]["state"], identity["value"]["candidates"]), ("unresolved", []))
                self.assertNotIn("identifier_from_url", issue_codes(identity))

    def test_the_part_number_cell_outranks_the_url(self):
        [identity] = self.identities([
            ["MPN", "Source URL"], ["LM358DR", self.NEW_URL]])
        self.assertEqual([c["value"] for c in identity["value"]["candidates"]], ["LM358DR"])
        self.assertNotIn("identifier_from_url", issue_codes(identity))

    def test_the_url_outranks_a_description_cell_and_description_column_text(self):
        [cell_loses] = self.identities([
            ["MPN", "Source URL", "Qty"],
            ["1N5817 diode", "https://www.digikey.com/en/products/detail/on-semiconductor/1N4148/1N4148FS-ND/1", "1"]])
        self.assertEqual([c["value"] for c in cell_loses["value"]["candidates"]], ["1N4148"])
        self.assertIn("identifier_from_url", issue_codes(cell_loses))
        self.assertNotIn("identifier_from_description", issue_codes(cell_loses))

        url_row = ["https://www.digikey.com/en/products/detail/on-semiconductor/1N4148/1N4148FS-ND/1", "1"]
        [column_loses] = self.identities([["Description", "Source URL", "Qty"], ["Rectifier diode 1N5817", *url_row]])
        self.assertEqual([c["value"] for c in column_loses["value"]["candidates"]], ["1N4148"])
        self.assertNotIn("identifier_from_description", issue_codes(column_loses))
        # Without the link the text path is what would have been used.
        [text_wins] = self.identities([["Description", "Qty"], ["Rectifier diode 1N5817", "1"]])
        self.assertIn("identifier_from_description", issue_codes(text_wins))

    def test_a_url_identifier_is_a_subject_only_while_the_manufacturer_is_the_other_doubt(self):
        from bom_scaffold.bom.ingestion import lookup_subject
        [only_manufacturer] = self.identities([["Source URL", "Qty"], [self.NEW_URL, "1"]])
        self.assertEqual(lookup_subject(only_manufacturer), mpn("1N5817RLG", None))
        # A value under no header adds a doubt a lookup cannot settle.
        [other_doubt] = self.identities([["Source URL", "Qty"], [self.NEW_URL, "1", "shifted"]])
        self.assertIn("cells_without_header", issue_codes(other_doubt))
        self.assertIsNone(lookup_subject(other_doubt))


    def test_a_cell_repeating_the_distributor_number_is_not_blamed_when_the_url_names_the_mpn(self):
        # The part-number cell repeats a Mouser number; the URL names the real MPN.
        [identity] = self.identities([
            ["MPN", "Supplier Part Number", "Source URL", "Qty"],
            ["710-1N5817RLG", "710-1N5817RLG",
             "https://www.digikey.com/en/products/detail/on-semiconductor/1N5817RLG/807254", "1"]])
        self.assertEqual([c["value"] for c in identity["value"]["candidates"]], ["1N5817RLG"])
        self.assertIn("identifier_from_url", issue_codes(identity))
        self.assertNotIn("identifier_is_distributor_number", issue_codes(identity))


class PartNumberInTheIdentifierCellTests(BomFileTests):
    """A cell that reads as a description is searched for the part number itself."""

    def test_a_part_number_in_the_identifier_cell_that_reads_as_a_description(self):
        from bom_scaffold.bom.ingestion import lookup_subject
        [identity] = self.identities([["Item", "Qty"], ["1N5817 diode", "1"]])
        result = identity["value"]
        self.assertEqual((result["state"], result["selected"]), ("ambiguous", None), result["explanation"])
        self.assertEqual([c["value"] for c in result["candidates"]], ["1N5817"])
        self.assertIn("identifier_from_description", issue_codes(identity))
        self.assertIn("part-number cell", result["explanation"])
        self.assertEqual(lookup_subject(identity), mpn("1N5817", None))

    def test_values_standards_and_footprint_text_in_the_cell_give_no_candidate(self):
        # Fastener standards (DIN, ISO) are part-number-shaped but name no part.
        for cell in ("M3x8 screw DIN912", "ISO4762 Screw M3x16", "100nF capacitor", "RES 10K 1% 0402"):
            with self.subTest(cell=cell):
                [identity] = self.identities([["Item", "Qty"], [cell, "1"]])
                self.assertEqual(
                    (identity["value"]["state"], identity["value"]["candidates"]),
                    ("unresolved", []), identity["value"]["explanation"])


class CapacityAndThreadSizeTokenTests(BomFileTests):
    """Part-number-shaped tokens that name a capacity or a screw size, not a part."""

    def assertNoCandidate(self, cell, header):
        [identity] = self.identities([[header, "Qty"], [cell, "1"]])
        self.assertEqual(
            (identity["value"]["state"], identity["value"]["candidates"]),
            ("unresolved", []), identity["value"]["explanation"])

    def test_rejected_in_the_identifier_cell_and_in_a_description(self):
        for cell in ("16GB micro SD Card with cubesatsim image",
                     "M2.5 23+6mm standoff",
                     "M2.5 6+6mm standoff",
                     "M2.5 screws",
                     "Tenergy AA 2800mAh NiMH Rechargeable Battery 4 pack",
                     "FLASH 256KB SPI 8-SOP",
                     "FLASH - NOR Memory IC 16Mb (2M x 8) SPI 104MHz 8-SOP"):
            with self.subTest(cell=cell):
                for header in ("Item", "Description"):
                    self.assertNoCandidate(cell, header)

    def test_a_thread_size_shaped_part_number_from_the_corpus_is_kept(self):
        # ST M24128 EEPROM (limesdr mini/usb): 'M' plus digits is not a screw size.
        [identity] = self.identities([["MPN", "Manufacturer"], ["M24128", "STMicroelectronics"]])
        self.assertEqual(identity["value"]["selected"], mpn("M24128", "STMicroelectronics"))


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
