"""The near-match probe's shaping, offline: what it would report, with no network."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import scripts.corpus_near_match_probe as probe

FIXTURES = Path(__file__).with_name("fixtures") / "digikey"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def product(mpn, *, maker="Example", base="", other=()):
    return {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Name": maker},
        "BaseProductNumber": {"Name": base} if base else None,
        "OtherNames": list(other),
    }


class DeltaTests(unittest.TestCase):
    def test_an_exact_value_drops_nothing(self):
        self.assertEqual(probe._delta("PMEG6020ER", "PMEG6020ER"), "exact")

    def test_a_trailing_token_is_named_in_either_direction(self):
        # The two shapes the handoff lists: the BOM wrote 'PMEG6020ER-115' for
        # DigiKey's 'PMEG6020ER', and 'GRM1885C2A150JA01' for a longer DigiKey code.
        self.assertEqual(probe._delta("PMEG6020ER-115", "PMEG6020ER"), '- "-115"')
        self.assertEqual(probe._delta("GRM1885C2A150JA01", "GRM1885C2A150JA01D"), '+ "D"')

    def test_an_unrelated_code_is_not_a_delta(self):
        self.assertEqual(probe._delta("06035C104JAT2A", "06035C104KAT2A"), "differs")

    def test_the_bracket_fallback_is_reported_separately(self):
        self.assertEqual(probe._bracketed_out("BAT54C(SOT23-3)"), "BAT54C")
        self.assertIsNone(probe._bracketed_out("BAT54C"))


class VerdictTests(unittest.TestCase):
    def test_an_exact_product_is_the_only_shape_that_needs_no_decision(self):
        self.assertEqual(probe._verdict("PMEG6020ER", [product("PMEG6020ER")]), "exact")

    def test_a_trailing_token_is_the_loosening_candidate(self):
        self.assertEqual(probe._verdict("PMEG6020ER-115", [product("PMEG6020ER")]),
                         "suffix_or_prefix")

    def test_an_alias_hit_is_its_own_bucket(self):
        self.assertEqual(probe._verdict("CC2400-STB1", [product("CC2400RTC", other=["-CC2400-STB1"])]),
                         "other_names")

    def test_a_base_product_number_is_its_own_bucket(self):
        self.assertEqual(probe._verdict("CC2400", [product("CC2400RTC", base="CC2400")]),
                         "base_product_number")

    def test_nothing_returned_and_nothing_related_are_told_apart(self):
        self.assertEqual(probe._verdict("SY6280", []), "no_products")
        self.assertEqual(probe._verdict("SY6280", [product("LM358DR")]), "unrelated_products")

    def test_the_recorded_response_shows_other_names_is_not_a_same_part_list(self):
        # Why the probe does not read OtherNames as proof: the recorded search for
        # CC2400-RTB1 lists that very value among the other names of the CC2400RTC
        # product, a different part number in the same response.
        products = probe._products(fixture("keyword_search.json"))
        self.assertIn("CC2400RTC", [probe._mpn(p) for p in products])
        carrying = [p for p in products if "-CC2400-RTB1" in probe._names(p)]
        self.assertEqual([probe._mpn(p) for p in carrying], ["CC2400RTC"])
        self.assertEqual(probe._verdict("CC2400-RTB1", [carrying[0]]), "other_names")


class DryRunTests(unittest.TestCase):
    def test_the_dry_run_lists_part_numbers_without_calling_digikey(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.csv").write_text(
                "Manufacturer Part Number,Qty\nCH340T(SSOP20W),1\nLM358DR,1\n", encoding="utf-8")
            printed = io.StringIO()
            with patch.object(probe, "digikey_client",
                              side_effect=AssertionError("the dry run called DigiKey")), \
                    patch.object(sys, "argv", ["corpus_near_match_probe.py", folder]), \
                    redirect_stdout(printed):
                exit_code = probe.main()
        self.assertEqual(exit_code, 0)
        self.assertIn("unique part numbers: 2", printed.getvalue())
        self.assertIn("CH340T(SSOP20W)   (bracket fallback: CH340T)", printed.getvalue())
        self.assertIn("No DigiKey call was made", printed.getvalue())

    def test_the_live_run_reports_what_the_search_returned_and_changes_nothing(self):
        class FakeClient:
            def keyword_search(self, keywords):
                return fixture("keyword_search.json")

        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.csv").write_text(
                "Manufacturer Part Number,Qty\nCC2400-RTB1,1\nCC2400XYZ,1\n", encoding="utf-8")
            printed = io.StringIO()
            with patch.object(probe, "digikey_client", return_value=FakeClient()), \
                    patch.object(sys, "argv", ["corpus_near_match_probe.py", folder, "--live"]), \
                    redirect_stdout(printed):
                exit_code = probe.main()
        report = printed.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn("searches made: 2", report)
        self.assertIn("  exact                1", report)
        self.assertIn("  unrelated_products   1", report)
        # An exact match is not printed: only the values that need a decision are.
        self.assertNotIn("\nCC2400-RTB1  [", report)
        self.assertIn("\nCC2400XYZ  [unrelated_products]", report)
        self.assertIn("No identity, evidence or pipeline behaviour was changed", report)


if __name__ == "__main__":
    unittest.main()
