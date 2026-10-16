import tempfile
import unittest
from pathlib import Path

from bom_scaffold.bom.ingestion import confirm_manufacturer, ingest_bom, lookup_subject, prepare_identity
from bom_scaffold.bom.identity_rules import VERIFIED_JOIN_SOURCES
from tests.support import RAW, accepted, build_workbook, by_line_id, evidence_record, issue_codes, make_line, maybe

try:
    import openpyxl
except ImportError:
    openpyxl = None

HEADERS = ["Part Number", "Manufacturer", "Qty", "Description", "Value", "Package", "Supplier", "Supplier PN"]
ROLES = [accepted("part_identifier"), accepted("manufacturer"), accepted("quantity"), accepted("description"),
         accepted("value"), accepted("package"), accepted("distributor"), accepted("distributor_pn")]
NAMES = ["part", "manufacturer", "qty", "description", "value", "package", "supplier", "sku"]


def line_with(**cells):
    return make_line(HEADERS, [cells.get(name, "") for name in NAMES], ROLES)


def identify(line, evidence=None):
    return prepare_identity(line, evidence or [])


class IdentityAssertions(unittest.TestCase):
    def assertState(self, outcome, state, code=None):
        self.assertEqual(outcome["status"], "complete", outcome["issues"])
        result = outcome["value"]
        self.assertEqual(result["state"], state, result["explanation"])
        if state != "resolved":
            self.assertIsNone(result["selected"])
        if code is not None:
            self.assertIn(code, issue_codes(outcome), result["explanation"])
        return result


