"""Proposing an MPN from a retail listing's name, and knowing when not to.

Offline. The client is a double over recorded-shape DigiKey keyword answers.
"""
import unittest

from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.sources.resolve import (
    CONFIDENCE_BY_NAME,
    CONFIDENCE_EXACT,
    CONFIDENCE_MPN_IN_NAME,
    resolve_name,
)


def product(mpn, manufacturer="Bosch Sensortec", description=None, url=None):
    """One DigiKey keyword-search product, shaped as the API returns it."""
    item = {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Id": 1, "Name": manufacturer},
        "Description": {"ProductDescription": description or mpn, "DetailedDescription": ""},
    }
    if url:
        item["ProductUrl"] = url
    return item


def response(*products):
    return {"Products": list(products), "ExactMatches": []}


class Client:
    """Records the searches it was asked for, and answers by query.

    ``answer`` is one response for every query, a mapping from query to
    response (anything else answers an empty result), or an exception to raise.
    """

    def __init__(self, answer):
        self.answer = answer
        self.searches = []

    def keyword_search(self, keywords, **kwargs):
        self.searches.append((keywords, kwargs))
        if isinstance(self.answer, Exception):
            raise self.answer
        if isinstance(self.answer, dict) and not _looks_like_response(self.answer):
            return self.answer.get(keywords, response())
        return self.answer


def _looks_like_response(value):
    return "Products" in value or "ExactMatches" in value


class MpnInNameTests(unittest.TestCase):
    def test_a_listing_naming_the_part_number_resolves_to_it(self):
        client = Client(response(product("BME280", description="SENSOR HUMIDITY BME280")))
        found = resolve_name("BME280 I2C or SPI Temperature Humidity Pressure Sensor", client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "BME280")
        self.assertEqual(found.part.manufacturer, "Bosch Sensortec")
        self.assertEqual(found.part.confidence, CONFIDENCE_MPN_IN_NAME)

    def test_a_breakout_resolves_to_the_bare_chip(self):
        # The board is what was bought; the chip is what obsoletes.
        client = Client(response(
            product("BME280", description="SENSOR HUMIDITY"),
            product("BME680", description="SENSOR GAS"),
        ))
        found = resolve_name("BME280 Breakout Board", client)
        self.assertEqual(found.part.mpn, "BME280")

    def test_a_part_number_written_with_punctuation_still_matches(self):
        client = Client(response(product("MT41K256M16HA-125:E", manufacturer="Micron")))
        found = resolve_name("Micron MT41K256M16HA-125:E DDR3", client)
        self.assertEqual(found.part.mpn, "MT41K256M16HA-125:E")

    def test_the_search_is_made_with_the_listing_name(self):
        client = Client(response(product("BME280", description="SENSOR BME280")))
        resolve_name("  BME280   Sensor  ", client)
        self.assertEqual(client.searches[0][0], "BME280 Sensor")

    def test_the_identity_is_a_manufacturer_part_number(self):
        client = Client(response(product("BME280", description="BME280 SENSOR")))
        found = resolve_name("BME280 Sensor", client)
        self.assertEqual(
            found.part.identity,
            {"kind": "mpn", "value": "BME280", "namespace": "Bosch Sensortec"},
        )

    def test_the_evidence_says_the_match_is_a_name_match(self):
        client = Client(response(product("BME280", description="BME280 SENSOR",
                                        url="https://www.digikey.com/en/products/detail/x/828-1-ND/1")))
        found = resolve_name("BME280 Sensor", client)
        evidence = found.part.evidence
        self.assertEqual(evidence["publisher"], "DigiKey")
        self.assertEqual(evidence["subject"]["value"], "BME280")
        self.assertIn("digikey.com", evidence["source_locator"])
        self.assertTrue(any("not a confirmed identity" in note for note in evidence["limitations"]))


