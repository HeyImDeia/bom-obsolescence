"""Recorder and replay: the real adapter and lookup on saved DigiKey answers and notice texts."""
from http.client import IncompleteRead
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.notice_recording import NotRecorded, NoticeFixtures, record_parts, summarize
from bom_scaffold.lifecycle.pcn_documents import NoticeUnreadable
from bom_scaffold.lifecycle.service import _lookup_digikey
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources
from .test_lifecycle import DuplicateClient, product
from .test_pcn_documents import NOW, PCN_DIR, SUBJECT, PcnClient, ne555p_product, pcn_list


def fixture_reader(url):
    fixture = PCN_DIR / (url.rsplit("/", 1)[1][:-4] + ".txt")
    if not fixture.exists():
        raise NoticeUnreadable("download failed with HTTP 404")
    return fixture.read_text(encoding="utf-8")


def source_batch(client, reader, subject=SUBJECT):
    return DigiKeyLifecycleSources(client, clock=lambda: NOW, read_document=reader)(subject)


def lookup(client, subject=SUBJECT):
    counter = iter(range(100))
    return _lookup_digikey(subject, client, NOW, evidence_id_factory=lambda: f"ev_{next(counter)}")


class RecorderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.fixtures = NoticeFixtures(self.folder)

    def replayed_batch(self, subject=SUBJECT):
        fixtures = NoticeFixtures(self.folder)  # read back from disk, as a later run would
        return source_batch(fixtures.replay_client(), fixtures.read_document, subject)

    def test_round_trip_gives_the_same_source_batch_and_lookup(self):
        client = PcnClient(details=ne555p_product(), pcns=pcn_list("NE555P_pcns.json"))
        expected = source_batch(client, fixture_reader)
        self.assertEqual(len(expected.notices), 4)

        run = record_parts(self.fixtures, [SUBJECT], client, read_document=fixture_reader)

        self.assertEqual((run.recorded, run.stopped), (["NE555P"], None))
        self.assertEqual(self.replayed_batch(), expected)
        self.assertEqual(lookup(NoticeFixtures(self.folder).replay_client()), lookup(client))

    def test_two_change_notice_answers_of_one_part_are_both_kept(self):
        first = {"DigiKeyPartNumber": "A-ND", "ProductChangeNotifications": [{"PcnDescription": "first"}]}
        second = {"DigiKeyPartNumber": "B-ND", "ProductChangeNotifications": [{"PcnDescription": "second"}]}
        self.fixtures.save_part(SUBJECT, [
            {"call": "product_change_notifications", "args": ["A-ND"], "answer": first},
            {"call": "product_change_notifications", "args": ["B-ND"], "answer": second}], NOW)
        client = NoticeFixtures(self.folder).replay_client()
        self.assertEqual(client.product_change_notifications("A-ND"), first)
        self.assertEqual(client.product_change_notifications("B-ND"), second)
        # The part's list file is still the first answer, as for every part recorded so far.
        self.assertEqual(json.loads((self.folder / "NE555P_pcns.json").read_text(encoding="utf-8")), first)

    def test_replay_refuses_what_was_not_recorded_instead_of_asking_digikey(self):
        client = PcnClient(details=ne555p_product(), pcns=pcn_list("NE555P_pcns.json"))
        record_parts(self.fixtures, [SUBJECT], client, read_document=fixture_reader)
        fixtures = NoticeFixtures(self.folder)
        replay = fixtures.replay_client()

        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=AssertionError("a DigiKey request")):
            for unrecorded in (lambda: replay.product_details("LM358DR"), lambda: replay.substitutions("NE555P"),
                               lambda: fixtures.read_document("https://mm.digikey.com/other/PCN1.pdf")):
                with self.assertRaises(NotRecorded):
                    unrecorded()

    def test_every_listed_notice_is_saved_and_a_shared_notice_only_once(self):
        # Twelve notices on the approved host: two more than the adapter reads for a part.
        first, second = part("AAA1", range(12)), part("BBB2", [8, 9, 12, 13])
        read = []

        def reader(url):
            read.append(url)
            return f"Notice text of {url}"

        record_parts(self.fixtures, [first.subject, second.subject], Catalogue(first, second), read_document=reader)

        self.assertEqual(sorted(read), sorted(link(n) for n in range(14)))
        documents = NoticeFixtures(self.folder).documents()
        self.assertEqual(sorted(documents), sorted(link(n) for n in range(14)))
        for address, entry in documents.items():
            self.assertEqual((self.folder / entry["file"]).read_text(encoding="utf-8"), f"Notice text of {address}")
        self.assertEqual(len(list(self.folder.glob("*.txt"))), 14)

    def test_a_notice_that_cannot_be_read_is_recorded_with_its_reason(self):
        too_big, elsewhere = link(1), "https://www.ti.com/lit/PCN9.pdf"
        one = part("AAA1", links=[link(0), too_big, "UNKNOWN", elsewhere])

        def reader(url):
            if url == too_big:
                raise NoticeUnreadable("document is larger than 5 MB")
            return "PCN text"

        client = Catalogue(one)
        expected = source_batch(client, reader, one.subject)
        record_parts(self.fixtures, [one.subject], client, read_document=reader)

        fixtures = NoticeFixtures(self.folder)
        with self.assertRaises(NoticeUnreadable) as caught:
            fixtures.read_document(too_big)
        self.assertEqual(caught.exception.reason, "document is larger than 5 MB")
        self.assertEqual([(n.part, n.link, n.file, n.unreadable) for n in fixtures.listed_notices()], [
            ("AAA1", link(0), "PCN0000.txt", None),
            ("AAA1", too_big, None, "document is larger than 5 MB"),
            ("AAA1", "UNKNOWN", None, "no document link"),
            ("AAA1", elsewhere, None, "link is not on the approved host")])
        self.assertEqual(self.replayed_batch(one.subject), expected)

    def test_a_reader_crash_costs_one_notice_not_the_part(self):
        # A broken download the reader does not turn into NoticeUnreadable must not lose the
        # part: its change-notice call is already spent.
        one = part("AAA1", [0, 1])

        def reader(url):
            if url == link(1):
                raise IncompleteRead(b"")
            return "PCN text"

        run = record_parts(self.fixtures, [one.subject], Catalogue(one), read_document=reader)

        self.assertEqual(run.recorded, ["AAA1"])
        self.assertEqual(NoticeFixtures(self.folder).documents()[link(1)], {"unreadable": "reader failed (IncompleteRead)"})
        self.assertEqual([notice.pcn_number for notice in self.replayed_batch(one.subject).notices],
                         ["Notice 0 24/Feb/2021"])

    def test_the_saved_answers_keep_only_the_fields_that_are_read(self):
        one = part("AAA1", [0], DateLastBuyChance="2027-01-31T00:00:00Z", UnitPrice=0.42,
                   Manufacturer={"Id": 296, "Name": "Texas Instruments"},
                   ProductStatus={"Id": 0, "Status": "Active"}, Parameters=[{"ParameterId": 7, "ValueText": "8-DIP"}])
        one.details["AccountIdUsed"] = 1234567
        one.details["SearchLocaleUsed"] = {"Site": "US", "Currency": "USD"}
        one.details["Product"]["ProductVariations"][0]["MyPricing"] = [{"BreakQuantity": 1, "UnitPrice": 0.31}]
        one.pcns["AccountIdUsed"] = 1234567
        one.pcns["ProductChangeNotifications"][0]["CustomerNote"] = "ours"
        client = Catalogue(one)
        expected = source_batch(client, lambda url: "PCN text", one.subject), lookup(client, one.subject)

        record_parts(self.fixtures, [one.subject], client, read_document=lambda url: "PCN text")

        saved = json.loads((self.folder / "AAA1_digikey.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["calls"][0]["answer"], {"Product": {
            "ManufacturerProductNumber": "AAA1", "Manufacturer": {"Name": "Texas Instruments"},
            "ProductStatus": {"Status": "Active"},
            "ProductUrl": "https://www.digikey.com/en/products/detail/texas-instruments/NE555P/277057",
            "EndOfLife": False, "Discontinued": False, "DateLastBuyChance": "2027-01-31T00:00:00Z",
            "QuantityAvailable": 100, "ProductVariations": [{"DigiKeyProductNumber": "296-AAA1-ND"}]}})
        self.assertEqual(json.loads((self.folder / "AAA1_pcns.json").read_text(encoding="utf-8")), {
            "DigiKeyPartNumber": "296-AAA1-ND", "ProductChangeNotifications": [{
                "DigiKeyPartNumber": "296-AAA1-ND", "PcnChangeDate": "2026-09-02T08:43:00Z", "PcnTypeId": "38",
                "PcnType": "PCN Design/Specification", "PcnDescription": "Notice 0 24/Feb/2021",
                "PcnLink": link(0)}]})
        replay = NoticeFixtures(self.folder).replay_client()
        self.assertEqual((self.replayed_batch(one.subject), lookup(replay, one.subject)), expected)

    def test_a_missing_product_no_notices_and_a_duplicate_part_number_round_trip(self):
        gone, quiet = part("GONE1"), part("QUIET1")
        lm358 = {"kind": "mpn", "value": "LM358DR", "namespace": "Texas Instruments"}
        cases = [
            (gone.subject, Catalogue(gone, fail={"GONE1": DigiKeyNoRecord("digikey_no_record", "No record.")})),
            (quiet.subject, Catalogue(quiet, fail={quiet.number: DigiKeyNoRecord("digikey_no_record", "None.")})),
            (lm358, DuplicateClient(details=product(
                ManufacturerProductNumber="LM358DR", Manufacturer={"Id": 296, "Name": "Texas Instruments"}))),
        ]
        expected = [(source_batch(client, fixture_reader, subject), lookup(client, subject))
                    for subject, client in cases]
        self.assertEqual([len(batch.records) for batch, _ in expected], [0, 2, 1])

        for subject, client in cases:
            record_parts(self.fixtures, [subject], client, read_document=fixture_reader)

        replay = NoticeFixtures(self.folder).replay_client()
        self.assertEqual([(self.replayed_batch(subject), lookup(replay, subject)) for subject, _ in cases], expected)

    def test_recording_stops_before_the_change_notice_limit_and_a_second_run_resumes(self):
        parts = [part(f"PART{n}", [n]) for n in range(4)]
        subjects = [p.subject for p in parts]
        first = Catalogue(*parts, remaining=7)  # DigiKey will answer "6 left", then "5 left".

        run = record_parts(self.fixtures, subjects, first, read_document=lambda url: "PCN text", reserve=5)

        self.assertEqual(first.pcn_calls, [parts[0].number, parts[1].number])
        self.assertEqual((run.recorded, run.left, run.quota.remaining), (["PART0", "PART1"], ["PART2", "PART3"], 5))
        self.assertIn("5 change-notice calls left", run.stopped)

        second = Catalogue(*parts, remaining=50)
        run = record_parts(self.fixtures, subjects, second, read_document=lambda url: "PCN text", reserve=5)

        self.assertEqual((second.detail_calls, second.pcn_calls), (["PART2", "PART3"], [p.number for p in parts[2:]]))
        self.assertEqual((run.already, run.recorded, run.left, run.stopped),
                         (["PART0", "PART1"], ["PART2", "PART3"], [], None))
        self.assertEqual(run.quota.headers["change_notices"], {"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "48"})

    def test_a_failed_digikey_call_is_not_saved_and_a_rate_limit_ends_the_run(self):
        parts = [part("AAA1", [0]), part("BBB2", [1]), part("CCC3", [2])]
        subjects = [p.subject for p in parts]
        client = Catalogue(*parts, fail={parts[0].number: DigiKeyError("digikey_unavailable", "Unavailable."),
                                         parts[1].number: DigiKeyError("digikey_rate_limited", "Limit reached.")})

        run = record_parts(self.fixtures, subjects, client, read_document=lambda url: "PCN text")

        self.assertEqual((run.recorded, run.failed, run.left),
                         ([], {"AAA1": "digikey_unavailable", "BBB2": "digikey_rate_limited"}, ["CCC3"]))
        self.assertIn("digikey_rate_limited", run.stopped)
        self.assertEqual(client.detail_calls, ["AAA1", "BBB2"])
        self.assertEqual(list(self.folder.glob("*_digikey.json")), [])

        run = record_parts(self.fixtures, subjects, Catalogue(*parts), read_document=lambda url: "PCN text")
        self.assertEqual((run.recorded, run.stopped), (["AAA1", "BBB2", "CCC3"], None))

    def test_a_call_budget_and_a_missing_login_stop_the_run_before_a_call(self):
        parts = [part("AAA1", [0]), part("BBB2", [1])]
        subjects = [p.subject for p in parts]
        logged_out = Catalogue(*parts)
        logged_out.can_fetch_pcns = False
        run = record_parts(self.fixtures, subjects, logged_out, read_document=lambda url: "PCN text")
        self.assertEqual((logged_out.detail_calls, run.recorded, run.left), ([], [], ["AAA1", "BBB2"]))
        self.assertIn("login", run.stopped)

        client = Catalogue(*parts)
        run = record_parts(self.fixtures, subjects, client, read_document=lambda url: "PCN text", max_calls=1)
        self.assertEqual((client.pcn_calls, run.recorded, run.left), ([parts[0].number], ["AAA1"], ["BBB2"]))
        self.assertIn("budget", run.stopped)

    def test_the_set_is_listed_and_counted_one_notice_per_document(self):
        design_change, shared, too_long = link(1), link(2), link(3)
        ne555p = part("NE555P", links=[design_change, shared, too_long, "UNKNOWN"])
        other = part("XYZ9", links=[shared], maker="onsemi", ProductStatus={"Id": 1, "Status": "Obsolete"})
        other.pcns["ProductChangeNotifications"][0]["PcnType"] = "PCN Obsolescence/ EOL"
        gone = part("GONE1", maker="Vishay Siliconix")

        def reader(url):
            if url == too_long:
                raise NoticeUnreadable("document has more than 40 pages")
            if url == shared:
                return "Product change notice for the NE555 family and others."
            return (PCN_DIR / "PCN20260326003.1.txt").read_text(encoding="utf-8")

        client = Catalogue(ne555p, other, gone, fail={"GONE1": DigiKeyNoRecord("digikey_no_record", "No record.")})
        record_parts(self.fixtures, [ne555p.subject, other.subject, gone.subject], client, read_document=reader)

        fixtures = NoticeFixtures(self.folder)
        self.assertEqual(
            [(n.address, n.file, n.unreadable, n.layout, n.coverage) for n in fixtures.recorded_notices()], [
                (design_change, "PCN0001.txt", None, "ti_pcn", {"NE555P": "exact"}),
                (shared, "PCN0002.txt", None, "generic", {"NE555P": "family", "XYZ9": "none"}),
                (too_long, None, "document has more than 40 pages", None, {}),
            ])
        self.assertEqual(fixtures.recorded_notices()[1].manufacturers, ("Texas Instruments", "onsemi"))
        self.assertEqual(summarize(fixtures), {
            "parts": 3,
            "parts_by_manufacturer": {"Texas Instruments": 1, "Vishay Siliconix": 1, "onsemi": 1},
            "parts_by_status": {"Active": 1, "Obsolete": 1, "no DigiKey product record": 1},
            "list_entries": 5,
            "notices": 3,
            "duplicates_removed": 1,
            "texts": 2,
            "unreadable_by_reason": {"document has more than 40 pages": 1},
            "entries_without_document": {"no document link": 1},
            "notices_by_manufacturer": {"Texas Instruments": 3, "onsemi": 1},
            "texts_by_layout": {"generic": 1, "ti_pcn": 1},
            "texts_by_manufacturer_and_layout": {"Texas Instruments": {"generic": 1, "ti_pcn": 1},
                                                 "onsemi": {"generic": 1}},
            "notices_by_pcn_type": {"PCN Design/Specification": 3},
            "end_of_life_by_pcn_type": {"notices": 1, "texts": 1},
            "per_part": [
                {"part": "GONE1", "manufacturer": "Vishay Siliconix", "status": "no DigiKey product record",
                 "list_entries": 0, "texts": 0},
                {"part": "NE555P", "manufacturer": "Texas Instruments", "status": "Active",
                 "list_entries": 4, "texts": 2},
                {"part": "XYZ9", "manufacturer": "onsemi", "status": "Obsolete", "list_entries": 1, "texts": 1},
            ],
        })


class RecordedSetTests(unittest.TestCase):
    """The committed recording (tests/data/lifecycle/pcn), replayed with no DigiKey call."""

    def test_recorded_ne555p_runs_through_the_real_lookup_adapter_and_parser(self):
        fixtures = NoticeFixtures(PCN_DIR)
        offline = AssertionError("replay must not reach DigiKey")
        with patch("bom_scaffold.clients.digikey.urlopen", side_effect=offline), \
                patch("bom_scaffold.lifecycle.pcn_documents.build_opener", side_effect=offline):
            batch = source_batch(fixtures.replay_client(), fixtures.read_document)
            outcome = lookup(fixtures.replay_client())

        # NE555P was re-recorded live on 2026-10-12; numbers and dates as in the first recording.
        self.assertEqual([(n.pcn_number, n.record["published_on"], n.record["effective_on"]) for n in batch.notices], [
            ("20260326003.1", "2026-03-27", "2026-06-25"), ("20250212004.1", "2025-02-12", "2025-05-13"),
            ("20210114000.1", "2021-02-24", "2021-05-24"), ("20170310000", "2017-03-31", "2017-07-01")])
        self.assertEqual((batch.failure_codes, batch.records[0]["lifecycle_status"]), ([], "Active"))
        self.assertEqual((outcome["status"], len(outcome["evidence"])), ("complete", 5))

    def test_every_listed_notice_of_a_recorded_part_has_a_text_or_a_reason(self):
        fixtures = NoticeFixtures(PCN_DIR)
        listed = fixtures.listed_notices()
        self.assertIn(SUBJECT, fixtures.subjects())
        self.assertEqual(sorted(notice.file for notice in listed if notice.part == "NE555P"), [
            "PCN20170310000.txt", "PCN20210114000.1.txt", "PCN20250212004.1.txt", "PCN20260326003.1.txt"])
        for notice in listed:
            self.assertTrue((notice.file is None) != (notice.unreadable is None), notice)
            if notice.file:
                self.assertTrue((PCN_DIR / notice.file).is_file(), notice)


def link(number):
    return f"https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/{number}/PCN{number:04}.pdf"


class part:
    """A DigiKey product with a change-notice list, as a fake client serves it."""

    def __init__(self, mpn, notices=(), links=None, maker="Texas Instruments", **product_fields):
        self.subject = {"kind": "mpn", "value": mpn, "namespace": maker}
        self.number = f"296-{mpn}-ND"
        self.details = ne555p_product(**{"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
                                         "ProductVariations": [{"DigiKeyProductNumber": self.number}],
                                         **product_fields})
        links = [link(n) for n in notices] if links is None else links
        self.pcns = {"DigiKeyPartNumber": self.number, "ProductChangeNotifications": [
            {"DigiKeyPartNumber": self.number, "PcnChangeDate": "2026-09-02T08:43:00Z", "PcnTypeId": "38",
             "PcnType": "PCN Design/Specification", "PcnDescription": f"Notice {index} 24/Feb/2021",
             "PcnLink": address} for index, address in enumerate(links)]}


class Catalogue:
    """A fake DigiKey client over several parts.

    `fail` maps a product number to an error. `remaining` is the change-notice quota:
    like the real client, each call reports DigiKey's rate-limit headers to `response_observer`.
    """
    can_fetch_pcns = True
    response_observer = None

    def __init__(self, *parts, fail=None, remaining=None):
        self.parts = {p.subject["value"]: p for p in parts}
        self.fail = fail or {}
        self.remaining = remaining
        self.detail_calls, self.pcn_calls = [], []

    def product_details(self, product_number):
        self.detail_calls.append(product_number)
        if product_number in self.fail:
            raise self.fail[product_number]
        return self.parts[product_number].details

    def product_change_notifications(self, digikey_product_number):
        self.pcn_calls.append(digikey_product_number)
        if self.remaining is not None:
            self.remaining -= 1
            self.response_observer(
                f"https://api.digikey.com/ChangeNotifications/v3/Products/{digikey_product_number}",
                {"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": str(self.remaining), "Content-Type": "json"})
        if digikey_product_number in self.fail:
            raise self.fail[digikey_product_number]
        return next(p.pcns for p in self.parts.values() if p.number == digikey_product_number)


if __name__ == "__main__":
    unittest.main()