class LineValidationTests(IdentityAssertions):
    def test_malformed_lines_fail_with_an_input_issue(self):
        bad_lines = [
            "not a line",
            make_line(["Part Number"], ["LM358DR", "extra"], [accepted("part_identifier"), None]),
            make_line(["Part Number"], ["LM358DR"], [accepted("part_identifier", confidence=0.5)]),
            {**make_line(["Part Number"], ["LM358DR"]), "line_id": ""},
        ]
        for line in bad_lines:
            with self.subTest(line=line):
                outcome = identify(line)
                self.assertEqual(outcome["status"], "failed")
                self.assertIsNone(outcome["value"])
                self.assertEqual(issue_codes(outcome), ["malformed_bom_line"])

    def test_line_without_roles_or_headers_fails(self):
        line = make_line([], ["LM358DR"])
        del line["headers"]
        outcome = identify(line)
        self.assertEqual((outcome["status"], issue_codes(outcome)), ("failed", ["no_column_information"]))

    def test_line_without_roles_uses_header_aliases_and_is_partial(self):
        outcome = identify(make_line(["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"]))
        self.assertEqual(outcome["status"], "partial")
        self.assertIn("column_roles_missing", issue_codes(outcome))
        self.assertEqual(outcome["value"]["selected"], {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"})


class ManufacturerPartNumberTests(IdentityAssertions):
    def test_resolved_with_observed_manufacturer(self):
        outcome = identify(line_with(part="GRM155R61H104KE19D", manufacturer="Murata Electronics North America", qty="10"))
        result = self.assertState(outcome, "resolved")
        self.assertEqual(result["selected"], {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": "Murata"})
        self.assertEqual(result["candidates"], [result["selected"]])
        self.assertEqual(result["observed"][0],
                         {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": "Murata Electronics North America"})
        self.assertIn('written as "Murata"', result["explanation"])

    def test_observed_value_is_raw_and_candidate_is_normalized_without_losing_suffixes(self):
        result = self.assertState(identify(line_with(part=" lm358drg4 ", manufacturer="Texas Instruments")), "resolved")
        self.assertEqual(result["observed"][0]["value"], "lm358drg4")
        self.assertEqual(result["selected"]["value"], "LM358DRG4")

    def test_no_manufacturer_is_ambiguous_with_prefix_hint_only_in_explanation(self):
        result = self.assertState(identify(line_with(part="GRM155R61H104KE19D")), "ambiguous", "manufacturer_not_observed")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": None}])
        self.assertIn("Hint only", result["explanation"])
        self.assertIn("Murata", result["explanation"])

    def test_generic_and_multiple_manufacturers_are_not_observed(self):
        self.assertState(identify(line_with(part="BAT54", manufacturer="Generic")), "ambiguous", "manufacturer_not_observed")
        self.assertState(identify(line_with(part="BAT54", manufacturer="Nexperia; onsemi")), "ambiguous",
                         "multiple_manufacturers")

    def test_inner_spaces_are_never_resolved(self):
        result = self.assertState(identify(line_with(part="MIC5332-SSYMT TR", manufacturer="Micrel Inc")),
                                  "ambiguous", "identifier_whitespace_removed")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "MIC5332-SSYMTTR", "namespace": "Microchip"}])
        self.assertEqual(result["observed"][0]["value"], "MIC5332-SSYMT TR")

    def test_bracket_text_is_kept_in_the_candidate(self):
        result = self.assertState(identify(line_with(part="MT3608(SOT23-6)")), "ambiguous")
        self.assertEqual(result["candidates"][0]["value"], "MT3608(SOT23-6)")
        self.assertIn("brackets", result["explanation"])

    def test_bracket_notes_do_not_hide_the_part_number(self):
        result = self.assertState(identify(line_with(part="SWPA4018S1R5NT(1.5uH/3.35A/DCR<0.1R/CD43)")),
                                  "ambiguous", "manufacturer_not_observed")
        self.assertEqual(result["candidates"][0]["value"], "SWPA4018S1R5NT(1.5UH/3.35A/DCR<0.1R/CD43)")
        self.assertState(identify(line_with(part="KSZ9031RNXCC(QFN48_1DRILL(PADPITCH-0.5MM))")), "ambiguous")
        self.assertState(identify(line_with(part="MT41K256M16HA-125IT:E(DDR3L-1600_11-11-11)")), "ambiguous")
        self.assertState(identify(line_with(part="AMS1117-1.2 (INDUSTRIAL)", manufacturer="AMS")),
                         "ambiguous", "identifier_whitespace_removed")

    def test_numbers(self):
        self.assertState(identify(line_with(part="742792664")), "ambiguous", "manufacturer_not_observed")
        result = self.assertState(identify(line_with(part="5015", manufacturer="Keystone Electronics")), "resolved")
        self.assertEqual(result["selected"], {"kind": "mpn", "value": "5015", "namespace": "Keystone"})
        self.assertState(identify(line_with(part="60")), "unresolved", "value_only")
        result = self.assertState(identify(line_with(part="5-146135-4", manufacturer="TE Connectivity")), "resolved")
        self.assertEqual(result["selected"]["value"], "5-146135-4")

    def test_value_column_is_read_only_when_no_part_number_column(self):
        line = make_line(["Designator", "Qty", "Value"], ["U1", "1", "MT3608(SOT23-6)"],
                         [accepted("reference_designators"), accepted("quantity"), accepted("value")])
        result = self.assertState(identify(line), "ambiguous", "identifier_from_value_column")
        self.assertEqual(result["candidates"][0]["value"], "MT3608(SOT23-6)")

    def test_cells_under_no_header_block_resolution(self):
        line = make_line(["Part Number", "Manufacturer", None], ["LM358DR", "Texas Instruments", "extra"],
                         [accepted("part_identifier"), accepted("manufacturer"), None])
        self.assertState(identify(line), "ambiguous", "cells_without_header")


class DistributorTests(IdentityAssertions):
    def test_mouser_number_for_another_part_is_flagged_but_mpn_kept(self):
        outcome = identify(line_with(part="GRM1555C1HR50CZ01D", manufacturer="Murata", supplier="Mouser", sku="81-GRM36C0R5C50"))
        result = self.assertState(outcome, "resolved", "distributor_pn_mismatch")
        self.assertEqual(result["observed"][1], {"kind": "distributor", "value": "81-GRM36C0R5C50", "namespace": "Mouser"})

    def test_matching_mouser_digikey_and_rs_numbers_are_not_flagged(self):
        for sku in ("595-OPA1678IDR", "445-7438-1-ND", "123-4567", "C25744"):
            with self.subTest(sku=sku):
                outcome = identify(line_with(part="OPA1678IDR", manufacturer="Texas Instruments", sku=sku))
                self.assertNotIn("distributor_pn_mismatch", issue_codes(outcome))

    def test_digikey_number_is_not_labelled_mouser(self):
        result = self.assertState(identify(line_with(part="C1608X6S1C225K080AC", manufacturer="TDK", sku="445-7438-1-ND")), "resolved")
        self.assertIn("Digi-Key numbering", result["explanation"])
        self.assertIsNone(result["observed"][1]["namespace"])

    def test_distributor_number_alone_is_a_candidate_not_an_identity(self):
        # Mouser's numbering states the part number it carries (DistributorNumberTests);
        # the number itself is still listed as a distributor identity, never selected.
        outcome = identify(line_with(sku="595-OPA1678IDR"))
        result = self.assertState(outcome, "ambiguous", "identifier_from_distributor_number")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "OPA1678IDR", "namespace": None}])
        self.assertEqual(result["observed"], [{"kind": "distributor", "value": "595-OPA1678IDR", "namespace": None}])
        self.assertEqual(lookup_subject(outcome), {"kind": "mpn", "value": "OPA1678IDR", "namespace": None})

    def test_part_number_cell_repeating_the_distributor_number(self):
        # The Mouser number states the part number it carries (see
        # DistributorNumberTests), so this is a candidate now, not a dead end; it is
        # still never selected, and the row is listed once as a distributor identity.
        outcome = identify(line_with(part="81-GCM1555C1H180FA6J", supplier="Mouser", sku="81-GCM1555C1H180FA6J"))
        result = self.assertState(outcome, "ambiguous", "identifier_from_distributor_number")
        self.assertEqual(result["candidates"],
                         [{"kind": "mpn", "value": "GCM1555C1H180FA6J", "namespace": None}])
        self.assertEqual(result["observed"], [{"kind": "distributor", "value": "81-GCM1555C1H180FA6J", "namespace": "Mouser"}])
        self.assertIn('"GCM1555C1H180FA6J"', result["explanation"])
        self.assertNotIn("distributor_pn_mismatch", issue_codes(outcome))

    def test_repeated_distributor_number_with_a_manufacturer_is_not_selected(self):
        outcome = identify(line_with(part="301-330-RC", manufacturer="Xicon", supplier="Mouser", sku="301-330-RC"))
        result = self.assertState(outcome, "ambiguous", "identifier_is_distributor_number")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "301-330-RC", "namespace": "Xicon"}])
        self.assertNotIn("distributor_pn_mismatch", issue_codes(outcome))

    def test_distributor_named_by_header(self):
        line = make_line(["Qty", "Ref Mouser"], ["1", "667-ERJ-2RKF1001X"], [accepted("quantity"), accepted("distributor_pn")])
        result = self.assertState(identify(line), "ambiguous", "identifier_from_distributor_number")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "ERJ-2RKF1001X", "namespace": None}])
        self.assertEqual(result["observed"][0]["namespace"], "Mouser")