class ByNameTests(unittest.TestCase):
    def test_full_coverage_without_the_part_number_still_resolves(self):
        client = Client(response(
            product("SC1146", manufacturer="Raspberry Pi",
                    description="RASPBERRY PI ZERO 2 W 1GB SBC"),
        ))
        found = resolve_name("Pi Zero 2 W", client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "SC1146")
        self.assertEqual(found.part.confidence, CONFIDENCE_BY_NAME)

    def test_a_stray_match_on_one_word_does_not_resolve(self):
        client = Client(response(product("USB2514", description="USB HUB CONTROLLER")))
        found = resolve_name("USB Sound Card", client)
        self.assertFalse(found.matched)

    def test_a_generic_listing_whose_words_are_not_all_described_does_not_resolve(self):
        client = Client(response(
            product("TAPE-1", manufacturer="3M", description="TAPE INSULATION BLACK"),
            product("TAG-1", manufacturer="Alpha", description="TAG FLIGHT"),
        ))
        found = resolve_name("Clear mounting tape", client)
        self.assertFalse(found.matched)
        self.assertIn("closely enough", found.reason)

    def test_a_generic_listing_whose_words_are_all_described_does_resolve(self):
        # Not a part number anywhere, so this rides entirely on the name rule --
        # and it is why that rule carries the lower confidence.
        client = Client(response(product("3M-1", manufacturer="3M", description="TAPE MOUNTING CLEAR")))
        found = resolve_name("Clear mounting tape", client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.confidence, CONFIDENCE_BY_NAME)


class RefusalTests(unittest.TestCase):
    def test_a_container_of_short_words_does_not_resolve_on_words_alone(self):
        # "2" and "W" are words here, but neither is evidence of anything.
        client = Client(response(product("X2W", description="2 W")))
        found = resolve_name("2 W", client)
        self.assertFalse(found.matched)

    def test_two_equally_good_candidates_are_not_guessed_between(self):
        client = Client(response(
            product("AAA111", description="USB SOUND CARD"),
            product("BBB222", description="USB SOUND CARD"),
        ))
        found = resolve_name("USB Sound Card", client)
        self.assertFalse(found.matched)
        self.assertIn("equally well", found.reason)
        self.assertEqual(found.runner_up, "BBB222")

    def test_the_same_part_listed_twice_is_not_a_rival(self):
        # DigiKey returns one row per orderable variation: the same part number
        # appearing twice must not read as a coin toss.
        client = Client(response(
            product("MPU-6050", manufacturer="TDK InvenSense", description="ACCELEROMETER GYROSCOPE"),
            product("MPU-6050", manufacturer="TDK InvenSense", description="ACCELEROMETER GYROSCOPE"),
        ))
        found = resolve_name("MPU-6050 Accelerometer Gyroscope", client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "MPU-6050")

    def test_a_part_number_is_not_matched_across_a_word_boundary(self):
        # "MPU-6050 MPU6050" collapses to a string containing "MPU6050M", which
        # is a different part number entirely.
        client = Client(response(product("MPU-6050M", manufacturer="TDK InvenSense",
                                        description="ACCELEROMETER")))
        found = resolve_name("MPU-6050 MPU6050 Accelerometer", client)
        self.assertFalse(found.matched)

    def test_a_part_number_written_differently_still_matches_the_word(self):
        client = Client(response(product("BME280", description="SENSOR")))
        found = resolve_name("BME-280 breakout", client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "BME280")

    def test_a_clear_winner_beats_a_weaker_runner_up(self):
        client = Client(response(
            product("BME280", description="BME280 SENSOR HUMIDITY"),
            product("BMP180", description="SENSOR PRESSURE"),
        ))
        found = resolve_name("BME280 Sensor", client)
        self.assertEqual(found.part.mpn, "BME280")

    def test_an_unusable_part_number_is_never_proposed(self):
        client = Client(response(
            product("BME280", description="BME280 SENSOR"),
            product("!!", description="BME280 SENSOR"),
        ))
        found = resolve_name("BME280 Sensor", client)
        self.assertEqual(found.part.mpn, "BME280")

    def test_a_product_without_a_manufacturer_is_ignored(self):
        orphan = product("BME280", description="BME280 SENSOR")
        orphan["Manufacturer"] = None
        client = Client(response(orphan))
        found = resolve_name("BME280 Sensor", client)
        self.assertFalse(found.matched)


class EmptyAndFailedAnswersTests(unittest.TestCase):
    def test_no_products_is_a_miss_not_a_failure(self):
        found = resolve_name("Remove Before Flight Tag", Client(response()))
        self.assertFalse(found.matched)
        self.assertEqual(found.considered, 0)

    def test_no_record_is_a_miss_not_an_outage(self):
        found = resolve_name("Remove Before Flight Tag", Client(DigiKeyNoRecord("digikey_no_record", "none")))
        self.assertFalse(found.matched)
        self.assertIn("no record", found.reason)

    def test_an_outage_is_raised_for_the_caller_to_record(self):
        client = Client(DigiKeyError("digikey_rate_limited", "limit reached"))
        with self.assertRaises(DigiKeyError) as caught:
            resolve_name("BME280 Sensor", client)
        self.assertEqual(caught.exception.code, "digikey_rate_limited")

    def test_a_nameless_page_is_not_searched_for(self):
        client = Client(response(product("BME280")))
        found = resolve_name("   ", client)
        self.assertFalse(found.matched)
        self.assertEqual(client.searches, [])


