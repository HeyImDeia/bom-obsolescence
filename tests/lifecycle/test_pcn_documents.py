from io import BytesIO
import json
import logging
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from bom_scaffold.clients.digikey import DigiKeyError
from bom_scaffold.lifecycle.evidence_records import validate_records
from bom_scaffold.lifecycle.pcn_classifier import validate_notices
from bom_scaffold.lifecycle.pcn_documents import (
    MAX_BYTES, NoticeUnreadable, PdfReaderMissing, extract_text, fetch_document, mpn_coverage, parse_date,
    parse_notice,
)
from bom_scaffold.lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources
from .test_lifecycle import FakeClient, product


PCN_DIR = Path(__file__).resolve().parents[1] / "data/lifecycle/pcn"
NOW = "2026-09-18T08:00:00+00:00"


def text(name):
    return (PCN_DIR / name).read_text(encoding="utf-8")


def pcn_list(name):
    return json.loads((PCN_DIR / name).read_text(encoding="utf-8"))


class LayoutTests(unittest.TestCase):
    def test_ne555p_dates_come_from_the_pdfs(self):
        expected = {"PCN20170310000.txt": ("20170310000", "2017-03-31", "2017-07-01"),
                    "PCN20210114000.1.txt": ("20210114000.1", "2021-02-24", "2021-05-24"),
                    "PCN20250212004.1.txt": ("20250212004.1", "2025-02-12", "2025-05-13"),
                    "PCN20260326003.1.txt": ("20260326003.1", "2026-03-27", "2026-06-25")}
        for name, fields in expected.items():
            notice = parse_notice(text(name), "NE555P")
            self.assertEqual((notice.pcn_number, notice.published_on, notice.effective_on), fields, name)
            self.assertEqual((notice.layout, notice.coverage), ("ti_pcn", "exact"))
        self.assertEqual(parse_notice(text("PCN20260326003.1.txt"), "NE555P").title, "NE555 Timers Design Change")

    def test_29_page_notice_is_trimmed_to_its_details(self):
        notice = parse_notice(text("PCN20170310000.txt"), "NE555P")
        self.assertTrue(notice.excerpt.startswith("PCN Details Description of Change:"))
        self.assertLessEqual(len(notice.excerpt), 2000)
        self.assertNotIn("CUSTOMER PART NUMBER", notice.excerpt)

    def test_no_change_type_grid_and_no_body_text_lost(self):
        for name in ("PCN20170310000.txt", "PCN20260326003.1.txt", "PCN20171214001.txt"):
            excerpt = parse_notice(text(name), "NE555P").excerpt
            self.assertNotIn("Wafer Bump", excerpt, name)
            self.assertNotIn("Change Type", excerpt, name)
        pdn = parse_notice(text("PCN20171214001.txt"), "LM3914N-1/NOPB")
        self.assertIn("Texas Instruments, Incorporated (TI) is announcing the discontinuance", pdn.excerpt)
        self.assertEqual((pdn.layout, pdn.pcn_number, pdn.published_on, pdn.effective_on),
                         ("ti_pdn", "20171214001", "2017-12-19", "2019-06-19"))

    def test_page_footer_lines_are_removed(self):
        raw = ("PCN Number: 1 PCN Date: March 27, 2026\nTitle: T\nCustomer Contact: X\nPCN Details\n"
               "Description of Change: first half\nTexas Instruments, Incorporated  PCN#1\nsecond half.\n"
               "Product Affected:\nNE555P\n")
        self.assertEqual(parse_notice(raw, "NE555P").excerpt,
                         "PCN Details Description of Change: first half second half.")

    def test_microchip_layout(self):
        notice = parse_notice(text("DSNO-17TVWI575-Final.txt"), "PIC16F84A-04/P")
        self.assertEqual((notice.layout, notice.pcn_number, notice.published_on, notice.effective_on),
                         ("microchip", "DSNO-17TVWI575", "2026-04-11", "2026-05-15"))
        self.assertTrue(notice.excerpt.startswith("Description of Change: Qualification of Microchip"))
        self.assertIn("Estimated First Ship Date", notice.excerpt)
        self.assertNotIn("Timetable Summary", notice.excerpt)
        self.assertTrue(notice.title.startswith("CCB 7364.006 Final Notice"))

    def test_older_microchip_extractions(self):
        # Shapes seen live on 2026-09-18 (DSNO-17TVWI575 initial notice, 2015 label notice).
        split = ("Page\n \n1\n of \n3\nProduct Change Notification\n:\n \nDSNO-17TVWI575\nDate: \n24-Feb-2025\n"
                 "Notification Subject: \nCCB 7364.006 Initial Notice: Qualification of a new\nMicrochip fab.\n"
                 "Affected CPNs: \nx.csv\nDescription of Change:\n \nQualification of a new fab.\n")
        slash = ("Product Change Notification / \nJAON-26TVUR288\nDate: \n23-Sep-2015\nNotification Subject: \n"
                 "CCB 1727 Final Notice: Implement Label and Packing Changes for Microchip products.\n"
                 "Notification Text: \nDescription of Changes:\nImplement Label and Packing Changes.\n")
        first, second = parse_notice(split, "PIC16F84A-04/P"), parse_notice(slash, "PIC16F84A-04/P")
        self.assertEqual((first.layout, first.pcn_number, first.published_on), ("microchip", "DSNO-17TVWI575", "2025-02-24"))
        self.assertEqual(first.title, "CCB 7364.006 Initial Notice: Qualification of a new Microchip fab.")
        self.assertEqual((second.pcn_number, second.published_on), ("JAON-26TVUR288", "2015-09-23"))
        self.assertEqual(second.title, "CCB 1727 Final Notice: Implement Label and Packing Changes for Microchip products.")
        self.assertTrue(second.excerpt.startswith("Description of Changes: Implement"))

    def test_unknown_layout_uses_the_start_and_no_dates(self):
        notice = parse_notice("Some Vendor Notice\nDate: 2026-01-01\n" + "word " * 1000, "ABC123")
        self.assertEqual(notice.layout, "generic")
        self.assertIsNone(notice.published_on)
        self.assertEqual(len(notice.excerpt), 2000)

    def test_dates(self):
        for raw, expected in [("March 31 2017", "2017-03-31"), ("Feb 24, 2021", "2021-02-24"),
                              ("Sept. 3, 2024", "2024-09-03"), ("11-Apr-2026", "2026-04-11"),
                              ("15 May 2026", "2026-05-15"), ("Smarch 1 2020", None), (None, None)]:
            self.assertEqual(parse_date(raw), expected, raw)

    def test_mpn_coverage(self):
        self.assertEqual(mpn_coverage("devices: NE555P, NE555PSR", "NE555P"), "exact")
        self.assertEqual(mpn_coverage("devices: NE555PSR only", "NE555P"), "none")
        self.assertEqual(mpn_coverage("selected PIC16F84A device families", "PIC16F84A-04/P"), "family")
        self.assertEqual(mpn_coverage("PIC16F84A-04/SO only", "PIC16F84A-04/P"), "family")
        self.assertEqual(mpn_coverage("the TI PDIP family", "TIPDIP1"), "none")