class NonPartTests(IdentityAssertions):
    def test_not_populated_markers(self):
        for text in ("DNP", "NA", "N/A", "NA(10k)", "n.a(0R)", "10k DNP", "Do not populate"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "unsupported", "not_populated")
        self.assertState(identify(line_with(qty="DNP")), "unsupported", "not_populated")
        self.assertState(identify(line_with(part="RC0402FR-0710KL", manufacturer="Yageo", value="DNP")), "unsupported", "not_populated")

    def test_populate_flag_column(self):
        def flagged(header, cell):
            line = make_line(["Part Number", "Manufacturer", header], ["LM358DR", "Texas Instruments", cell],
                             [accepted("part_identifier"), accepted("manufacturer"), accepted("populate_flag")])
            return identify(line)["value"]["state"]
        self.assertEqual(flagged("DNP", "x"), "unsupported")
        self.assertEqual(flagged("Fitted", "No"), "unsupported")
        self.assertEqual(flagged("Fitted", "Yes"), "resolved")

    def test_placeholders(self):
        for text in ("Val**", "TBD", "???"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "unsupported", "placeholder_identifier")

    def test_document_rows(self):
        self.assertState(identify(line_with(part="BOM REVISION", qty="Name", manufacturer="PART NUMBER (3DR ERP)")),
                         "unsupported", "document_row")
        self.assertState(identify(line_with(part="60", qty="Juan V.", manufacturer="Total parts =")),
                         "unsupported", "document_row")
        self.assertState(identify(line_with(part="Thread locker", qty="A/R")), "unresolved", "description_only")

    def test_make_parts(self):
        def line(procurement):
            return make_line(["Part", "Qty", "Make/Buy"], ["front-left-leg", "1", procurement],
                             [accepted("part_identifier"), accepted("quantity"), accepted("procurement_type")])
        self.assertState(identify(line("Make")), "unsupported", "make_part")
        self.assertState(identify(line("Buy")), "unresolved", "description_only")

    def test_board_features(self):
        for text in ("TESTPAD", "Fiducial", "FID1", "Mounting_hole_3.3mm", "CE_Sign", "PCB_WIFI_ANT",
                     "Opened(2-3);Closed(1-2)", "HN1x2(Opened)", "Solder jumper"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "unsupported", "board_feature")

    def test_footprint_only_marks_non_part_numbers_as_features(self):
        self.assertState(identify(line_with(part="0R", package="SJ_2_SMALL")), "unsupported", "board_feature")
        self.assertState(identify(line_with(part="STM32F405RGT6", package="SJ_TEST")), "ambiguous")


class EdaSymbolNameTests(IdentityAssertions):
    """A value an EDA export writes where a part number would be ('Device', 'Designation').

    The same column also holds real part numbers, so the value is judged, not the
    column: an Eagle library name, a category path, or an uncorroborated underscore
    name is not a part number, and everything else still is.
    """

    def test_eagle_library_names_are_not_part_numbers(self):
        for text in ("R-EU_R0402_TI", "R-EU_R0402_TI_0R", "C-EUC0603_DWS",
                     "L-USL0402_TI", "C-EUC1206_5MILS_WS_ISO"):
            with self.subTest(text=text):
                result = self.assertState(identify(line_with(part=text, qty="1")),
                                          "unresolved", "eda_symbol_name")
                self.assertEqual(result["observed"][0]["value"], text)

    def test_category_paths_are_not_part_numbers(self):
        for text in ("LED/RED/0603", "LED/GREEN/0603", "LED/YELLOW/0603"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")),
                                 "unresolved", "eda_symbol_name")

    def test_an_uncorroborated_underscore_name_is_not_a_part_number(self):
        for text in ("R_0R0R(NA)", "R_MATRIX_4E", "NPN-TRANSISTOR_SOT23",
                     "SMALL_SMD_CRYSTAL_1", "TM211Q01FM22_SH"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")),
                                 "unresolved", "eda_symbol_name")

    def test_real_part_numbers_with_the_same_shape_survive(self):
        # Letters-hyphen-letters is not enough to reject: these are orderable codes
        # that a wider rule would have deleted (they are in the corpus, resolved).
        for text in ("EEU-FR1V681", "ECS-TXO-3225MV-100-TR", "FIX-MAE-5TV",
                     "HL-AF-5060H271BU46FU79GC-S1-THL"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "ambiguous")

    def test_real_parts_in_an_eda_column_are_kept(self):
        for text in ("KSZ9031RNX", "RCLAMP0524P", "BAT54C(SOT23-3)", "CH340T(SSOP20W)"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "ambiguous")

    def test_an_underscore_in_a_bracket_note_is_not_an_eda_name(self):
        self.assertState(identify(line_with(part="MISB-SWMM-5B-LF(USB_MICRO)", qty="1")),
                         "ambiguous")

    def test_a_manufacturer_the_bom_states_keeps_an_underscored_value(self):
        self.assertState(identify(line_with(part="SR105U/SR_FRS_0W5U",
                                            manufacturer="Taiyo Yuden")), "resolved")


class ValueAndDescriptionTests(IdentityAssertions):
    def test_values(self):
        for text in ("22R", "10M", "220nF", "4k7", "2.2k", "100nF 50V X7R", "33pF\\50V/5%", "0R(Board_Mounted)",
                     "12.1k/1%/R0603", "47uF/6.3V/20%/X5R/C0805", "1nF/50V/5%/NPO(COG)/C0603"):
            with self.subTest(text=text):
                result = self.assertState(identify(line_with(part=text, qty="1")), "unresolved", "value_only")
                self.assertEqual(result["observed"][0]["kind"], "other")

    def test_descriptions(self):
        for text in ("Vertical jack connector", "10k linear pot, 15mm shaft", "MMBT 3906 LT1", "USB-OTG"):
            with self.subTest(text=text):
                self.assertState(identify(line_with(part=text, qty="1")), "unresolved", "description_only")

    def test_missing_and_unrecognized(self):
        self.assertState(identify(line_with(qty="1")), "unresolved", "missing_identifier")
        self.assertState(identify(line_with(part="C1", qty="1")), "unresolved", "unrecognized_identifier")
        self.assertState(identify(line_with(part="TB3-3.5ММ(HD-351 3P)", qty="1")), "unresolved", "unrecognized_identifier")
        line = make_line(["Qty"], ["1"], [accepted("quantity")])
        self.assertState(identify(line), "unresolved", "no_identifier_column")


