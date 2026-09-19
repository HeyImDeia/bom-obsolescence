import unittest

from bom_scaffold.lifecycle.manufacturers import (
    canonical_manufacturer, match_rank, same_manufacturer,
)


class ManufacturerMatchTests(unittest.TestCase):
    def test_w2_canonical_names_match_digikey_spellings(self):
        pairs = [
            ("Microchip", "Microchip Technology"),
            ("Murata", "Murata Electronics"),
            ("TDK", "TDK Corporation"),
            ("Rohm", "Rohm Semiconductor"),
            ("NXP Semiconductors", "NXP USA Inc."),
            ("Analog Devices", "Analog Devices Inc./Maxim Integrated"),
            ("onsemi", "onsemi"),
            ("texas instruments", "Texas Instruments"),
        ]
        for ours, digikey in pairs:
            with self.subTest(ours=ours):
                self.assertTrue(same_manufacturer(ours, digikey))

    def test_different_manufacturers_do_not_match(self):
        self.assertFalse(same_manufacturer("Texas Instruments", "Rohm Semiconductor"))
        self.assertFalse(same_manufacturer("Nexperia", "NXP USA Inc."))

    def test_rank_prefers_exact_then_owner_name_then_acquired_brand(self):
        self.assertEqual(match_rank("microchip technology", "Microchip Technology"), 0)
        self.assertEqual(match_rank("Microchip", "Microchip Technology"), 1)
        self.assertEqual(match_rank("Microchip", "Atmel"), 2)
        self.assertEqual(match_rank("TI", "Texas Instruments"), 1)
        self.assertIsNone(match_rank("Microchip", "Rohm Semiconductor"))

    def test_blank_namespace_never_matches(self):
        self.assertFalse(same_manufacturer("", ""))
        self.assertFalse(same_manufacturer(None, "Texas Instruments"))

    def test_invisible_characters_are_ignored(self):
        self.assertEqual(canonical_manufacturer("​Keystone Electronics "), "Keystone")


if __name__ == "__main__":
    unittest.main()