class _Response:
    def __init__(self, body=b"%PDF", length=None):
        self.body = BytesIO(body)
        self.headers = {"Content-Length": str(length if length is not None else len(body))}

    def read(self, size):
        return self.body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Opener:
    def __init__(self, result):
        self.result = result
        self.urls = []

    def open(self, request, timeout):
        self.urls.append(request.full_url)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FetchTests(unittest.TestCase):
    URL = "https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/8924/PCN20260326003.1.pdf"

    def fetch(self, result, url=URL):
        opener = _Opener(result)
        with patch("bom_scaffold.lifecycle.pcn_documents.build_opener", return_value=opener):
            try:
                return fetch_document(url), opener.urls
            except NoticeUnreadable as exc:
                return exc.reason, opener.urls

    def test_only_the_approved_host_is_fetched(self):
        for url in ("https://www.ti.com/lit/PCN.pdf", "http://mm.digikey.com/x.pdf", "UNKNOWN",
                    "https://mm.digikey.com.evil.example/x.pdf", "https://user@mm.digikey.com/x.pdf"):
            reason, urls = self.fetch(_Response(), url)
            self.assertEqual((reason, urls), ("link is not on the approved document host", []), url)

    def test_redirects_sizes_and_timeouts_are_per_notice_reasons(self):
        self.assertEqual(self.fetch(_Response(b"%PDF-1.7"))[0], b"%PDF-1.7")
        redirect = HTTPError(self.URL, 302, "Found", {}, None)
        self.assertEqual(self.fetch(redirect)[0], "download was redirected")
        self.assertEqual(self.fetch(_Response(length=MAX_BYTES + 1))[0], "document is larger than 5 MB")
        self.assertEqual(self.fetch(_Response(b"x" * (MAX_BYTES + 1), length=0))[0], "document is larger than 5 MB")
        self.assertEqual(self.fetch(TimeoutError())[0], "download timed out")