class RoleAndProvenanceTests(IdentityAssertions):
    def test_maybe_roles_are_explained_but_not_used(self):
        line = make_line(["Thing", "Qty"], ["LM358DR", "1"], [maybe("part_identifier"), accepted("quantity")])
        result = self.assertState(identify(line), "unresolved", "no_identifier_column")
        self.assertEqual(result["observed"], [])
        self.assertIn("Maybe column roles (0.60-0.79)", result["explanation"])
        self.assertIn('column "Thing" may be part_identifier', result["explanation"])
        self.assertIn('cell "LM358DR"', result["explanation"])

    def provenance_line(self, tag_cell):
        return make_line(["part_identifier", "manufacturer", "field_provenance"], ["STM32F405RGT6", "STMicroelectronics", tag_cell],
                         [accepted("part_identifier"), accepted("manufacturer"), accepted("field_provenance")])

    def test_provenance_decides_whether_the_manufacturer_is_observed(self):
        self.assertState(identify(self.provenance_line('{"manufacturer":"observed"}')), "resolved")
        self.assertState(identify(self.provenance_line('{"manufacturer":"derived:mpn_prefix"}')), "ambiguous", "manufacturer_not_observed")
        self.assertState(identify(self.provenance_line('{"manufacturer":"joined:unchecked_db"}')), "ambiguous", "manufacturer_not_observed")
        self.assertState(identify(self.provenance_line('')), "ambiguous", "manufacturer_not_observed")
        self.assertState(identify(self.provenance_line('not json')), "ambiguous", "provenance_unreadable")

    def test_checked_join_source_resolves_with_evidence(self):
        outcome = identify(self.provenance_line('{"manufacturer":"joined:px4_master"}'))
        result = self.assertState(outcome, "resolved")
        self.assertEqual(len(outcome["evidence"]), 1)
        record = outcome["evidence"][0]
        self.assertEqual(record["source_locator"], VERIFIED_JOIN_SOURCES["px4_master"]["source_locator"])
        self.assertEqual(record["subject"], result["selected"])
        self.assertIsNone(record["published_on"])
        self.assertTrue(record["limitations"])
        self.assertEqual(result["evidence_ids"], [record["evidence_id"]])

    def test_known_evidence_is_linked_without_changing_state(self):
        evidence = [
            evidence_record("ev-1", "mpn", "lm358dr", "Texas Instruments Inc"),
            evidence_record("ev-2", "mpn", "BSS138"),
            {"claim": "no id"},
        ]
        outcome = identify(line_with(part="LM358DR", manufacturer="Texas Instruments"), evidence)
        result = self.assertState(outcome, "resolved", "evidence_malformed")
        self.assertEqual(result["evidence_ids"], ["ev-1"])


