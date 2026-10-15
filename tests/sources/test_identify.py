"""Reading a product name out of a retail page, and never a part number.

Offline: every case is a recorded page shape, matching what the live probe found
(Amazon puts the name in <title>, Adafruit and AliExpress in og:title, Adafruit
also in JSON-LD).
"""
import dataclasses
import unittest

from bom_scaffold.bom.identity_rules import mpn_shaped
from bom_scaffold.sources.fetch import VendorPage
from bom_scaffold.sources.identify import (
    VendorIdentity,
    clean_product_name,
    identify_html,
    identify_page,
)

AMAZON_URL = "https://www.amazon.com/dp/B00IRVQ0F8"
ADAFRUIT_URL = "https://www.adafruit.com/product/2223"
ALIEXPRESS_URL = "https://www.aliexpress.com/item/32589775433.html"


def page(html, url=AMAZON_URL):
    return VendorPage(
        url=url, final_url=url, host="www.amazon.com", text=html,
        status_code=200, content_type="text/html", retrieved_at="2026-10-12T00:00:00+00:00",
    )


def document(head="", script="", title=None):
    parts = ["<html><head>", head]
    if script:
        parts.append(f'<script type="application/ld+json">{script}</script>')
    if title is not None:
        parts.append(f"<title>{title}</title>")
    parts.append("</head><body>x</body></html>")
    return "".join(parts)


class ProductNameTests(unittest.TestCase):
    def test_og_title_names_the_part(self):
        html = document(head='<meta property="og:title" content="BME280 I2C or SPI Temperature Humidity Pressure Sensor">')
        found = identify_html(html, ADAFRUIT_URL)
        self.assertEqual(found.product_name, "BME280 I2C or SPI Temperature Humidity Pressure Sensor")
        self.assertEqual(found.source_field, "og:title")

    def test_json_ld_beats_og_title(self):
        script = '{"@type":"Product","name":"BME280 Sensor Breakout"}'
        html = document(
            head='<meta property="og:title" content="BME280 Sensor Breakout | Adafruit">',
            script=script,
        )
        found = identify_html(html, ADAFRUIT_URL)
        self.assertEqual(found.product_name, "BME280 Sensor Breakout")
        self.assertEqual(found.source_field, "json-ld")

    def test_json_ld_inside_a_graph_is_read(self):
        script = ('{"@context":"https://schema.org","@graph":['
                  '{"@type":"WebSite","name":"Adafruit Industries"},'
                  '{"@type":"Product","name":"Pi Zero 2 W"}]}')
        found = identify_html(document(script=script), ADAFRUIT_URL)
        self.assertEqual(found.product_name, "Pi Zero 2 W")

    def test_json_ld_that_is_a_list_is_read(self):
        script = '[{"@type":"BreadcrumbList","name":"Shop"},{"@type":"Product","name":"USB Sound Card"}]'
        found = identify_html(document(script=script), ADAFRUIT_URL)
        self.assertEqual(found.product_name, "USB Sound Card")

    def test_a_site_node_is_not_mistaken_for_the_product(self):
        script = '{"@type":"WebSite","name":"Adafruit Industries"}'
        found = identify_html(document(script=script), ADAFRUIT_URL)
        self.assertIsNone(found.product_name)

    def test_broken_json_ld_falls_through_to_the_next_source(self):
        html = document(
            head='<meta property="og:title" content="Pi Zero 2 W">',
            script='{"@type":"Product","name":',
        )
        found = identify_html(html, ADAFRUIT_URL)
        self.assertEqual(found.product_name, "Pi Zero 2 W")
        self.assertEqual(found.source_field, "og:title")

    def test_the_title_tag_is_the_last_resort(self):
        found = identify_html(document(title="Remove Before Flight Tag"), ADAFRUIT_URL)
        self.assertEqual(found.product_name, "Remove Before Flight Tag")
        self.assertEqual(found.source_field, "<title>")

    def test_a_page_with_no_name_still_reports_its_host(self):
        found = identify_html("<html><body>nothing</body></html>", ADAFRUIT_URL)
        self.assertIsNone(found.product_name)
        self.assertEqual(found.source_field, "")
        self.assertEqual(found.host, "www.adafruit.com")

    def test_entities_are_decoded(self):
        html = document(head='<meta property="og:title" content="Connector &amp; 2&#215;5 Header">')
        self.assertEqual(
            identify_html(html, ADAFRUIT_URL).product_name, "Connector & 2×5 Header",
        )


class AmazonTitleTests(unittest.TestCase):
    def test_the_marketplace_prefix_and_trailing_category_are_removed(self):
        html = document(title="Amazon.com: BME280 Breakout : Electronics")
        self.assertEqual(
            identify_html(html, AMAZON_URL).product_name, "BME280 Breakout",
        )

    def test_the_marketplace_keyword_tail_is_cut(self):
        # Amazon's <title> is the name followed by a stuffed keyword tail.
        html = document(title=(
            "SABRENT USB External Stereo Sound Card Adapter, Plug & Play (AU-MMSA) "
            "| USB audio adapter; no drivers needed; for Windows & Mac; 3.5mm jacks"
        ))
        self.assertEqual(
            identify_html(html, AMAZON_URL).product_name,
            "SABRENT USB External Stereo Sound Card Adapter, Plug & Play (AU-MMSA)",
        )

    def test_a_short_name_before_a_bar_is_left_alone(self):
        html = document(title="BME280 | Adafruit")
        self.assertEqual(identify_html(html, AMAZON_URL).product_name, "BME280 | Adafruit")

    def test_a_spaced_colon_in_a_part_number_survives(self):
        html = document(title="Micron MT41K256M16HA-125:E DDR3 SDRAM")
        self.assertEqual(
            identify_html(html, AMAZON_URL).product_name,
            "Micron MT41K256M16HA-125:E DDR3 SDRAM",
        )

    def test_a_localised_prefix_is_removed(self):
        html = document(title="Amazon.co.uk: Pi Zero 2 W")
        self.assertEqual(identify_html(html, AMAZON_URL).product_name, "Pi Zero 2 W")


