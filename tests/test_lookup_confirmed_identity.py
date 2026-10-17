"""Lookup-confirmed identity (measure 4), end to end, with no network.

Every DigiKey response here comes from ``tests/fixtures/digikey/``; that folder's
README says which files were recorded live and which were constructed to the same
shape. They are test inputs, never evidence about a part.

``urlopen`` is replaced for the whole file, so the real path runs offline: the
keyword search, the shaping of the evidence, ``confirm_manufacturer`` and the
counting of measure 4.
"""
import io
import json
import socket
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from bom_scaffold.bom.ingestion import (
    confirm_manufacturer, ingest_bom, lookup_subject, lookup_subjects, prepare_identity,
)
from bom_scaffold.clients.digikey import DigiKeyClient
from bom_scaffold.lifecycle.service import _lookup_manufacturers_digikey
from scripts.corpus_measures import eligible_lookup_subjects, measure_lookup_confirmed
from tests.support import accepted, issue_codes, make_line

FIXTURES = Path(__file__).with_name("fixtures") / "digikey"
RETRIEVED_AT = "2026-10-16T00:00:00+00:00"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def not_found_error():
    """The recorded 404 body, as the client receives it for a search with no match."""
    body = io.BytesIO((FIXTURES / "not_found.json").read_bytes())
    return HTTPError("https://api.digikey.com/products/v4/search/keyword", 404, "Not Found", None, body)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def search(mpn, answer):
    """The manufacturer lookup for one part number, answered by a fixture.

    ``answer`` is a payload, or an exception to raise the way the transport would.
    """
    token = {"access_token": "test-token", "expires_in": 600}
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request)
        if request.full_url.endswith("/v1/oauth2/token"):
            return FakeResponse(token)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(answer)

    client = DigiKeyClient(client_id="test-id", client_secret="test-secret",
                           account_id="test-account", three_legged_access_token=None,
                           sandbox=False, site="US", language="en", currency="USD",
                           timeout_seconds=5)
    ids = (f"ev-fixture-{number}" for number in range(1, 20))
    with patch("bom_scaffold.clients.digikey.urlopen", side_effect=fake_urlopen):
        outcome = _lookup_manufacturers_digikey(
            {"kind": "mpn", "value": mpn, "namespace": None}, client, RETRIEVED_AT,
            evidence_id_factory=lambda: next(ids),
        )
    return outcome


def part_line(part, **cells):
    """An MPN-only line: ambiguous because the BOM cannot name the manufacturer."""
    names = ["manufacturer", "description"]
    headers = ["Part Number", "Qty", *[name.capitalize() for name in names]]
    roles = [accepted("part_identifier"), accepted("quantity"), *[accepted(name) for name in names]]
    return make_line(headers, [part, "1", *[cells.get(name, "") for name in names]], roles)