class AlternateManufacturerTests(IdentityAssertions):
    """A repeated 'Manufacturer' header becomes alternate_manufacturer (the mapper's
    duplicate-column alternate). When the primary cell is empty on a row, the repeated
    cell may supply the manufacturer under the primary cell's own rules
    (the mch2022-badge-bom.csv shape)."""

    def repeat_line(self, part, primary, alternate, qty="1"):
        headers = ["Part Number", "Manufacturer", "Manufacturer", "Qty"]
        roles = [accepted("part_identifier"), accepted("manufacturer"),
                 accepted("alternate_manufacturer"), accepted("quantity")]
        return make_line(headers, [part, primary, alternate, qty], roles)

    def test_empty_primary_manufacturer_uses_the_alternate_and_can_proceed_to_confirmation(self):
        outcome = identify(self.repeat_line("CL05A105KQ5NNNC", "", "Samsung Electro-Mechanics"))
        result = self.assertState(outcome, "resolved")
        self.assertEqual(result["selected"],
                         {"kind": "mpn", "value": "CL05A105KQ5NNNC", "namespace": "Samsung Electro-Mechanics"})
        self.assertIn('The manufacturer column "Manufacturer" is empty on this row; the alternate '
                      'manufacturer column "Manufacturer" supplied "Samsung Electro-Mechanics"',
                      result["explanation"])
        from bom_scaffold.bom.ingestion import lookup_subject
        self.assertEqual(lookup_subject(outcome),
                         {"kind": "mpn", "value": "CL05A105KQ5NNNC", "namespace": "Samsung Electro-Mechanics"})

    def test_populated_primary_manufacturer_stays_authoritative(self):
        result = self.assertState(identify(self.repeat_line("GRM155R61H104KE19D", "Murata Electronics", "murata")),
                                  "resolved")
        self.assertEqual(result["selected"]["namespace"], "Murata")
        self.assertNotIn("is empty on this row", result["explanation"])
        self.assertNotIn("disagrees", result["explanation"])

    def test_conflicting_alternate_is_exposed_not_chosen(self):
        result = self.assertState(identify(self.repeat_line("RC0402FR-0710KL", "Yageo", "CCTC")), "resolved")
        self.assertEqual(result["selected"]["namespace"], "Yageo")
        self.assertIn('The alternate manufacturer column "Manufacturer" says "CCTC", which disagrees with the '
                      'manufacturer column "Manufacturer" ("Yageo")', result["explanation"])

    def test_both_manufacturer_cells_empty_keeps_the_current_behavior(self):
        outcome = identify(self.repeat_line("CL05A105KQ5NNNC", "", ""))
        result = self.assertState(outcome, "ambiguous", "manufacturer_not_observed")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "CL05A105KQ5NNNC", "namespace": None}])
        self.assertIn("the manufacturer cell is empty", result["explanation"])
        from bom_scaffold.bom.ingestion import lookup_subject
        self.assertEqual(lookup_subject(outcome), {"kind": "mpn", "value": "CL05A105KQ5NNNC", "namespace": None})

    def test_fallback_value_is_validated_like_a_primary_manufacturer(self):
        for alternate, fragment in [
            ("Generic", "names no single company"),
            ("Nexperia; onsemi", "lists more than one company"),
            ("DNP", "marks a part that is not fitted"),
        ]:
            with self.subTest(alternate=alternate):
                outcome = identify(self.repeat_line("CL05A105KQ5NNNC", "", alternate))
                result = self.assertState(outcome, "ambiguous", "manufacturer_not_observed")
                self.assertIn("the manufacturer cell is empty", result["explanation"])
                self.assertIn(fragment, result["explanation"])

    def test_marker_in_a_primary_manufacturer_cell_is_not_a_company(self):
        result = self.assertState(identify(line_with(part="LM358DR", manufacturer="DNP")),
                                  "ambiguous", "manufacturer_not_observed")
        self.assertIn("marks a part that is not fitted", result["explanation"])

    def test_provenance_rules_apply_to_the_fallback(self):
        headers = ["Part Number", "Manufacturer", "Manufacturer", "Provenance", "Qty"]
        roles = [accepted("part_identifier"), accepted("manufacturer"),
                 accepted("alternate_manufacturer"), accepted("field_provenance"), accepted("quantity")]

        def line(tag):
            return make_line(headers, ["STM32F405RGT6", "", "STMicroelectronics", tag, "1"], roles)

        self.assertState(identify(line('{"manufacturer":"observed"}')), "resolved")
        result = self.assertState(identify(line('{"manufacturer":"derived:mpn_prefix"}')),
                                  "ambiguous", "manufacturer_not_observed")
        self.assertIn('is tagged "derived:mpn_prefix" in provenance', result["explanation"])

    def test_alternate_manufacturer_of_an_alternate_part_is_never_a_fallback(self):
        # 'Alt Manufacturer' names the maker of 'Alt MPN', not of this line's part
        headers = ["MPN", "Manufacturer", "Alt MPN", "Alt Manufacturer", "Qty"]
        roles = [accepted("part_identifier"), accepted("manufacturer"),
                 accepted("alternate_part_identifier"), accepted("alternate_manufacturer"), accepted("quantity")]
        line = make_line(headers, ["STM32F103C8T6", "", "GD32F103C8T6", "GigaDevice", "1"], roles)
        outcome = identify(line)
        result = self.assertState(outcome, "ambiguous", "manufacturer_not_observed")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "STM32F103C8T6", "namespace": None}])
        self.assertNotIn("GigaDevice", result["explanation"])
        # the alternate pair itself is unchanged: 'Alt MPN' pairs with the nearest
        # maker column before it, which is the primary 'Manufacturer'
        self.assertEqual(result["approved_alternates"],
                         [{"kind": "mpn", "value": "GD32F103C8T6", "namespace": None}])

    def test_repeated_manufacturer_paired_with_an_alternate_part_is_no_fallback_either(self):
        # [Manufacturer, MPN, Manufacturer, MPN]: the repeated column serves the second MPN
        headers = ["Manufacturer", "MPN", "Manufacturer", "MPN", "Qty"]
        roles = [accepted("manufacturer"), accepted("part_identifier"),
                 accepted("alternate_manufacturer"), accepted("alternate_part_identifier"), accepted("quantity")]
        line = make_line(headers, ["", "LM358DR", "STMicroelectronics", "LM358DT", "1"], roles)
        outcome = identify(line)
        result = self.assertState(outcome, "ambiguous", "manufacturer_not_observed")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["approved_alternates"],
                         [{"kind": "mpn", "value": "LM358DT", "namespace": "STMicroelectronics"}])

    def test_several_repeated_alternates_must_agree(self):
        headers = ["Part Number", "Manufacturer", "Manufacturer", "Manufacturer", "Qty"]
        roles = [accepted("part_identifier"), accepted("manufacturer"),
                 accepted("alternate_manufacturer"), accepted("alternate_manufacturer"), accepted("quantity")]
        agreeing = make_line(headers, ["CL05A105KQ5NNNC", "", "Samsung Electro-Mechanics", "SAMSUNG ELECTRO", "1"], roles)
        self.assertState(identify(agreeing), "resolved")
        disagreeing = make_line(headers, ["CL05A105KQ5NNNC", "", "Samsung Electro-Mechanics", "Yageo", "1"], roles)
        result = self.assertState(identify(disagreeing), "ambiguous", "manufacturer_not_observed")
        self.assertIn("alternate manufacturer columns disagree", result["explanation"])
        self.assertIn("no manufacturer is taken from them", result["explanation"])

    def test_no_primary_manufacturer_column_means_no_fallback(self):
        headers = ["Part Number", "Manufacturer", "Qty"]
        roles = [accepted("part_identifier"), accepted("alternate_manufacturer"), accepted("quantity")]
        line = make_line(headers, ["LM358DR", "Texas Instruments", "1"], roles)
        result = self.assertState(identify(line), "ambiguous", "manufacturer_not_observed")
        self.assertIn("no column is accepted as manufacturer", result["explanation"])


