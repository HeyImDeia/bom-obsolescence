"""MPN-only lookup for ambiguous lines, and confirming the manufacturer from Student 3's lookup."""
import copy
import unittest

from bom_scaffold.bom.ingestion import (
    apply_identity_mismatches, confirm_manufacturer, ingest_bom, lookup_answered, lookup_subject,
    lookup_subjects, prepare_identity, settled_by_lookup,
)
from tests.support import CORPUS, accepted, evidence_record, issue_codes, make_line


def ambiguous_line(part="GRM155R61H104KE19D"):
    """Part number with no manufacturer column: ambiguous only because of manufacturer_not_observed."""
    return prepare_identity(make_line(["Part Number", "Qty"], [part, "1"],
                                      [accepted("part_identifier"), accepted("quantity")]), [])


def lookup(*records, status="complete"):
    return {"status": status, "value": list(records) if status in ("complete", "partial") else None,
            "issues": [], "evidence": []}


class LookupSubjectTests(unittest.TestCase):
    def test_resolved_gives_the_selected_identity(self):
        line = make_line(["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"],
                         [accepted("part_identifier"), accepted("manufacturer")])
        self.assertEqual(lookup_subject(prepare_identity(line, [])),
                         {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"})

    def test_ambiguous_only_for_the_manufacturer_gives_mpn_alone(self):
        self.assertEqual(lookup_subject(ambiguous_line()),
                         {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": None})

    def test_other_doubts_and_states_give_none(self):
        spaced = ambiguous_line("MIC5332-SSYMT TR")        # identifier_whitespace_removed as well
        value_only = ambiguous_line("22R")                  # unresolved
        not_fitted = ambiguous_line("DNP")                  # unsupported
        reported = apply_identity_mismatches(ambiguous_line(), ["other part"], "Evidence Researcher")
        for outcome in (spaced, value_only, not_fitted, reported, {"status": "failed"}, "not an outcome"):
            with self.subTest(outcome=str(outcome)[:60]):
                self.assertIsNone(lookup_subject(outcome))

    def test_corpus_counts(self):
        identities = [prepare_identity(line, []) for line in ingest_bom(str(CORPUS))["value"]]
        subjects = [lookup_subject(o) for o in identities]
        by_mpn_alone = [s for s in subjects if s and s["namespace"] is None]
        # 22 of the MPN-alone lines have a part number found in the line's text
        # (V2164, TL074...), 20 of them in the part-number cell itself.
        # Lowered from 168 + 1223 / 1223 / 513 when EDA library and symbol names
        # stopped being candidates: 69 MPN-alone lines (23 distinct values) are
        # `unresolved`/`eda_symbol_name` now and are not looked up. Lines that
        # resolved (168) are unchanged.
        self.assertEqual(sum(1 for s in subjects if s), 168 + 1154)
        self.assertEqual(len(by_mpn_alone), 1154)
        self.assertEqual(len({s["value"] for s in by_mpn_alone}), 490)


class ConfirmManufacturerTests(unittest.TestCase):
    def test_one_manufacturer_resolves_in_a_new_outcome(self):
        identity = ambiguous_line()
        before = copy.deepcopy(identity)
        record = evidence_record("ev-1", "mpn", "grm155r61h104ke19d", "Murata Electronics North America")
        confirmed = confirm_manufacturer(identity, lookup(record))
        self.assertEqual(identity, before)
        value = confirmed["value"]
        expected = {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": "Murata"}
        self.assertEqual((value["state"], value["selected"], value["candidates"]), ("resolved", expected, [expected]))
        self.assertIn("ev-1", value["evidence_ids"])
        self.assertEqual([r["evidence_id"] for r in confirmed["evidence"]], ["ev-1"])
        codes = issue_codes(confirmed)
        self.assertNotIn("manufacturer_not_observed", codes)
        self.assertIn("manufacturer_from_lookup", codes)
        self.assertIn("not from the BOM", value["explanation"])
        self.assertEqual(lookup_subject(confirmed), expected)

    def test_several_manufacturers_stay_ambiguous(self):
        confirmed = confirm_manufacturer(ambiguous_line("BAT54"), lookup(
            evidence_record("ev-1", "mpn", "BAT54", "Nexperia"),
            evidence_record("ev-2", "mpn", "BAT54", "onsemi"),
            evidence_record("ev-3", "mpn", "BAT54", "NXP")))
        value = confirmed["value"]
        self.assertEqual((value["state"], value["selected"]), ("ambiguous", None))
        self.assertEqual([c["namespace"] for c in value["candidates"]], ["Nexperia", "onsemi", "NXP Semiconductors"])
        self.assertIn("manufacturer_conflict", issue_codes(confirmed))
        self.assertIsNone(lookup_subject(confirmed))

    def test_only_the_exact_part_number_counts(self):
        records = (evidence_record("ev-1", "mpn", "GRM155R61H104KE19J", "Murata"),   # different suffix
                   evidence_record("ev-2", "mpn", "GRM155R61H104KE19D", None),        # no manufacturer
                   evidence_record("ev-3", "mpn", "GRM155R61H104KE19D", "Various"))   # generic
        confirmed = confirm_manufacturer(ambiguous_line(), lookup(*records))
        self.assertEqual(confirmed["value"]["state"], "ambiguous")
        self.assertIn("manufacturer_not_confirmed", issue_codes(confirmed))
        self.assertIn("1 record(s) about other part numbers were ignored", confirmed["value"]["explanation"])

    def test_failed_lookup_is_not_evidence(self):
        for status in ("failed", "unsupported", "not_attempted"):
            with self.subTest(status=status):
                confirmed = confirm_manufacturer(ambiguous_line(), lookup(status=status))
                self.assertEqual(confirmed["value"]["state"], "ambiguous")
                issue = confirmed["issues"][-1]
                self.assertEqual(issue["code"], "manufacturer_not_confirmed")
                self.assertIn(status, issue["message"])
        self.assertIn("manufacturer_not_confirmed", issue_codes(confirm_manufacturer(ambiguous_line(), "garbage")))

    def test_lines_that_are_not_eligible_are_returned_unchanged(self):
        resolved = prepare_identity(make_line(["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"],
                                              [accepted("part_identifier"), accepted("manufacturer")]), [])
        spaced = ambiguous_line("MIC5332-SSYMT TR")
        record = evidence_record("ev-1", "mpn", "LM358DR", "STMicroelectronics")
        for identity in (resolved, spaced):
            with self.subTest(state=identity["value"]["state"]):
                self.assertEqual(confirm_manufacturer(identity, lookup(record)), identity)

    def test_malformed_identity(self):
        failed = confirm_manufacturer({"status": "complete"}, lookup())
        self.assertEqual((failed["status"], failed["value"], issue_codes(failed)),
                         ("failed", None, ["malformed_identity_outcome"]))


class BracketNoteFallbackTests(unittest.TestCase):
    """Rule 9A keeps a trailing bracket note in the candidate, so the lookup gets a fallback.

    The candidate stays `BAT54C(SOT23-3)`; the second subject is `BAT54C`, asked only
    when the first leaves the line unconfirmed. A record for the base never counts
    against the exact subject, so a part whose real code keeps the brackets cannot be
    confirmed by its base.
    """

    def test_a_trailing_note_gives_a_second_subject_without_it(self):
        identity = ambiguous_line("BAT54C(SOT23-3)")
        self.assertEqual(lookup_subjects(identity), [
            {"kind": "mpn", "value": "BAT54C(SOT23-3)", "namespace": None},
            {"kind": "mpn", "value": "BAT54C", "namespace": None},
        ])

    def test_a_candidate_without_a_note_gives_one_subject(self):
        self.assertEqual(lookup_subjects(ambiguous_line()), [
            {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": None}])

    def test_resolved_and_ineligible_lines_give_at_most_one_subject(self):
        resolved = prepare_identity(make_line(
            ["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"],
            [accepted("part_identifier"), accepted("manufacturer")]), [])
        # A resolved line gives its selected identity and no fallback.
        self.assertEqual(lookup_subjects(resolved),
                         [{"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"}])
        for outcome in (ambiguous_line("22R"), {"status": "failed"}, "not an outcome"):
            with self.subTest(outcome=str(outcome)[:40]):
                self.assertEqual(lookup_subjects(outcome), [])

    def test_the_fallback_subject_resolves_the_line_to_the_bare_code(self):
        identity = ambiguous_line("BAT54C(SOT23-3)")
        record = evidence_record("ev-1", "mpn", "bat54c", "Nexperia")
        unconfirmed = confirm_manufacturer(identity, lookup(record))
        self.assertEqual(unconfirmed["value"]["state"], "ambiguous")
        self.assertFalse(settled_by_lookup(unconfirmed))
        confirmed = confirm_manufacturer(
            identity, lookup(record), subject={"kind": "mpn", "value": "BAT54C", "namespace": None})
        value = confirmed["value"]
        self.assertEqual((value["state"], value["selected"]),
                         ("resolved", {"kind": "mpn", "value": "BAT54C", "namespace": "Nexperia"}))
        self.assertTrue(settled_by_lookup(confirmed))
        self.assertEqual(lookup_subject(confirmed), value["selected"])
        self.assertIn('asked for "BAT54C", the candidate "BAT54C(SOT23-3)"', value["explanation"])

    def test_a_record_for_the_base_never_confirms_the_exact_subject(self):
        identity = ambiguous_line("BAT54C(SOT23-3)")
        confirmed = confirm_manufacturer(identity, lookup(evidence_record("ev-1", "mpn", "BAT54C", "Nexperia")))
        self.assertEqual(confirmed["value"]["state"], "ambiguous")
        self.assertIn("1 record(s) about other part numbers were ignored", confirmed["value"]["explanation"])
        self.assertFalse(settled_by_lookup(confirmed))

    def test_a_conflict_is_settled_and_gets_no_fallback(self):
        identity = ambiguous_line("BAT54C(SOT23-3)")
        confirmed = confirm_manufacturer(identity, lookup(
            evidence_record("ev-1", "mpn", "BAT54C(SOT23-3)", "Nexperia"),
            evidence_record("ev-2", "mpn", "BAT54C(SOT23-3)", "onsemi")))
        self.assertEqual(confirmed["value"]["state"], "ambiguous")
        self.assertIn("manufacturer_conflict", issue_codes(confirmed))
        self.assertTrue(settled_by_lookup(confirmed))   # candidates > 1: no second part number settles it

    def test_a_subject_the_line_does_not_offer_is_ignored(self):
        # The public confirm may be handed a subject only from lookup_subjects, so a
        # caller cannot resolve the line to a part number it never gave.
        identity = ambiguous_line("BAT54C(SOT23-3)")
        record = evidence_record("ev-1", "mpn", "SOMETHING-ELSE", "Nexperia")
        confirmed = confirm_manufacturer(
            identity, lookup(record), subject={"kind": "mpn", "value": "SOMETHING-ELSE", "namespace": None})
        self.assertEqual(confirmed, identity)
        resolved = prepare_identity(make_line(
            ["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"],
            [accepted("part_identifier"), accepted("manufacturer")]), [])
        self.assertEqual(confirm_manufacturer(resolved, lookup(evidence_record(
            "ev-2", "mpn", "LM358DR", "STMicroelectronics"))), resolved)


class LookupAnsweredTests(unittest.TestCase):
    """A lookup that reached DigiKey is worth the next subject; one that never did is not."""

    def test_an_answer_the_search_did_not_fail_counts(self):
        self.assertTrue(lookup_answered(lookup()))
        self.assertTrue(lookup_answered({
            "status": "failed", "value": None, "evidence": [],
            "issues": [{"kind": "operational", "code": "digikey_no_record", "message": "No record."}],
        }))

    def test_a_search_that_never_ran_does_not(self):
        for code in ("digikey_rate_limited", "digikey_unavailable", "digikey_authentication_failed"):
            with self.subTest(code=code):
                self.assertFalse(lookup_answered({
                    "status": "failed", "value": None, "evidence": [],
                    "issues": [{"kind": "operational", "code": code, "message": "Failed."}],
                }))
        for other in (None, "not an outcome", {"status": "complete"}):
            with self.subTest(other=str(other)[:30]):
                self.assertFalse(lookup_answered(other))


if __name__ == "__main__":
    unittest.main()