class LookupConfirmedIdentityTests(unittest.TestCase):
    def assertStillAmbiguous(self, outcome, code):
        self.assertEqual(outcome["value"]["state"], "ambiguous", outcome["value"]["explanation"])
        self.assertIn(code, issue_codes(outcome))
        self.assertIsNone(outcome["value"]["selected"])

    def test_a_recorded_exact_match_confirms_the_manufacturer(self):
        # The recorded keyword_search.json answers 'CC2400-RTB1' with one exact
        # match, one product for another part number and one duplicate; only the
        # first becomes a record.
        lookup = search("CC2400-RTB1", fixture("keyword_search.json"))
        self.assertEqual(lookup["status"], "complete")
        self.assertEqual(len(lookup["value"]), 1, lookup["value"])
        record = lookup["value"][0]
        self.assertEqual(record["subject"], {"kind": "mpn", "value": "CC2400-RTB1",
                                             "namespace": "Texas Instruments"})
        self.assertEqual(record["publisher"], "DigiKey")
        self.assertEqual(record["source_locator"],
                         "https://www.digikey.com/en/products/detail/texas-instruments/CC2400-RTB1/1690526")
        self.assertIn("taken from DigiKey, not from the BOM", record["limitations"][0])

        identity = prepare_identity(part_line("CC2400-RTB1"), [])
        self.assertEqual(identity["value"]["state"], "ambiguous")
        self.assertEqual(lookup_subject(identity),
                         {"kind": "mpn", "value": "CC2400-RTB1", "namespace": None})
        confirmed = confirm_manufacturer(identity, lookup)
        value = confirmed["value"]
        self.assertEqual(value["state"], "resolved")
        self.assertEqual(value["selected"],
                         {"kind": "mpn", "value": "CC2400-RTB1", "namespace": "Texas Instruments"})
        self.assertIn("manufacturer_from_lookup", issue_codes(confirmed))
        self.assertNotIn("manufacturer_not_observed", issue_codes(confirmed))
        self.assertEqual(confirmed["evidence"], [record])

    def test_a_search_with_no_record_leaves_the_line_ambiguous(self):
        lookup = search("W4-NO-SUCH-PART-0000", not_found_error())
        self.assertEqual((lookup["status"], issue_codes(lookup)), ("failed", ["digikey_no_record"]))
        confirmed = confirm_manufacturer(prepare_identity(part_line("W4-NO-SUCH-PART-0000"), []), lookup)
        self.assertStillAmbiguous(confirmed, "manufacturer_not_confirmed")
        self.assertIn("the lookup finished with status", confirmed["value"]["explanation"])

    def test_an_empty_answer_leaves_the_line_ambiguous(self):
        # A search that answers with no products at all: complete, but nothing to read.
        lookup = search("LM358DR", {"ExactMatches": [], "Products": [], "ProductsCount": 0})
        self.assertEqual(lookup["value"], [])
        confirmed = confirm_manufacturer(prepare_identity(part_line("LM358DR"), []), lookup)
        self.assertStillAmbiguous(confirmed, "manufacturer_not_confirmed")

    def test_a_response_about_another_part_number_is_ignored(self):
        # The 1N5819 fixture answers '1N5819' and '1N5819S'; the subject here is
        # neither, so no record may be read from it.
        lookup = search("1N5819A", fixture("keyword_search_multi_source.json"))
        self.assertEqual(lookup["value"], [])
        confirmed = confirm_manufacturer(prepare_identity(part_line("1N5819A"), []), lookup)
        self.assertStillAmbiguous(confirmed, "manufacturer_not_confirmed")

    def test_one_of_two_manufacturers_matching_the_prefix_rule_resolves(self):
        lookup = search("LM358DR", fixture("keyword_search_two_manufacturers.json"))
        self.assertEqual([r["subject"]["namespace"] for r in lookup["value"]],
                         ["Texas Instruments", "Rohm Semiconductor"])
        confirmed = confirm_manufacturer(prepare_identity(part_line("LM358DR"), []), lookup)
        value = confirmed["value"]
        self.assertEqual(value["state"], "resolved")
        self.assertEqual(value["selected"],
                         {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"})
        self.assertIn('the prefix rule "LM"', value["explanation"])

    def test_two_manufacturers_without_a_usable_hint_stay_ambiguous(self):
        # '1N58' is a Multi-source entry in the prefix table, so it cannot decide;
        # the repeated Vishay product makes one record, not two.
        lookup = search("1N5819", fixture("keyword_search_multi_source.json"))
        self.assertEqual(len(lookup["value"]), 2)
        identity = prepare_identity(part_line("1N5819"), [])
        confirmed = confirm_manufacturer(identity, lookup)
        value = confirmed["value"]
        self.assertEqual(value["state"], "ambiguous")
        self.assertEqual(sorted(c["namespace"] for c in value["candidates"]),
                         ["Vishay", "onsemi"])   # 'Vishay General Semiconductor' canonicalised
        self.assertIn("manufacturer_conflict", issue_codes(confirmed))
        self.assertIsNone(lookup_subject(confirmed))

    def test_a_lookup_that_disagrees_with_the_bom_manufacturer_does_not_overwrite_it(self):
        # A part number read from the description cell while the line's own
        # manufacturer column names someone else: the BOM's name is kept and the
        # conflict is exposed.
        headers = ["Part Number", "Manufacturer", "Description"]
        roles = [accepted("part_identifier"), accepted("manufacturer"), accepted("description")]
        line = make_line(headers, ["0R", "STMicroelectronics", "LM358DR SOIC-8"], roles)
        identity = prepare_identity(line, [])
        self.assertEqual(identity["value"]["candidates"],
                         [{"kind": "mpn", "value": "LM358DR", "namespace": "STMicroelectronics"}])
        lookup = search("LM358DR", fixture("keyword_search_two_manufacturers.json"))
        confirmed = confirm_manufacturer(identity, lookup)
        value = confirmed["value"]
        self.assertEqual(value["state"], "ambiguous")
        self.assertEqual([c["namespace"] for c in value["candidates"]],
                         ["STMicroelectronics", "Texas Instruments", "Rohm"])
        self.assertIn("manufacturer_conflict", issue_codes(confirmed))
        self.assertIn("the BOM states STMicroelectronics", value["explanation"])

    def test_a_malformed_response_fails_the_lookup(self):
        # Deliberately not a fixture: a response that is not an object cannot be
        # recorded from DigiKey, and the client rejects it before any shaping.
        lookup = search("LM358DR", [{"not": "an object"}])
        self.assertEqual((lookup["status"], issue_codes(lookup)), ("failed", ["digikey_response_invalid"]))
        confirmed = confirm_manufacturer(prepare_identity(part_line("LM358DR"), []), lookup)
        self.assertStillAmbiguous(confirmed, "manufacturer_not_confirmed")

    def test_a_bracket_note_is_looked_up_again_without_it(self):
        # The exact search for 'LM358DR(SO-8)' is answered by nothing; the fallback
        # subject 'LM358DR' is answered by the recorded two-manufacturer fixture, and
        # the prefix rule picks Texas Instruments. The line resolves to the bare code.
        identity = prepare_identity(part_line("LM358DR(SO-8)"), [])
        self.assertEqual([subject["value"] for subject in lookup_subjects(identity)],
                         ["LM358DR(SO-8)", "LM358DR"])
        lookup = search("LM358DR", fixture("keyword_search_two_manufacturers.json"))
        confirmed = confirm_manufacturer(
            identity, lookup, subject={"kind": "mpn", "value": "LM358DR", "namespace": None})
        value = confirmed["value"]
        self.assertEqual(value["state"], "resolved")
        self.assertEqual(value["selected"],
                         {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"})
        self.assertIn('asked for "LM358DR", the candidate "LM358DR(SO-8)"', value["explanation"])

    def test_a_service_failure_is_reported_and_not_guessed(self):
        cases = [
            (HTTPError("https://api.digikey.com/x", 429, "limited", None, None), "digikey_rate_limited"),
            (HTTPError("https://api.digikey.com/x", 500, "boom", None, None), "digikey_unavailable"),
            (HTTPError("https://api.digikey.com/x", 403, "no", None, None), "digikey_authentication_failed"),
        ]
        for error, code in cases:
            with self.subTest(code=code):
                lookup = search("LM358DR", error)
                self.assertEqual((lookup["status"], issue_codes(lookup)), ("failed", [code]))
                confirmed = confirm_manufacturer(prepare_identity(part_line("LM358DR"), []), lookup)
                self.assertStillAmbiguous(confirmed, "manufacturer_not_confirmed")


class LookupMeasureTests(unittest.TestCase):
    def corpus(self, directory, lines):
        for name, part in lines.items():
            (Path(directory) / name).write_text(
                f"Manufacturer Part Number,Qty\n{part},1\n", encoding="utf-8")

    def test_the_measure_counts_confirmations_no_records_conflicts_and_errors(self):
        answers = {
            "CC2400-RTB1": fixture("keyword_search.json"),
            "W4-NO-SUCH-PART-0000": not_found_error(),
            "1N5819": fixture("keyword_search_multi_source.json"),
            "ERROR-1234": HTTPError("https://api.digikey.com/x", 500, "boom", None, None),
        }

        def lookup(subject):
            return search(subject["value"], answers[subject["value"]])

        with tempfile.TemporaryDirectory() as directory:
            self.corpus(directory, {"a.csv": "CC2400-RTB1", "b.csv": "W4-NO-SUCH-PART-0000",
                                    "c.csv": "1N5819", "d.csv": "ERROR-1234"})
            with patch("socket.create_connection", side_effect=AssertionError("a socket was opened")):
                measures = measure_lookup_confirmed(lookup, Path(directory))

        self.assertEqual(measures.eligible_lines, 4)
        self.assertEqual(measures.unique_mpns, 4)
        self.assertEqual(measures.verdicts,
                         {"confirmed": 1, "no_record": 1, "conflict": 1, "error": 1, "other": 0})
        self.assertEqual(measures.errors, {"digikey_unavailable": 1})
        self.assertEqual(measures.files["b.csv"], {"no_record": 1})
        self.assertEqual(measures.queries,
                         {"CC2400-RTB1": "confirmed", "W4-NO-SUCH-PART-0000": "no_record",
                          "1N5819": "conflict", "ERROR-1234": "error"})
        self.assertEqual(measures.manufacturers, {"CC2400-RTB1": "Texas Instruments"})

    def test_the_measure_asks_the_part_number_without_bracketed_notes_when_needed(self):
        def lookup(subject):
            if subject["value"] == "LM358DR(SO-8)":
                return search(subject["value"],
                              {"ExactMatches": [], "Products": [], "ProductsCount": 0})
            return search(subject["value"], fixture("keyword_search_two_manufacturers.json"))

        with tempfile.TemporaryDirectory() as directory:
            self.corpus(directory, {"a.csv": "LM358DR(SO-8)"})
            measures = measure_lookup_confirmed(lookup, Path(directory))

        self.assertEqual(measures.eligible_lines, 1)
        self.assertEqual(measures.unique_mpns, 2)
        self.assertEqual(measures.confirmed_lines, 1)
        self.assertEqual(measures.queries,
                         {"LM358DR(SO-8)": "no_record", "LM358DR": "confirmed"})
        self.assertEqual(measures.manufacturers, {"LM358DR": "Texas Instruments"})

    def test_the_measure_does_not_ask_a_second_subject_after_a_service_failure(self):
        asked = []

        def lookup(subject):
            asked.append(subject["value"])
            return search(subject["value"],
                          HTTPError("https://api.digikey.com/x", 500, "boom", None, None))

        with tempfile.TemporaryDirectory() as directory:
            self.corpus(directory, {"a.csv": "LM358DR(SO-8)"})
            measures = measure_lookup_confirmed(lookup, Path(directory))

        self.assertEqual(asked, ["LM358DR(SO-8)"])
        self.assertEqual(measures.verdicts, {"confirmed": 0, "no_record": 0, "conflict": 0,
                                             "error": 1, "other": 0})

    def test_identical_part_numbers_are_asked_once(self):
        asked = []

        def lookup(subject):
            asked.append(subject["value"])
            return {"status": "complete", "value": [], "issues": [], "evidence": []}

        with tempfile.TemporaryDirectory() as directory:
            self.corpus(directory, {"a.csv": "LM358DR", "b.csv": "LM358DR", "c.csv": "1N5819"})
            measures = measure_lookup_confirmed(lookup, Path(directory))

        self.assertEqual(asked, ["LM358DR", "1N5819"])
        self.assertEqual((measures.eligible_lines, measures.unique_mpns, measures.no_record_lines), (3, 2, 3))

    def test_a_resolved_line_is_not_eligible(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "a.csv").write_text(
                "Manufacturer Part Number,Manufacturer,Qty\nLM358DR,Texas Instruments,1\n", encoding="utf-8")
            eligible = eligible_lookup_subjects(Path(directory))
        self.assertEqual(eligible, [])

    def test_the_live_script_lists_part_numbers_without_calling_digikey(self):
        import scripts.corpus_lookup_measure as live

        with tempfile.TemporaryDirectory() as directory:
            self.corpus(directory, {"a.csv": "LM358DR", "b.csv": "1N5819"})
            printed = io.StringIO()
            with patch("bom_scaffold.lifecycle.service.lookup_manufacturers",
                       side_effect=AssertionError("the dry run called DigiKey")), \
                    patch.object(sys, "argv", ["corpus_lookup_measure.py", directory]), \
                    redirect_stdout(printed):
                exit_code = live.main()
        self.assertEqual(exit_code, 0)
        self.assertIn("unique part numbers: 2", printed.getvalue())
        self.assertIn("No DigiKey call was made", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