class RecoveredPartNumberTests(IdentityAssertions):
    """A whole value in a column the identity does not read can be the ordering code.

    hackrf-jellybean-bom.ods keeps its parts in 'Footprint'; odrive-v3.4-24v-bom.csv
    keeps them in 'LibRef', which the mapper rates only 'maybe'. Both are recovered as
    candidates, never selected, and only a lookup can confirm them.
    """

    def footprint_line(self, footprint, manufacturer="Panasonic", value="0",
                       details="RES 0.0 OHM 1/10W 0603 SMD"):
        headers = ["Ref", "Value", "Manufacturer", "Footprint", "Details"]
        roles = [accepted("reference_designators"), accepted("value"), accepted("manufacturer"),
                 accepted("package"), accepted("description")]
        return make_line(headers, ["R1", value, manufacturer, footprint, details], roles)

    def test_a_footprint_cell_supplies_the_part_number(self):
        outcome = identify(self.footprint_line("ERJ-3GEY0R00V"))
        result = self.assertState(outcome, "ambiguous", "identifier_from_other_column")
        self.assertEqual(result["candidates"],
                         [{"kind": "mpn", "value": "ERJ-3GEY0R00V", "namespace": "Panasonic"}])
        self.assertIn('so the "Footprint" column was read: "ERJ-3GEY0R00V" is a part number '
                      "whose prefix rule ERJ is listed for Panasonic", result["explanation"])
        self.assertEqual(lookup_subject(outcome),
                         {"kind": "mpn", "value": "ERJ-3GEY0R00V", "namespace": None})

    def test_a_maybe_part_number_column_supplies_the_part_number(self):
        headers = ["Quantity", "Designator", "Description", "Comment", "LibRef"]
        roles = [accepted("quantity"), accepted("reference_designators"), accepted("description"),
                 accepted("value"), maybe("part_identifier", 0.78)]
        line = make_line(headers, ["14", "C1, C4", "CAP CER 2.2UF 16V X5R 0603", "2.2uF", "GRM188R61C225KE15D"],
                         roles)
        outcome = identify(line)
        result = self.assertState(outcome, "ambiguous", "identifier_from_other_column")
        self.assertEqual(result["candidates"],
                         [{"kind": "mpn", "value": "GRM188R61C225KE15D", "namespace": None}])
        self.assertIn('the "LibRef" column (rated "maybe" as a part-number column at 0.78) was read',
                      result["explanation"])
        self.assertEqual(lookup_subject(outcome),
                         {"kind": "mpn", "value": "GRM188R61C225KE15D", "namespace": None})

    def test_eda_footprint_and_symbol_names_are_not_candidates(self):
        for footprint in ("MICRO_JST_7", "microUSB3B_SM_v2", "R-EU_R0402_TI_0R",
                          "MX25U1635EM1I-10G_SOP8_150mil", "CONN_01X02", "SOT-23-5", "0402",
                          "12V", "C12", "4.7uF", "10k", "SOD-123FL", "5x3.2mm", "DNP"):
            with self.subTest(footprint=footprint):
                outcome = identify(self.footprint_line(footprint))
                self.assertNotIn("identifier_from_other_column", issue_codes(outcome))
                self.assertEqual((outcome["value"]["candidates"] or []), [],
                                 outcome["value"]["explanation"])

    def test_a_two_letter_prefix_rule_is_not_enough(self):
        # 'LM' is filed for Texas Instruments but covers several makers, and a
        # Taiyo Yuden part number takes that prefix: it is left alone (known limit).
        self.assertState(identify(self.footprint_line("LMK212BJ475KD-T", manufacturer="Taiyo Yuden")),
                         "unresolved", "value_only")

    def test_a_multi_source_prefix_rule_does_not_corroborate(self):
        self.assertState(identify(self.footprint_line("BAT54", manufacturer="Nexperia")),
                         "unresolved", "value_only")

    def test_several_recoverable_part_numbers_take_none(self):
        headers = ["Ref", "Value", "Footprint", "LibRef"]
        roles = [accepted("reference_designators"), accepted("value"), accepted("package"),
                 maybe("part_identifier", 0.7)]
        line = make_line(headers, ["X1", "0", "ERJ-3GEY0R00V", "GRM188R71H104KA93D"], roles)
        result = self.assertState(identify(line), "unresolved", "value_only")
        self.assertEqual(result["candidates"], [])
        self.assertIn("unused columns name several part numbers "
                      "(ERJ-3GEY0R00V, GRM188R71H104KA93D)", result["explanation"])

    def test_notes_quantities_and_designators_are_never_read(self):
        headers = ["Qty", "Ref", "Notes", "Value"]
        roles = [accepted("quantity"), accepted("reference_designators"), accepted("notes"), accepted("value")]
        line = make_line(headers, ["1", "U1", "ERJ-3GEY0R00V", "0"], roles)
        outcome = identify(line)
        self.assertState(outcome, "unresolved", "value_only")
        self.assertNotIn("identifier_from_other_column", issue_codes(outcome))

    def test_a_not_fitted_row_is_left_alone(self):
        self.assertState(identify(self.footprint_line("ERJ-3GEY0R00V", value="DNP")),
                         "unsupported", "not_populated")

    def test_the_candidate_is_not_selected_until_a_lookup_confirms_it(self):
        outcome = identify(self.footprint_line("ERJ-3GEY0R00V"))
        self.assertIsNone(self.assertState(outcome, "ambiguous", "identifier_from_other_column")["selected"])
        record = evidence_record("ev-1", "mpn", "erj-3gey0r00v", "Panasonic - ECG")
        confirmed = confirm_manufacturer(outcome, {"status": "complete", "value": [record],
                                                   "issues": [], "evidence": []})
        value = confirmed["value"]
        expected = {"kind": "mpn", "value": "ERJ-3GEY0R00V", "namespace": "Panasonic"}
        self.assertEqual((value["state"], value["selected"]), ("resolved", expected))

    def test_a_usable_part_number_cell_keeps_its_own_candidate(self):
        # hackrf U5: 'Value' reads 'TPS62410' while 'Footprint' reads the fuller
        # 'TPS62410DRCR'. The part-number cell wins; the footprint is not consulted.
        line = make_line(["Part Number", "Manufacturer", "Footprint"],
                         ["TPS62410", "Texas Instruments", "TPS62410DRCR"],
                         [accepted("part_identifier"), accepted("manufacturer"), accepted("package")])
        result = self.assertState(identify(line), "resolved")
        self.assertEqual(result["selected"]["value"], "TPS62410")
        self.assertNotIn("identifier_from_other_column", issue_codes(identify(line)))