class ExtractTests(unittest.TestCase):
    def pdf(self, pages):
        from pypdf import PdfWriter
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=100, height=100)
        out = BytesIO()
        writer.write(out)
        return out.getvalue()

    def reason(self, data):
        logging.getLogger("pypdf").setLevel(logging.ERROR)  # pypdf warns about the non-PDF input
        with self.assertRaises(NoticeUnreadable) as caught:
            extract_text(data)
        return caught.exception.reason

    def test_failures(self):
        self.assertEqual(self.reason(self.pdf(1)), "document has no extractable text")
        self.assertEqual(self.reason(self.pdf(41)), "document has more than 40 pages")
        self.assertEqual(self.reason(b"<html>not a pdf</html>"), "document is not a readable PDF")

    def test_missing_pypdf(self):
        with patch.dict(sys.modules, {"pypdf": None}):
            with self.assertRaises(PdfReaderMissing):
                extract_text(b"%PDF")


def ne555p_product(**overrides):
    return product(**{"ManufacturerProductNumber": "NE555P", "Manufacturer": {"Name": "Texas Instruments"},
                      "ProductUrl": "https://www.digikey.com/en/products/detail/texas-instruments/NE555P/277057",
                      "QuantityAvailable": 100, "ProductVariations": [{"DigiKeyProductNumber": "296-NE555P-ND"}],
                      **overrides})


class PcnClient(FakeClient):
    def product_change_notifications(self, digikey_product_number):
        if isinstance(self.pcns, Exception):
            raise self.pcns
        return self.pcns


SUBJECT = {"kind": "mpn", "value": "NE555P", "namespace": "Texas Instruments"}


