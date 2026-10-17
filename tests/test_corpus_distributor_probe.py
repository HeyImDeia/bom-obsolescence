"""The distributor-number probe, offline: what it would report, with no network."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import scripts.corpus_distributor_probe as probe
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord

# A Digi-Key column beside a part-number column, with the distributor-only rows the
# probe exists for: no MPN of their own, one Digi-Key number instead.
BOM = (
    "Manufacturer Part Number,Digi-Key Part Number,Qty\n"
    "LM358DR,296-24180-1-ND,1\n"
    ",490-1318-1-ND,1\n"
    ",587-1099-1-ND,1\n"
)


def product(mpn, maker, status="Active"):
    return {"Product": {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Name": maker},
        "ProductStatus": {"Status": status},
    }}


class DigiKeyNumbersTests(unittest.TestCase):
    def scan(self, text=BOM):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.csv").write_text(text, encoding="utf-8")
            return probe.digikey_lines(Path(folder))

    def test_a_serial_number_counts_by_its_numbering_or_by_its_column(self):
        cases = [
            ({"value": "490-1318-1-ND", "namespace": None}, True),      # -ND numbering
            ({"value": "C25744", "namespace": "Digi-Key"}, True),       # a Digi-Key column
            ({"value": "C25744", "namespace": None}, False),            # LCSC's own numbering
            ({"value": "579-TC2117-3.3VDBTR", "namespace": None}, False),
            ({"value": "", "namespace": None}, False),
        ]
        for identity, expected in cases:
            with self.subTest(identity=identity):
                self.assertEqual(probe._is_digikey(identity), expected)

    def test_only_the_lines_without_a_part_number_of_their_own_are_in_scope(self):
        rows = self.scan()
        self.assertEqual(
            [(number, only) for _name, _line, number, only in rows],
            [("296-24180-1-ND", False), ("490-1318-1-ND", True), ("587-1099-1-ND", True)])
        scoped = probe._numbers(rows, include_indexed=False)
        self.assertEqual(sorted(scoped), ["490-1318-1-ND", "587-1099-1-ND"])
        # --all adds the numbers on lines that already have an MPN, without dropping any.
        self.assertEqual(sorted(probe._numbers(rows, include_indexed=True)),
                         ["296-24180-1-ND", "490-1318-1-ND", "587-1099-1-ND"])

    def test_the_dry_run_lists_numbers_and_calls_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.csv").write_text(BOM, encoding="utf-8")
            printed = io.StringIO()
            with patch.object(probe, "digikey_client",
                              side_effect=AssertionError("the dry run called DigiKey")), \
                    patch.object(sys, "argv", ["corpus_distributor_probe.py", folder]), \
                    redirect_stdout(printed):
                exit_code = probe.main()
        report = printed.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn("of those distributor_only: 2", report)
        self.assertIn("in scope: 2 distinct numbers over 2 lines", report)
        self.assertIn("No DigiKey call was made", report)
        self.assertNotIn("296-24180-1-ND", report)   # out of scope unless --all


class LiveProbeTests(unittest.TestCase):
    class FakeClient:
        def __init__(self, answers):
            self.answers = answers
            self.calls = []

        def product_details(self, number):
            self.calls.append(number)
            answer = self.answers[number]
            if isinstance(answer, Exception):
                raise answer
            return answer

    def run_probe(self, answers, *extra):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.csv").write_text(BOM, encoding="utf-8")
            client = self.FakeClient(answers)
            printed = io.StringIO()
            with patch.object(probe, "digikey_client", return_value=client), \
                    patch.object(sys, "argv", ["corpus_distributor_probe.py", folder, "--live", *extra]), \
                    redirect_stdout(printed):
                exit_code = probe.main()
        return exit_code, printed.getvalue(), client

    def test_a_number_that_resolves_reports_the_mpn_and_the_line_it_would_resolve(self):
        code, report, client = self.run_probe({
            "490-1318-1-ND": product("GRM188R61A106KE69D", "Murata"),
            "587-1099-1-ND": DigiKeyNoRecord("digikey_no_record", "No matching record."),
        })
        self.assertEqual(code, 0)
        self.assertEqual(client.calls, ["490-1318-1-ND", "587-1099-1-ND"])
        self.assertIn("490-1318-1-ND  -> GRM188R61A106KE69D  (Murata)  [Active]  x1", report)
        self.assertIn("would resolve a distributor_only line: a.csv", report)
        self.assertIn("587-1099-1-ND  [digikey_no_record]  x1", report)
        self.assertIn("distinct numbers probed: 2", report)
        self.assertIn("recovered 1, no_record 1", report)
        self.assertIn("lines whose number resolved to an MPN: 1 (of which distributor_only: 1)", report)

    def test_an_operational_failure_is_reported_by_code_and_not_guessed(self):
        for error, code in ((DigiKeyError("digikey_rate_limited", "limited"), "digikey_rate_limited"),
                            (DigiKeyError("digikey_unavailable", "boom"), "digikey_unavailable")):
            with self.subTest(code=code):
                _exit_code, report, _client = self.run_probe({
                    "490-1318-1-ND": error,
                    "587-1099-1-ND": product("X", "Y"),
                })
                self.assertIn(f"490-1318-1-ND  [{code}]", report)
                self.assertIn(f"errors: {code} x1", report)
                self.assertIn("lines whose number resolved to an MPN: 1", report)

    def test_an_answer_without_an_mpn_or_manufacturer_is_unreadable(self):
        _exit_code, report, _client = self.run_probe({
            "490-1318-1-ND": {"Product": {"ManufacturerProductNumber": "GRM188R61A106KE69D"}},
            "587-1099-1-ND": {"Product": {"Manufacturer": {"Name": "Murata"}}},
        })
        self.assertEqual(report.count("[unreadable: no ManufacturerProductNumber or Manufacturer]"), 2)
        self.assertIn("unreadable 2", report)
        self.assertIn("lines whose number resolved to an MPN: 0 (of which distributor_only: 0)", report)

    def test_all_brings_the_numbers_on_lines_that_already_have_an_mpn_into_scope(self):
        code, report, client = self.run_probe({
            "296-24180-1-ND": product("LM358DR", "Texas Instruments"),
            "490-1318-1-ND": product("GRM188R61A106KE69D", "Murata"),
            "587-1099-1-ND": product("C1608X5R0J106K", "TDK"),
        }, "--all")
        self.assertEqual(code, 0)
        self.assertEqual(client.calls, ["296-24180-1-ND", "490-1318-1-ND", "587-1099-1-ND"])
        # The MPN-holding line is probed but never counted as one that would resolve.
        self.assertIn("lines whose number resolved to an MPN: 3 (of which distributor_only: 2)", report)
        self.assertIn("distinct numbers probed: 3", report)


if __name__ == "__main__":
    unittest.main()