class NarrowingTests(unittest.TestCase):
    """A shopper's title is searched more than once, narrowing each time."""

    def test_the_full_listing_is_searched_first(self):
        client = Client(response(product("BME280", description="BME280 SENSOR")))
        resolve_name("BME280 Sensor", client)
        self.assertEqual(client.searches[0][0], "BME280 Sensor")

    def test_the_seller_and_the_board_words_are_dropped_to_find_the_chip(self):
        # The real case: the full title finds only the retailer's own board.
        title = "Adafruit BME280 I2C or SPI Temperature Humidity Pressure Sensor breakout"
        client = Client({
            title: response(product("2652", manufacturer="Adafruit Industries LLC",
                                    description="SENSOR HUM/PRESS I2C/SPI BME280")),
            "BME280 I2C or SPI Temperature Humidity Pressure Sensor": response(
                product("BME280", description="SENSOR HUM/PRESS I2C/SPI BME280")),
        })
        found = resolve_name(title, client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "BME280")
        self.assertEqual(found.part.manufacturer, "Bosch Sensortec")
        self.assertEqual(found.queries, ("BME280 I2C or SPI Temperature Humidity Pressure Sensor",))

    def test_a_part_number_shaped_word_is_tried_on_its_own(self):
        title = "Some Unknown Brand MT41K256M16HA-125:E memory chip"
        client = Client({
            title: response(),
            "MT41K256M16HA-125:E": response(
                product("MT41K256M16HA-125:E", manufacturer="Micron")),
        })
        found = resolve_name(title, client)
        self.assertTrue(found.matched)
        self.assertEqual(found.part.mpn, "MT41K256M16HA-125:E")
        self.assertEqual(found.part.confidence, CONFIDENCE_EXACT)

    def test_a_listing_that_is_just_the_part_number_matches_exactly(self):
        client = Client(response(product("BME280", description="BME280 SENSOR")))
        found = resolve_name("BME280", client)
        self.assertEqual(found.part.confidence, CONFIDENCE_EXACT)

    def test_a_dimension_is_not_searched_for_as_a_part_number(self):
        # "3.5mm" passes mpn_shaped; searching it would be nonsense.
        client = Client(response())
        resolve_name("USB audio adapter for Windows 3.5mm headphone jacks", client)
        self.assertNotIn("3.5mm", [query for query, _ in client.searches])

    def test_a_bare_number_is_not_searched_for_on_its_own(self):
        client = Client(response())
        resolve_name("Ferrite bead 742792664 0603", client)
        self.assertNotIn("742792664", [query for query, _ in client.searches])

    def test_no_search_is_repeated(self):
        client = Client(response())
        resolve_name("Clear mounting tape", client)
        self.assertEqual(len(client.searches), len({s[0] for s in client.searches}))

    def test_the_searches_that_were_made_are_reported(self):
        client = Client(response())
        found = resolve_name("Adafruit BME280 breakout board", client)
        self.assertFalse(found.matched)
        self.assertIn("BME280", " ".join(found.queries))
        self.assertIn("narrowed", found.reason)

    def test_a_narrowed_search_that_also_fails_still_reports_the_first_reason(self):
        client = Client(response(product("USB2514", description="USB HUB CONTROLLER")))
        found = resolve_name("USB Sound Card", client)
        self.assertFalse(found.matched)
        self.assertIn("closely enough", found.reason)


class ReportingTests(unittest.TestCase):
    def test_the_matched_words_are_reported_for_review(self):
        client = Client(response(product("SC1146", manufacturer="Raspberry Pi",
                                        description="RASPBERRY PI ZERO 2 W")))
        found = resolve_name("Pi Zero 2 W", client)
        self.assertIn("ZERO", found.part.matched_terms)

    def test_the_runner_up_and_shortlist_are_reported(self):
        client = Client(response(
            product("BME280", description="BME280 SENSOR"),
            product("BME680", description="SENSOR GAS"),
        ))
        found = resolve_name("BME280 Sensor", client)
        self.assertEqual(found.considered, 2)
        self.assertTrue(all(mpn for mpn, _ in found.candidates))


if __name__ == "__main__":
    unittest.main()