class AdapterTests(unittest.TestCase):
    def run_adapter(self, pcns, details=None, subject=SUBJECT, can_fetch_pcns=True, reader=None):
        self.read = []

        def read(url):
            self.read.append(url)
            if reader:
                return reader(url)
            fixture = PCN_DIR / (url.rsplit("/", 1)[1][:-4] + ".txt")
            if not fixture.exists():
                raise NoticeUnreadable("download failed with HTTP 404")
            return fixture.read_text(encoding="utf-8")

        client = PcnClient(details=details or ne555p_product(), pcns=pcns, can_fetch_pcns=can_fetch_pcns)
        return DigiKeyLifecycleSources(client, clock=lambda: NOW, read_document=read)(subject)

    def test_ne555p_four_manufacturer_records_newest_first(self):
        batch = self.run_adapter(pcn_list("NE555P_pcns.json"))
        self.assertEqual(batch.failure_codes, [])
        notices = batch.notices
        self.assertEqual([n.pcn_number for n in notices],
                         ["20260326003.1", "20250212004.1", "20210114000.1", "20170310000"])
        self.assertEqual([n.record["published_on"] for n in notices],
                         ["2026-03-27", "2025-02-12", "2021-02-24", "2017-03-31"])
        first = notices[0]
        self.assertEqual(first.record["effective_on"], "2026-06-25")
        self.assertEqual((first.record["publisher"], first.record["authority"]), ("Texas Instruments", "manufacturer"))
        self.assertTrue(first.record["source_locator"].startswith("https://mm.digikey.com/"))
        self.assertEqual(first.record["limitations"], ["Manufacturer notice retrieved from DigiKey's document host."])
        self.assertEqual(first.pcn_type, "PCN Design/Specification")
        self.assertEqual(first.title, "NE555 Timers Design Change")
        # The records the researcher will validate: DigiKey records plus notice records.
        validate_notices(notices)
        validate_records(type(batch)(records=batch.records + [n.record for n in notices]), DIGIKEY_SOURCE_HOSTS)

    def test_documentless_eol_notice_is_kept_and_counts_as_a_failure(self):
        details = ne555p_product(ManufacturerProductNumber="LM3914N-1/NOPB",
                                 ProductVariations=[{"DigiKeyProductNumber": "LM3914N-1/NOPB-ND"}])
        subject = {"kind": "mpn", "value": "LM3914N-1/NOPB", "namespace": "Texas Instruments"}
        batch = self.run_adapter(pcn_list("LM3914N-1_NOPB_pcns.json"), details=details, subject=subject)
        self.assertEqual([n.pcn_number for n in batch.notices], ["20171214001", "without description"])
        documentless = batch.notices[1]
        self.assertIsNone(documentless.excerpt)
        self.assertEqual((documentless.record["authority"], documentless.record["publisher"]), ("distributor", "DigiKey"))
        self.assertEqual(batch.failure_codes, ["evidence_researcher_tool_failed"])
        self.assertIn("Change notices not read: without description (no document link).", batch.limitations)
        self.assertEqual(len(self.read), 1)
        validate_notices(batch.notices)

    def test_non_approved_host_is_not_fetched(self):
        pcns = pcn_list("NE555P_pcns.json")
        # By description: DigiKey's list order changes between recordings.
        [mold_compound] = [entry for entry in pcns["ProductChangeNotifications"]
                           if entry["PcnDescription"] == "Mold Compound 24/Feb/2021"]
        mold_compound["PcnLink"] = "https://www.ti.com/lit/PCN20210114000.1.pdf"
        batch = self.run_adapter(pcns)
        self.assertEqual(len(batch.notices), 3)
        self.assertNotIn("https://www.ti.com/lit/PCN20210114000.1.pdf", self.read)
        self.assertIn("Change notices not read: Mold Compound 24/Feb/2021 (link is not on the approved host).",
                      batch.limitations)
        self.assertEqual(batch.failure_codes, ["evidence_researcher_tool_failed"])

    def test_family_match_and_failed_downloads_are_named(self):
        batch = self.run_adapter(pcn_list("PIC16F84A-04_P_pcns.json"), subject={
            "kind": "mpn", "value": "PIC16F84A-04/P", "namespace": "Microchip Technology"},
            details=ne555p_product(ManufacturerProductNumber="PIC16F84A-04/P",
                                   Manufacturer={"Name": "Microchip Technology"},
                                   ProductVariations=[{"DigiKeyProductNumber": "PIC16F84A-04/P-ND"}]),
            reader=lambda url: text("DSNO-17TVWI575-Final.txt").replace("PIC16F84A-04/P\n", "")
            if url.endswith("Final.pdf") else (_ for _ in ()).throw(NoticeUnreadable("download timed out")))
        [notice] = batch.notices
        self.assertEqual(notice.record["published_on"], "2026-04-11")
        self.assertIn("The notice names the part family, not the exact MPN.", notice.record["limitations"])
        [line] = [lim for lim in batch.limitations if lim.startswith("Change notices not read")]
        self.assertIn("Mult Dev Fab Location 15/May/2026 (download timed out)", line)
        self.assertLessEqual(len(line), 240)

    def test_budget_keeps_newest_and_names_the_rest(self):
        base = pcn_list("NE555P_pcns.json")["ProductChangeNotifications"]
        pcns = {"DigiKeyPartNumber": "296-NE555P-ND", "ProductChangeNotifications": base * 2}
        batch = self.run_adapter(pcns)
        # 8 records minus status and stock leaves 6 notice slots.
        self.assertEqual(len(batch.records), 2)
        self.assertEqual(len(batch.notices), 6)
        self.assertEqual([n.pcn_number for n in batch.notices][:2], ["20260326003.1", "20260326003.1"])
        self.assertIn("Change notices omitted over the evidence budget: 20170310000; 20170310000.", batch.limitations)
        self.assertEqual(len({n.record["record_id"] for n in batch.notices}), 6)

    def test_search_skipped_without_login_or_notices(self):
        batch = self.run_adapter(pcn_list("NE555P_pcns.json"), can_fetch_pcns=False)
        self.assertEqual((batch.notices, batch.failure_codes), ([], []))
        self.assertIn("PCNs were not searched: no DigiKey user login is configured.", batch.limitations)
        expired = self.run_adapter(DigiKeyError("digikey_pcn_login_expired", "PRIVATE"))
        self.assertEqual(expired.failure_codes, [])
        self.assertIn("PCNs were not searched: the DigiKey user login is missing or expired.", expired.limitations)
        broken = self.run_adapter(DigiKeyError("digikey_unavailable", "PRIVATE"))
        self.assertEqual(broken.failure_codes, ["evidence_researcher_tool_failed"])
        self.assertEqual(len(broken.records), 2)

    def test_missing_pdf_reader_keeps_digikey_records(self):
        def reader(url):
            raise PdfReaderMissing()
        batch = self.run_adapter(pcn_list("NE555P_pcns.json"), reader=reader)
        self.assertEqual((len(batch.records), batch.notices), (2, []))
        self.assertIn("PCN documents were not read: the PDF reader (pypdf) is not installed.", batch.limitations)
        self.assertEqual(len(self.read), 1)


if __name__ == "__main__":
    unittest.main()