class DistributorNumberTests(IdentityAssertions):
    """A distributor number is not a part number: only Mouser's numbering states one."""

    def distributor_line(self, cell="579-TC2117-3.3VDBTR", supplier="MOUSER"):
        headers = ["Part", "Description", "Distributor", "Order Number"]
        roles = [accepted("reference_designators"), accepted("description"),
                 accepted("distributor"), accepted("distributor_pn")]
        return make_line(headers, ["U2", "VREG", supplier, cell], roles)

    def test_a_mouser_number_carries_the_part_number_as_a_candidate(self):
        outcome = identify(self.distributor_line())
        result = self.assertState(outcome, "ambiguous", "identifier_from_distributor_number")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "TC2117-3.3VDBTR", "namespace": None}])
        self.assertEqual(result["observed"],
                         [{"kind": "distributor", "value": "579-TC2117-3.3VDBTR", "namespace": "MOUSER"}])
        self.assertIn('the part number the Mouser number "579-TC2117-3.3VDBTR" carries in its own '
                      "numbering, not a part number the BOM states", result["explanation"])
        self.assertEqual(lookup_subject(outcome),
                         {"kind": "mpn", "value": "TC2117-3.3VDBTR", "namespace": None})

    def test_a_mouser_number_in_the_part_number_cell_is_read_the_same_way(self):
        # Open Book C1's shape: the part-number cell repeats the Mouser number.
        headers = ["MPN", "Supplier", "Supplier PN"]
        roles = [accepted("part_identifier"), accepted("distributor"), accepted("distributor_pn")]
        line = make_line(headers, ["81-GCM1555C1H180FA6J", "Mouser", "81-GCM1555C1H180FA6J"], roles)
        result = self.assertState(identify(line), "ambiguous", "identifier_from_distributor_number")
        self.assertEqual(result["candidates"],
                         [{"kind": "mpn", "value": "GCM1555C1H180FA6J", "namespace": None}])
        self.assertEqual(result["observed"],
                         [{"kind": "distributor", "value": "81-GCM1555C1H180FA6J", "namespace": "Mouser"}])
        self.assertNotIn("distributor_pn_mismatch", issue_codes(identify(line)))

    def test_a_mouser_number_is_not_confirmed_by_the_number_itself(self):
        outcome = identify(self.distributor_line("652-SDR0805-220ML"))
        result = self.assertState(outcome, "ambiguous", "identifier_from_distributor_number")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "SDR0805-220ML", "namespace": None}])
        record = evidence_record("ev-1", "mpn", "SDR0805-220ML", "Bourns Inc")
        confirmed = confirm_manufacturer(outcome, {"status": "complete", "value": [record],
                                                   "issues": [], "evidence": []})
        value = confirmed["value"]
        self.assertEqual((value["state"], value["selected"]),
                         ("resolved", {"kind": "mpn", "value": "SDR0805-220ML", "namespace": "Bourns"}))

    def test_a_mouser_number_carrying_no_part_number_names_nothing(self):
        # '123-4567' is an RS Components stock number wearing Mouser's shape.
        result = self.assertState(identify(self.distributor_line("123-4567")), "unresolved",
                                  "distributor_only")
        self.assertEqual(result["candidates"], [])
        self.assertIn("follows no numbering this codebase can read", result["explanation"])

    def test_a_value_only_line_reads_the_mouser_number_too(self):
        # vesc-bldc-4.12-bom.ods: 'Value' holds '8MHz', so the part number is only
        # in the Mouser order number. The value is still the identifier's reason.
        headers = ["Part", "Value", "Package", "Description", "Distributor", "Order Number"]
        roles = [accepted("reference_designators"), accepted("value"), accepted("package"),
                 accepted("description"), accepted("distributor"), accepted("distributor_pn")]
        line = make_line(headers, ["X2", "8MHz", "Crystal_5x3mm", "Crystal 8MHz, 10PPM",
                                   "MOUSER", "815-ABM3B-8.0-10-1UT"], roles)
        outcome = identify(line)
        result = self.assertState(outcome, "ambiguous", "identifier_from_distributor_number")
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "ABM3B-8.0-10-1UT", "namespace": None}])
        self.assertEqual(lookup_subject(outcome),
                         {"kind": "mpn", "value": "ABM3B-8.0-10-1UT", "namespace": None})

    def test_a_usable_identifier_is_never_replaced_by_a_mouser_number(self):
        line = make_line(["Part Number", "Qty", "Distributor", "Order Number"],
                         ["GCM1555C1H180FA6J", "1", "Mouser", "81-GRM188R71H104KA93D"],
                         [accepted("part_identifier"), accepted("quantity"), accepted("distributor"),
                          accepted("distributor_pn")])
        result = self.assertState(identify(line), "ambiguous", "manufacturer_not_observed")
        self.assertEqual(result["candidates"],
                         [{"kind": "mpn", "value": "GCM1555C1H180FA6J", "namespace": None}])
        self.assertNotIn("identifier_from_distributor_number", issue_codes(identify(line)))

    def test_a_digikey_number_needs_the_catalogue(self):
        outcome = identify(self.distributor_line("445-7438-1-ND", supplier="Digi-Key"))
        result = self.assertState(outcome, "unresolved", "distributor_only")
        self.assertEqual(result["candidates"], [])
        self.assertIsNone(lookup_subject(outcome))
        self.assertIn("a Digi-Key number is Digi-Key's own catalogue key (the '-ND' suffix), so only a "
                      "Digi-Key catalogue cross-reference can turn it into a part number",
                      result["explanation"])

    def test_an_lcsc_code_needs_the_catalogue(self):
        result = self.assertState(identify(self.distributor_line("C25744", supplier="LCSC")), "unresolved",
                                  "distributor_only")
        self.assertEqual(result["candidates"], [])
        self.assertIn("an LCSC code ('C' plus digits) is LCSC's own catalogue key", result["explanation"])

    def test_a_numeric_distributor_number_names_no_part(self):
        result = self.assertState(identify(self.distributor_line("9491864", supplier="FARNELL")),
                                  "unresolved", "distributor_only")
        self.assertEqual(result["candidates"], [])
        self.assertIn('"9491864" follows no numbering this codebase can read', result["explanation"])


