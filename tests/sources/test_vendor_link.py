"""The vendor-link path through the coordinator, end to end and offline.

A BOM row whose only identifier is a retail product link is read, named, and
matched against DigiKey. The page reader and the catalogue client are doubles,
so nothing opens a socket: the point here is what the coordinator does with
what they return.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.parse import urlsplit

from bom_scaffold.clients.digikey import DigiKeyError
from bom_scaffold.bom.ingestion import declared_fields, ingest_bom, prepare_identity
from bom_scaffold.integration import VendorSources, coordinate_bom
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.sources.fetch import VendorFetchError, VendorPage
from tests.support import RAW, by_line_id

AMAZON = "https://www.amazon.com/dp/B00IRVQ0F8"
OTHER = "https://www.amazon.com/dp/B07GBZ4Q68"
THIRD = "https://www.amazon.com/dp/B07GBZ4Q69"
ADAFRUIT = "https://www.adafruit.com/product/2223"

OG_TITLE = ('<html><head><meta property="og:title" content="{}"></head>'
            '<body>x</body></html>')


def page(html, url=AMAZON):
    return VendorPage(
        url=url, final_url=url, host=urlsplit(url).hostname or "", text=html,
        status_code=200, content_type="text/html",
        retrieved_at="2026-10-12T00:00:00+00:00",
    )


class Fetcher:
    """Page reader double: canned pages by URL, or one failure for every URL."""

    def __init__(self, pages=None, error=None):
        self.pages = dict(pages or {})
        self.error = error
        self.fetched = []

    def fetch(self, url):
        self.fetched.append(url)
        answer = self.pages.get(url, self.error)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"the fetcher has no page for {url}")
        return answer


class Catalogue:
    """DigiKey double serving both the keyword search and the lifecycle lookup."""

    def __init__(self, products=(), *, search_error=None, status="Active"):
        self.products = list(products)
        self.search_error = search_error
        self.status = status
        self.searches = []
        self.product_calls = []

    def keyword_search(self, keywords, **kwargs):
        self.searches.append(keywords)
        if self.search_error is not None:
            raise self.search_error
        return {"ExactMatches": [], "Products": list(self.products)}

    def product_details(self, product_number, manufacturer_id=None):
        self.product_calls.append(product_number)
        return {"Product": {
            "ManufacturerProductNumber": product_number,
            "Manufacturer": {"Name": "Bosch Sensortec"},
            "ProductStatus": {"Status": self.status},
            "ProductUrl": f"https://www.digikey.com/en/products/detail/{product_number}",
            "ProductVariations": [{"DigiKeyProductNumber": f"{product_number}-ND"}],
        }}

    can_fetch_pcns = False


def product(mpn, manufacturer="Bosch Sensortec", description=None):
    return {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Id": 1, "Name": manufacturer},
        "Description": {"ProductDescription": description or mpn, "DetailedDescription": ""},
        "ProductUrl": f"https://www.digikey.com/en/products/detail/{mpn}",
    }


class Researcher:
    """Evidence Researcher double that adds nothing and asks for nothing."""

    def invoke(self, request):
        return {
            "status": "complete",
            "value": {"findings": [], "conflicts": [], "missing_information": [],
                      "limitations": [], "unresolved_questions": [],
                      "identity_mismatches": []},
            "issues": [], "evidence": [],
        }


LISTING = "Temperature humidity pressure sensor breakout board"
# A retail sheet: the link is the only identifier, and a quantity column so the
# table is read as a BOM at all.
HEADER = "Manufacturer,Manufacturer Part Number,Description,Source URL,Qty\n"
# An engineering sheet, shaped like the one the other integration tests use.
MPN_HEADER = "Manufacturer,Manufacturer Part Number,Qty\n"


def listing(url):
    """A retail row: no manufacturer, no part number, just a product link."""
    return f',,"{LISTING}",{url},1\n'


def engineered(mpn):
    """A row W2 resolves from its own part number."""
    return f"Bosch,{mpn},1\n"


def run_bom(rows, *, fetcher, catalogue, header=HEADER, vendor_sources=True):
    """Coordinate a BOM written from ``rows`` through the vendor path."""
    configure_evidence_researcher(Researcher())
    sources = VendorSources(fetcher, catalogue) if vendor_sources else None
    try:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bom.csv"
            path.write_text(header + "".join(rows), encoding="utf-8")
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=catalogue,
            ):
                return coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                }, vendor_sources=sources, alternative_finder=lambda request: None)
    finally:
        configure_evidence_researcher(None)


def codes(run):
    return [issue["code"] for issue in run["issues"]]


def issue_codes(part):
    return [issue["code"] for issue in part["identity"]["issues"]]


class ResolvedFromLinkTests(unittest.TestCase):
    def test_a_retail_row_is_resolved_from_its_product_link(self):
        catalogue = Catalogue([product("BME280", description="SENSOR HUMIDITY BME280")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        part = run["parts"][0]
        self.assertEqual(part["identity"]["value"]["state"], "resolved")
        self.assertEqual(part["identity"]["value"]["selected"]["value"], "BME280")
        self.assertEqual(part["identity"]["value"]["selected"]["namespace"], "Bosch Sensortec")
        self.assertEqual(catalogue.searches, ["BME280 breakout"])

    def test_the_proposed_identity_is_tagged_with_its_confidence(self):
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        selected = run["parts"][0]["identity"]["value"]["selected"]
        self.assertEqual(selected["confidence"], 0.5)
        self.assertIn("vendor_name_match", issue_codes(run["parts"][0]))

    def test_a_confirmed_identity_carries_no_confidence(self):
        # The field marks a proposal; an identity from the BOM must not gain it.
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        observed = run["parts"][0]["identity"]["value"]["observed"]
        self.assertTrue(all("confidence" not in item for item in observed))

    def test_the_subject_handed_to_the_lookup_carries_no_confidence(self):
        # The confidence describes the identity record, not the part, and a
        # subject is validated and compared field for field downstream.
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        part = run["parts"][0]
        self.assertIn("confidence", part["identity"]["value"]["selected"])
        self.assertEqual(catalogue.product_calls, ["BME280"])
        self.assertEqual(
            part["lifecycle"]["value"]["subject"],
            {"kind": "mpn", "value": "BME280", "namespace": "Bosch Sensortec"},
        )

    def test_the_evidence_researcher_validator_accepts_the_proposed_identity(self):
        # --full-checks sends the subject to the model; its validator refuses
        # unknown fields and compares subjects for equality.
        from bom_scaffold.bom.ingestion import lookup_subject
        from bom_scaffold.lifecycle.evidence_records import validate_request

        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        subject = lookup_subject(run["parts"][0]["identity"])
        validate_request({
            "subject": subject,
            "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
            "known_evidence": [], "questions": ["Is this part obsolete?"],
        })

    def test_the_lifecycle_lookup_runs_on_the_proposed_part(self):
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        self.assertEqual(catalogue.product_calls, ["BME280"])
        # A light check reports itself as partial: the notices were not read.
        self.assertEqual(run["parts"][0]["lifecycle"]["value"]["risk_level"], "Low")

    def test_the_page_identifier_is_evidence_and_never_a_part_number(self):
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        part = run["parts"][0]
        page_records = [
            record for record in part["evidence"]
            if record["subject"]["kind"] == "other"
        ]
        self.assertEqual(len(page_records), 1)
        self.assertEqual(page_records[0]["subject"]["value"], "B00IRVQ0F8")
        self.assertEqual(page_records[0]["subject"]["namespace"], "Amazon")
        # The ASIN must never be carried as a part number anywhere in the run.
        for record in part["evidence"]:
            if record["subject"]["kind"] == "mpn":
                self.assertNotEqual(record["subject"]["value"], "B00IRVQ0F8")
        self.assertNotEqual(part["identity"]["value"]["selected"]["value"], "B00IRVQ0F8")

    def test_the_page_and_the_match_are_both_carried_as_evidence(self):
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        publishers = {record["publisher"] for record in run["parts"][0]["evidence"]}
        self.assertEqual(publishers, {"Amazon", "DigiKey"})


class LeftUnresolvedTests(unittest.TestCase):
    def test_a_page_that_names_nothing_leaves_the_line_unresolved(self):
        catalogue = Catalogue([product("BME280")])
        fetcher = Fetcher({AMAZON: page("<html><body>nothing</body></html>")})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        part = run["parts"][0]
        self.assertNotEqual(part["identity"]["value"]["state"], "resolved")
        self.assertIn("vendor_page_no_mpn", issue_codes(part))
        self.assertEqual(catalogue.searches, [])

    def test_a_name_that_matches_no_catalogue_entry_leaves_it_unresolved(self):
        catalogue = Catalogue([])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("Remove Before Flight Tag"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        part = run["parts"][0]
        self.assertNotEqual(part["identity"]["value"]["state"], "resolved")
        self.assertIn("vendor_page_no_mpn", issue_codes(part))
        self.assertIn("Remove Before Flight Tag", part["identity"]["value"]["explanation"])

    def test_the_page_is_still_recorded_when_no_part_number_was_found(self):
        catalogue = Catalogue([])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("Remove Before Flight Tag"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        subjects = [record["subject"] for record in run["parts"][0]["evidence"]]
        self.assertIn({"kind": "other", "value": "B00IRVQ0F8", "namespace": "Amazon"}, subjects)

    def test_a_line_without_a_product_link_never_reads_a_page(self):
        # Four distinct part numbers, as in the other integration tests: the
        # column mapper needs a sheet's worth of evidence to accept the header.
        catalogue = Catalogue([product("BME280")])
        fetcher = Fetcher({})
        run = run_bom(
            [engineered(mpn) for mpn in ("LM2904DR", "TL072CDR", "NE5532DR", "LM358DR")],
            fetcher=fetcher, catalogue=catalogue, header=MPN_HEADER,
        )
        self.assertEqual(len(run["parts"]), 4)
        self.assertEqual(run["parts"][0]["identity"]["value"]["state"], "resolved")
        self.assertEqual(fetcher.fetched, [])
        self.assertEqual(catalogue.searches, [])
        self.assertTrue(all("vendor_page_no_mpn" not in issue_codes(p) for p in run["parts"]))

    def test_a_run_with_no_links_never_builds_the_vendor_sources(self):
        catalogue = Catalogue([product("BME280")])
        with mock.patch(
            "bom_scaffold.integration._default_vendor_sources"
        ) as sources:
            run = run_bom([engineered("BME280")], fetcher=Fetcher({}),
                          catalogue=catalogue, header=MPN_HEADER, vendor_sources=False)
        sources.assert_not_called()
        self.assertEqual(len(run["parts"]), 1)


class ServiceGuardTests(unittest.TestCase):
    def test_two_failures_from_one_host_stop_asking_that_host(self):
        blocked = VendorFetchError("vendor_host_blocked", "The host refused the request.")
        fetcher = Fetcher(error=blocked)
        catalogue = Catalogue([product("BME280")])
        run = run_bom([listing(AMAZON), listing(OTHER), listing(THIRD)],
                      fetcher=fetcher, catalogue=catalogue)
        self.assertEqual(len(fetcher.fetched), 2)
        last = run["parts"][2]
        skipped = [i for i in last["identity"]["issues"] if i["code"] == "service_unavailable"]
        self.assertEqual(len(skipped), 1)
        self.assertIn("Vendor sources (www.amazon.com)", skipped[0]["message"])
        self.assertIn("vendor_host_blocked", skipped[0]["message"])
        (stopped,) = [i for i in run["issues"] if i["code"] == "service_stopped"]
        self.assertIn("Vendor sources (www.amazon.com)", stopped["message"])
        self.assertEqual(run["status"], "partial")

    def test_one_blocked_host_does_not_stop_another(self):
        # A site that refuses us is not a reason to stop reading every other one.
        blocked = VendorFetchError("vendor_host_blocked", "The host refused the request.")
        fetcher = Fetcher({
            AMAZON: blocked,
            OTHER: blocked,
            ADAFRUIT: page(OG_TITLE.format("BME280 breakout"), ADAFRUIT),
        })
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        run = run_bom([listing(AMAZON), listing(OTHER), listing(ADAFRUIT)],
                      fetcher=fetcher, catalogue=catalogue)
        self.assertEqual(fetcher.fetched, [AMAZON, OTHER, ADAFRUIT])
        resolved = [p for p in run["parts"] if p["identity"]["value"]["state"] == "resolved"]
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["identity"]["value"]["selected"]["value"], "BME280")
        stopped = [i["message"] for i in run["issues"] if i["code"] == "service_stopped"]
        self.assertTrue(any("www.amazon.com" in message for message in stopped))
        self.assertFalse(any("adafruit.com" in message for message in stopped))

    def test_a_digikey_outage_in_the_search_is_counted_against_digikey(self):
        catalogue = Catalogue([], search_error=DigiKeyError(
            "digikey_rate_limited", "DigiKey's request limit was reached."))
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout")),
                           OTHER: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON), listing(OTHER)],
                      fetcher=fetcher, catalogue=catalogue)
        self.assertIn("digikey_rate_limited",
                      [i["code"] for i in run["parts"][0]["identity"]["issues"]])
        (stopped,) = [i for i in run["issues"] if i["code"] == "service_stopped"]
        self.assertIn("DigiKey", stopped["message"])

    def test_a_search_outage_does_not_stop_the_page_from_being_recorded(self):
        catalogue = Catalogue([], search_error=DigiKeyError(
            "digikey_unavailable", "DigiKey is not answering."))
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        run = run_bom([listing(AMAZON)], fetcher=fetcher, catalogue=catalogue)
        subjects = [record["subject"] for record in run["parts"][0]["evidence"]]
        self.assertIn({"kind": "other", "value": "B00IRVQ0F8", "namespace": "Amazon"}, subjects)

    def test_missing_credentials_do_not_crash_the_run(self):
        catalogue = Catalogue([product("BME280")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        failure = DigiKeyError("digikey_configuration_missing", "DIGIKEY_CLIENT_ID is not configured.")
        configure_evidence_researcher(Researcher())
        try:
            with TemporaryDirectory() as folder:
                path = Path(folder) / "bom.csv"
                path.write_text(HEADER + f',,"{LISTING}",{AMAZON}\n', encoding="utf-8")
                with mock.patch(
                    "bom_scaffold.integration._default_vendor_sources", side_effect=failure,
                ), mock.patch(
                    "bom_scaffold.lifecycle.service._default_digikey_client",
                    return_value=catalogue,
                ):
                    run = coordinate_bom(str(path), {
                        "scope": "replacement", "requirements": [], "source_notes": "",
                    }, alternative_finder=lambda request: None)
        finally:
            configure_evidence_researcher(None)
        self.assertEqual(len(run["parts"]), 1)
        self.assertIn("digikey_configuration_missing", issue_codes(run["parts"][0]))
        self.assertEqual(fetcher.fetched, [])


class MalformedIdentityTests(unittest.TestCase):
    """The plan's other entry condition: an identity that produced no value."""

    def line_with_url(self, url=AMAZON):
        from tests.support import accepted, make_line
        return make_line(["Source URL"], [url], [accepted("part_url")])

    def test_a_failed_identity_with_a_link_is_still_read(self):
        from bom_scaffold.integration import (
            ServiceGuard, _VendorRuntime, _needs_vendor_lookup,
            _resolve_from_vendor_url,
        )

        failed = {"status": "failed", "value": None, "issues": [], "evidence": []}
        self.assertTrue(_needs_vendor_lookup(failed))
        catalogue = Catalogue([product("BME280", description="BME280 SENSOR")])
        fetcher = Fetcher({AMAZON: page(OG_TITLE.format("BME280 breakout"))})
        runtime = _VendorRuntime(VendorSources(fetcher, catalogue))
        line = self.line_with_url()

        result = _resolve_from_vendor_url(failed, line, runtime, ServiceGuard())

        self.assertEqual(result["value"]["state"], "resolved")
        self.assertEqual(result["value"]["selected"]["value"], "BME280")
        self.assertEqual(result["value"]["line_id"], line["line_id"])
        self.assertEqual(result["value"]["observed"], [])
        self.assertIn("vendor_name_match", [i["code"] for i in result["issues"]])

    def test_a_resolved_identity_is_not_offered_to_the_vendor_path(self):
        from bom_scaffold.integration import _needs_vendor_lookup

        resolved = {
            "status": "complete",
            "value": {"state": "resolved", "selected": {"kind": "mpn", "value": "X", "namespace": "Y"}},
            "issues": [], "evidence": [],
        }
        self.assertFalse(_needs_vendor_lookup(resolved))

    def test_an_ambiguous_identity_the_lookup_can_settle_is_left_alone(self):
        # A DigiKey product URL gives W2 an MPN with no manufacturer; W3 settles
        # that. Reading DigiKey's own page instead would only earn a 403.
        from bom_scaffold.integration import _needs_vendor_lookup

        settleable = {
            "status": "complete",
            "value": {
                "state": "ambiguous", "selected": None,
                "candidates": [{"kind": "mpn", "value": "BME280", "namespace": None}],
            },
            "issues": [{"kind": "uncertainty", "code": "manufacturer_not_observed",
                        "message": "No manufacturer.", "scope": "line:x"}],
            "evidence": [],
        }
        self.assertFalse(_needs_vendor_lookup(settleable))


