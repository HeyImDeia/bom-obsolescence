"""Drawing the part set from saved DigiKey search pages. Offline."""
from pathlib import Path
import tempfile
import unittest

from bom_scaffold.alternatives.sampling import Page, draw, fetch_page, offset_for, page_path
from bom_scaffold.alternatives.recording import PartChoice
from tests.support import FakeDigiKey


CAPACITOR = 60
KEYS = {"p2049": "0.1 µF", "p3": "±10%", "p14": "50V", "p17": "X7R", "p252": "-55°C ~ 125°C",
        "p16": "0603 (1608 Metric)"}


def product(mpn: str, status: str, **changes: str) -> dict:
    values = {**KEYS, **changes}
    return {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Name": "Murata Electronics"},
        "ProductStatus": {"Status": status},
        "Parameters": [{"ParameterId": int(k[1:]), "ValueText": v} for k, v in values.items()],
    }


def pages_of(products_by_status: dict[str, list[dict]]):
    def pages(category: int, status: str) -> Page:
        products = products_by_status.get(status, [])
        return Page(category, status, len(products), 0, products)
    return pages


QUOTA = {"Obsolete": 2, "Not For New Designs": 1, "Active": 1}


class DrawTest(unittest.TestCase):
    def test_draws_each_status_its_quota_as_at_risk_or_control(self):
        chosen, report = draw(pages_of({
            "Obsolete": [product("GRM-OBS-0001", "Obsolete"), product("BBB-OBS-0002", "Obsolete")],
            "Not For New Designs": [product("DDD-NRND-001", "Not For New Designs")],
            "Active": [product("EEE-ACT-0001", "Active")],
        }), categories=[CAPACITOR], quota=QUOTA)

        self.assertEqual([(c.subject["value"], c.role, c.expect) for c in chosen], [
            ("GRM-OBS-0001", "at_risk", "Obsolete"), ("BBB-OBS-0002", "at_risk", "Obsolete"),
            ("DDD-NRND-001", "at_risk", "Not For New Designs"), ("EEE-ACT-0001", "control", "Active"),
        ])
        self.assertEqual(chosen[0].category, "passive")
        self.assertEqual(report["60"]["drawn"], {"Obsolete": 2, "Not For New Designs": 1, "Active": 1})

    def test_a_part_missing_two_key_parameters_or_its_package_is_dropped_and_counted(self):
        chosen, report = draw(pages_of({"Obsolete": [
            product("GRM-OBS-0001", "Obsolete", p14="-", p3="-"),
            product("FFF-OBS-0009", "Obsolete", p16="-"),
            product("BBB-OBS-0002", "Obsolete", p14="-"),   # one key missing: still gradable
        ]}), categories=[CAPACITOR], quota={"Obsolete": 2})
        self.assertEqual([c.subject["value"] for c in chosen], ["BBB-OBS-0002"])
        self.assertEqual(report["60"]["dropped"], 2)

    def test_a_short_status_is_made_up_from_obsolete(self):
        chosen, report = draw(pages_of({"Obsolete": [
            product("GRM-OBS-0001", "Obsolete"), product("BBB-OBS-0002", "Obsolete"),
            product("CCC-OBS-0003", "Obsolete"),
        ]}), categories=[CAPACITOR], quota=QUOTA)
        self.assertEqual(report["60"]["drawn"]["Obsolete"], 3)
        self.assertNotIn("short", report["60"])
        self.assertEqual(len({c.subject["value"] for c in chosen}), 3)

    def test_known_parts_and_near_duplicates_are_not_drawn(self):
        existing = [PartChoice(subject={"kind": "mpn", "value": "GRM-OBS-0001", "namespace": "Murata"},
                               category="passive", role="at_risk", expect="Obsolete", why="test")]
        chosen, _ = draw(pages_of({"Obsolete": [
            product("GRM-OBS-0001", "Obsolete"),
            product("GRM-OBS-0001-TR", "Obsolete"),   # the same part on a reel
            product("ZZZ-OTHER-01", "Obsolete"),
        ]}), existing=existing, categories=[CAPACITOR], quota={"Obsolete": 2})
        self.assertEqual([c.subject["value"] for c in chosen], ["ZZZ-OTHER-01"])


class PageTest(unittest.TestCase):
    def test_a_page_is_fetched_once_and_then_read_from_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            answer = {"ProductsCount": 120, "Products": [product("GRM-OBS-0001", "Obsolete")]}
            digikey = FakeDigiKey(keyword_search=answer)
            first = fetch_page(digikey, CAPACITOR, "Obsolete", folder=Path(folder))
            self.assertEqual(len(digikey.calls), 2, "a count, then the page")
            self.assertEqual(digikey.calls[1][2]["status_ids"], [1])
            self.assertEqual(first.offset, offset_for(CAPACITOR, "Obsolete", 120))
            self.assertTrue(page_path(CAPACITOR, "Obsolete", Path(folder)).exists())

            again = fetch_page(None, CAPACITOR, "Obsolete", folder=Path(folder))
            self.assertEqual(again, first)

    def test_the_offset_is_fixed_and_leaves_a_full_page(self):
        self.assertEqual(offset_for(60, "Obsolete", 30), 0)
        offset = offset_for(60, "Obsolete", 5000)
        self.assertEqual(offset, offset_for(60, "Obsolete", 5000))
        self.assertLessEqual(offset + 50, 300, "DigiKey refuses a page past its first 300 results")


if __name__ == "__main__":
    unittest.main()