class RawFixtureIdentityTests(IdentityAssertions):
    def identities(self, name):
        outcome = ingest_bom(str(RAW / name))
        return {line_id: identify(line) for line_id, line in by_line_id(outcome["value"]).items()}

    def test_semicolon_value_column(self):
        ids = self.identities("semicolon_value_column.csv")
        expected = {"#2": ("unresolved", "value_only"), "#3": ("ambiguous", "identifier_from_value_column"),
                    "#4": ("unsupported", "not_populated"), "#5": ("unsupported", "board_feature"),
                    "#6": ("unsupported", "board_feature"), "#7": ("unsupported", "placeholder_identifier"),
                    "#8": ("ambiguous", "manufacturer_not_observed")}
        for suffix, (state, code) in expected.items():
            with self.subTest(line=suffix):
                self.assertState(ids["semicolon_value_column.csv" + suffix], state, code)

    def test_title_sections_mouser(self):
        ids = self.identities("title_sections_mouser.csv")
        result = self.assertState(ids["title_sections_mouser.csv#5"], "ambiguous",
                                  "identifier_from_distributor_number")
        self.assertEqual(result["observed"], [{"kind": "distributor", "value": "667-ERJ-2RKF1001X", "namespace": "Mouser"}])
        self.assertEqual(result["candidates"], [{"kind": "mpn", "value": "ERJ-2RKF1001X", "namespace": None}])
        self.assertState(ids["title_sections_mouser.csv#9"], "unresolved", "no_identifier_column")

    def test_multiline_headers_supplier(self):
        ids = self.identities("multiline_headers_supplier.csv")
        name = "multiline_headers_supplier.csv#"
        result = self.assertState(ids[name + "2"], "resolved", "distributor_pn_mismatch")
        self.assertEqual(result["selected"]["namespace"], "Murata")
        self.assertNotIn("distributor_pn_mismatch", issue_codes(ids[name + "3"]))
        result = self.assertState(ids[name + "4"], "resolved")
        self.assertEqual(result["selected"], {"kind": "mpn", "value": "LPC1758FBD80,551", "namespace": "NXP Semiconductors"})
        self.assertState(ids[name + "5"], "ambiguous", "manufacturer_not_observed")
        self.assertState(ids[name + "6"], "ambiguous", "identifier_whitespace_removed")
        self.assertState(ids[name + "7"], "unsupported", "not_populated")
        self.assertState(ids[name + "8"], "ambiguous", "cells_without_header")

    def test_jlcpcb_comment_lcsc(self):
        ids = self.identities("jlcpcb_comment_lcsc.csv")
        result = self.assertState(ids["jlcpcb_comment_lcsc.csv#2"], "unresolved", "value_only")
        self.assertEqual(result["observed"][1], {"kind": "distributor", "value": "C25744", "namespace": "LCSC"})
        self.assertState(ids["jlcpcb_comment_lcsc.csv#3"], "ambiguous", "identifier_from_value_column")

    @unittest.skipIf(openpyxl is None, "openpyxl is not installed")
    def test_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.xlsx"
            build_workbook(path)
            lines = by_line_id(ingest_bom(str(path))["value"])
        ids = {line_id: identify(line) for line_id, line in lines.items()}
        self.assertEqual(self.assertState(ids["board.xlsx#BOM!4"], "resolved")["selected"],
                         {"kind": "mpn", "value": "RC0402FR-0710KL", "namespace": "Yageo"})
        self.assertState(ids["board.xlsx#BOM!5"], "resolved")
        self.assertNotIn("distributor_pn_mismatch", issue_codes(ids["board.xlsx#BOM!5"]))
        self.assertState(ids["board.xlsx#BOM!7"], "ambiguous", "manufacturer_not_observed")
        self.assertEqual(self.assertState(ids["board.xlsx#BOM!8"], "resolved")["selected"]["value"], "5015")
        self.assertState(ids["board.xlsx#Mechanical!2"], "unsupported", "make_part")
        self.assertState(ids["board.xlsx#Mechanical!3"], "unresolved", "description_only")


if __name__ == "__main__":
    unittest.main()