class DefaultSourcesTests(unittest.TestCase):
    def test_the_default_sources_share_w3s_client_and_one_cache(self):
        from bom_scaffold import integration

        integration._default_vendor_sources.cache_clear()
        self.addCleanup(integration._default_vendor_sources.cache_clear)
        client = Catalogue([])
        with mock.patch.object(integration, "SourcesCache") as cache, \
             mock.patch.object(integration, "digikey_client", return_value=client):
            sources = integration._default_vendor_sources()
        self.assertIs(sources.client, client)
        self.assertEqual(cache.call_count, 1)
        self.assertIsInstance(sources.fetcher.cache, mock.MagicMock)


class VendorLinkFixtureTests(unittest.TestCase):
    """The dedicated vendor-link fixture.

    The public BOM corpus has no product links, so it cannot guard
    ``bom_scaffold/sources/``: this small hand-made file stands in for the retail
    sheets that path exists for, and pins what ingestion does with a link before any
    page is read.
    """

    @classmethod
    def setUpClass(cls):
        outcome = ingest_bom(str(RAW / "vendor_links.csv"))
        cls.lines = by_line_id(outcome["value"])
        cls.fields = {line_id: declared_fields(line) for line_id, line in cls.lines.items()}

    def test_the_links_are_read_as_links_and_never_as_part_numbers(self):
        self.assertEqual(self.fields["vendor_links.csv#2"]["part_url"],
                         "https://www.amazon.com/dp/B00IRVQ0F8")
        self.assertEqual(self.fields["vendor_links.csv#3"]["part_url"],
                         "https://www.digikey.com/en/products/detail/bosch-sensortec/BMX055/4509176")
        self.assertIsNone(self.fields["vendor_links.csv#4"]["part_url"])
        for line_id, fields in self.fields.items():
            with self.subTest(line=line_id):
                self.assertNotIn("part_identifier", fields)

    def test_a_retail_link_is_left_to_the_vendor_path(self):
        # An Amazon link names a product, not a part number: nothing is invented here.
        identity = prepare_identity(self.lines["vendor_links.csv#2"], [])
        self.assertEqual(identity["value"]["state"], "unresolved")
        self.assertEqual(identity["value"]["candidates"], [])
        self.assertNotIn("identifier_from_url", {i["code"] for i in identity["issues"]})

    def test_a_digikey_link_still_yields_only_a_candidate(self):
        identity = prepare_identity(self.lines["vendor_links.csv#3"], [])
        self.assertEqual(identity["value"]["state"], "ambiguous")
        self.assertIn("identifier_from_url", {i["code"] for i in identity["issues"]})
        self.assertEqual(identity["value"]["candidates"][0]["value"], "BMX055")
        self.assertIsNone(identity["value"]["selected"])


if __name__ == "__main__":
    unittest.main()