class PlaceholderTests(unittest.TestCase):
    def test_a_cloudflare_interstitial_is_not_a_product_name(self):
        html = document(head='<meta property="og:title" content="Just a moment...">',
                        title="Attention Required! | Cloudflare")
        found = identify_html(html, AMAZON_URL)
        self.assertIsNone(found.product_name)

    def test_a_robot_check_is_not_a_product_name(self):
        html = document(title="Robot Check")
        self.assertIsNone(identify_html(html, AMAZON_URL).product_name)

    def test_a_bare_hostname_is_not_a_product_name(self):
        self.assertIsNone(clean_product_name("amazon.com", "Amazon"))

    def test_an_empty_name_is_not_a_product_name(self):
        for value in ("", "   ", "a"):
            with self.subTest(value=value):
                self.assertIsNone(clean_product_name(value, None))

    def test_a_real_name_is_kept(self):
        self.assertEqual(
            clean_product_name("  SparkFun  BME280  Breakout  ", None),
            "SparkFun BME280 Breakout",
        )


class VendorIdentifierTests(unittest.TestCase):
    def test_an_amazon_link_yields_its_asin_as_a_vendor_identifier(self):
        found = identify_html(document(), AMAZON_URL)
        self.assertEqual(found.site, "Amazon")
        self.assertEqual(found.vendor_identifier, "B00IRVQ0F8")

    def test_the_asin_is_uppercased_because_links_are_written_any_case(self):
        found = identify_html(document(), "https://www.amazon.com/dp/b00irvq0f8")
        self.assertEqual(found.vendor_identifier, "B00IRVQ0F8")

    def test_an_aliexpress_item_id_is_read(self):
        found = identify_html(document(), ALIEXPRESS_URL)
        self.assertEqual(found.site, "AliExpress")
        self.assertEqual(found.vendor_identifier, "32589775433")

    def test_an_adafruit_product_number_is_read(self):
        found = identify_html(document(), ADAFRUIT_URL)
        self.assertEqual(found.site, "Adafruit")
        self.assertEqual(found.vendor_identifier, "2223")

    def test_a_host_without_a_rule_is_still_read(self):
        found = identify_html(document(title="Pimoroni Display Pack 2.0"),
                              "https://shop.pimoroni.com/products/display-pack")
        self.assertIsNone(found.site)
        self.assertIsNone(found.vendor_identifier)
        self.assertEqual(found.product_name, "Pimoroni Display Pack 2.0")

    def test_a_gp_product_link_is_read_too(self):
        found = identify_html(document(), "https://www.amazon.com/gp/product/B07GBZ4Q68")
        self.assertEqual(found.vendor_identifier, "B07GBZ4Q68")


class NeverAPartNumberTests(unittest.TestCase):
    """The guard the whole design rests on: an ASIN looks enough like an MPN."""

    def test_an_asin_would_pass_the_part_number_rule(self):
        # If this ever fails, the trap this module avoids has moved.
        self.assertTrue(mpn_shaped("B00IRVQ0F8"))

    def test_nothing_in_the_result_is_presented_as_a_part_number(self):
        fields = {item.name for item in dataclasses.fields(VendorIdentity)}
        self.assertEqual(
            fields & {"mpn", "part_number", "manufacturer_part_number", "digikey_part_number"},
            set(),
        )

    def test_the_identifier_is_never_used_as_the_name(self):
        found = identify_html(document(), AMAZON_URL)
        self.assertIsNone(found.product_name)
        self.assertEqual(found.source_field, "")
        self.assertEqual(found.vendor_identifier, "B00IRVQ0F8")


class RawEvidenceTests(unittest.TestCase):
    def test_the_source_fields_are_kept_for_the_evidence_trail(self):
        html = document(
            head='<meta property="og:title" content="BME280 Breakout">'
                 '<link rel="canonical" href="https://www.adafruit.com/product/2652">',
            title="Adafruit BME280 Breakout",
        )
        found = identify_html(html, ADAFRUIT_URL)
        self.assertEqual(found.raw["og:title"], "BME280 Breakout")
        self.assertEqual(found.raw["title"], "Adafruit BME280 Breakout")
        self.assertEqual(found.canonical_url, "https://www.adafruit.com/product/2652")

    def test_the_first_og_title_wins_when_a_page_repeats_it(self):
        html = document(head='<meta property="og:title" content="First">'
                             '<meta property="og:title" content="Second">')
        self.assertEqual(identify_html(html, ADAFRUIT_URL).og_title, "First")


class PageTests(unittest.TestCase):
    def test_a_fetched_page_is_identified_from_its_final_url(self):
        fetched = page(document(title="Amazon.com: Pi Zero 2 W : Electronics"))
        found = identify_page(fetched)
        self.assertEqual(found.product_name, "Pi Zero 2 W")
        self.assertEqual(found.host, "www.amazon.com")


if __name__ == "__main__":
    unittest.main()
