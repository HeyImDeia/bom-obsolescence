"""Discovery mechanics: identifiers, extraction, merge and rank, evidence.

Offline. The source payloads are the ones recorded from DigiKey production and
Nexar, so what is parsed here is what really arrives.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.discovery import (
    PARAMETRIC_RANK,
    SOURCE_DIGIKEY,
    SOURCE_NEXAR,
    SOURCE_PARAMETRIC,
    STOCK_LIMITATION,
    MergedCandidate,
    RawCandidate,
    SourceResult,
    build_candidate,
    build_evidence,
    candidate_id,
    describe_candidate,
    extract_candidates,
    fetch_digikey_crosses,
    fetch_nexar_crosses,
    fetch_product_details,
    filter_options_for_model,
    leaf_category_id,
    merge_and_rank,
    normalize_mpn,
    run_crosses,
)
from tests.support import FakeDigiKey, FakeNexar


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORIGINAL = {"kind": "mpn", "value": "CC2400-RTB1", "namespace": "Texas Instruments"}


class _Clock:
    """A clock the test moves by hand, for the day-scale freshness rules."""

    def __init__(self) -> None:
        self.now = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def _details(*, quantity: int, status: str = "Active") -> dict:
    return {
        "Product": {
            "ManufacturerProductNumber": "CC2500-RTB1",
            "Manufacturer": {"Name": "Texas Instruments"},
            "ProductStatus": {"Status": status},
            "QuantityAvailable": quantity,
            "ProductUrl": "https://www.digikey.com/en/products/detail/CC2500-RTB1",
            "Parameters": [{"ParameterText": "Package / Case", "ValueText": "32-VFQFN"}],
        }
    }


def fixture(*parts: str) -> dict:
    return json.loads((FIXTURES.joinpath(*parts)).read_text(encoding="utf-8"))


def raw(
    mpn: str,
    *,
    manufacturer: str = "Maker",
    source: str = SOURCE_DIGIKEY,
    substitute_type: str | None = None,
    quantity: int | None = None,
    specs: list[tuple[str, str]] | None = None,
) -> RawCandidate:
    return RawCandidate(
        mpn=mpn,
        manufacturer=manufacturer,
        source=source,
        retrieved_at="2026-09-18T12:00:00+00:00",
        substitute_type=substitute_type,
        quantity_available=quantity,
        specifications=specs or [],
    )


class IdentifierTests(unittest.TestCase):
    def test_candidate_id_is_deterministic(self) -> None:
        first = candidate_id(ORIGINAL, "CC2500-RTB1", "Texas Instruments")
        second = candidate_id(ORIGINAL, " cc2500-rtb1 ", "texas instruments")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("cand_"))

    def test_candidate_id_separates_different_proposals(self) -> None:
        self.assertNotEqual(
            candidate_id(ORIGINAL, "CC2500-RTB1", "Texas Instruments"),
            candidate_id(ORIGINAL, "CC2540F256RHAR", "Texas Instruments"),
        )

    def test_candidate_id_depends_on_the_original(self) -> None:
        other = {"kind": "mpn", "value": "CC2500-RTB1", "namespace": "Texas Instruments"}
        self.assertNotEqual(
            candidate_id(ORIGINAL, "X", "Maker"), candidate_id(other, "X", "Maker")
        )

    def test_packaging_suffixes_normalise_but_the_raw_string_survives(self) -> None:
        self.assertEqual(normalize_mpn("CC2400-RTB1-ND"), normalize_mpn("cc2400-rtb1"))
        merged = MergedCandidate(mpn="CC2400-RTB1-ND", manufacturer="TI", records=[raw("x")])
        self.assertEqual(merged.mpn, "CC2400-RTB1-ND")

    def test_punctuated_part_numbers_keep_their_punctuation(self) -> None:
        self.assertEqual(normalize_mpn("MCP23S17-E/SS"), "mcp23s17-e/ss")
        self.assertEqual(normalize_mpn("CONREVSMA003.031"), "conrevsma003.031")


class ExtractionTests(unittest.TestCase):
    def result(self, source: str, payload: dict) -> SourceResult:
        return SourceResult(
            source=source,
            query={},
            status="ok",
            raw=payload,
            retrieved_at="2026-09-18T12:00:00+00:00",
        )

    def test_reads_real_digikey_substitutes(self) -> None:
        payload = fixture("digikey", "substitutions_populated.json")

        candidates = extract_candidates(self.result(SOURCE_DIGIKEY, payload))

        self.assertEqual(len(candidates), 52)
        first = candidates[0]
        self.assertTrue(first.mpn)
        self.assertTrue(first.manufacturer)
        self.assertTrue(first.substitute_type)

    def test_reads_real_nexar_similar_parts(self) -> None:
        payload = fixture("nexar", "similar_parts_cc2400_rtb1.json")

        candidates = extract_candidates(self.result(SOURCE_NEXAR, payload))

        self.assertEqual(
            [item.mpn for item in candidates],
            ["CC2640F128RGZT", "CC2650F128RGZT", "CC2540F256RHAR"],
        )
        self.assertTrue(all(item.specifications for item in candidates))
        self.assertTrue(all(item.manufacturer == "Texas Instruments" for item in candidates))

    def test_reads_real_parametric_products(self) -> None:
        payload = fixture("digikey", "keyword_search_parametric.json")

        candidates = extract_candidates(self.result(SOURCE_PARAMETRIC, payload))

        self.assertTrue(candidates)
        self.assertTrue(all(item.source == SOURCE_PARAMETRIC for item in candidates))
        self.assertEqual(candidates[0].rank, PARAMETRIC_RANK)

    def test_an_empty_or_failed_source_yields_nothing(self) -> None:
        empty = SourceResult(source=SOURCE_DIGIKEY, query={}, status="empty")
        failed = SourceResult(
            source=SOURCE_NEXAR, query={}, status="failed", error_code="nexar_unavailable"
        )
        self.assertEqual(extract_candidates(empty), [])
        self.assertEqual(extract_candidates(failed), [])

    def test_leaf_category_is_the_deepest_child(self) -> None:
        details = fixture("digikey", "product_details.json")
        self.assertEqual(leaf_category_id(details), (879, "RF Transceiver ICs"))

    def test_filter_options_flatten_for_the_model(self) -> None:
        payload = fixture("digikey", "category_filter_options.json")

        options = filter_options_for_model(payload)

        self.assertEqual(len(options), 21)
        self.assertTrue(all(option["parameter_id"] for option in options))
        self.assertTrue(all(option["values"] for option in options))
        # The scale that forces pruning before the model sees this.
        self.assertGreater(max(len(option["values"]) for option in options), 200)


class RankingTests(unittest.TestCase):
    def merge(self, *records: RawCandidate):
        return merge_and_rank(records, original_mpn="CC2400-RTB1")

    def test_substitute_type_sets_the_order(self) -> None:
        merged, _ = self.merge(
            raw("D-SIMILAR", substitute_type="Similar"),
            raw("A-UPGRADE", substitute_type="Upgrade"),
            raw("B-DIRECT", substitute_type="Direct"),
            raw("C-PARAM-EQ", substitute_type="Parametric Equivalent"),
        )
        self.assertEqual(
            [item.mpn for item in merged],
            ["B-DIRECT", "C-PARAM-EQ", "A-UPGRADE", "D-SIMILAR"],
        )

    def test_parametric_hits_rank_below_every_substitute_type(self) -> None:
        merged, _ = self.merge(
            raw("FOUND-BY-SEARCH", source=SOURCE_PARAMETRIC),
            raw("WEAKEST-CROSS", substitute_type="Similar"),
        )
        self.assertEqual([item.mpn for item in merged], ["WEAKEST-CROSS", "FOUND-BY-SEARCH"])

    def test_nexar_similar_parts_rank_as_similar(self) -> None:
        merged, _ = self.merge(
            raw("NEXAR-ONE", source=SOURCE_NEXAR),
            raw("UPGRADE-ONE", substitute_type="Upgrade"),
            raw("PARAM-ONE", source=SOURCE_PARAMETRIC),
        )
        self.assertEqual(
            [item.mpn for item in merged], ["UPGRADE-ONE", "NEXAR-ONE", "PARAM-ONE"]
        )

    def test_variations_of_one_part_become_one_candidate(self) -> None:
        # DigiKey lists a row per variation, with quantities that differ.
        merged, _ = self.merge(
            raw("KGM15ACG1H330FT", substitute_type="Upgrade", quantity=96000),
            raw("KGM15ACG1H330FT", substitute_type="Upgrade", quantity=3255),
            raw("KGM15ACG1H330FT", substitute_type="Upgrade", quantity=None),
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].quantity_available, 96000)

    def test_the_best_claim_wins_when_sources_disagree(self) -> None:
        merged, _ = self.merge(
            raw("SAME-PART", substitute_type="Similar"),
            raw("SAME-PART", substitute_type="Direct"),
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].rank, 1)

    def test_found_by_lists_every_source_that_saw_it(self) -> None:
        merged, _ = self.merge(
            raw("SAME-PART", substitute_type="Direct"),
            raw("SAME-PART", source=SOURCE_NEXAR),
            raw("SAME-PART", source=SOURCE_PARAMETRIC),
        )
        self.assertEqual(
            merged[0].found_by, [SOURCE_DIGIKEY, SOURCE_PARAMETRIC, SOURCE_NEXAR]
        )

    def test_the_original_is_never_its_own_replacement(self) -> None:
        merged, _ = self.merge(
            raw("CC2400-RTB1", substitute_type="Direct"),
            raw("CC2500-RTB1", substitute_type="Direct"),
        )
        self.assertEqual([item.mpn for item in merged], ["CC2500-RTB1"])

    def test_the_cap_applies_after_ordering(self) -> None:
        weak = [raw(f"SIMILAR-{i}", substitute_type="Similar") for i in range(10)]
        strong = raw("THE-DIRECT-ONE", substitute_type="Direct")

        merged, dropped = self.merge(*weak, strong)

        self.assertEqual(len(merged), 8)
        self.assertEqual(dropped, 3)
        self.assertEqual(merged[0].mpn, "THE-DIRECT-ONE")

    def test_ranking_ignores_stock(self) -> None:
        # Distributor stock never proves technical fit, so it cannot promote.
        merged, _ = self.merge(
            raw("IN-STOCK-SIMILAR", substitute_type="Similar", quantity=999_999),
            raw("NO-STOCK-DIRECT", substitute_type="Direct", quantity=0),
        )
        self.assertEqual(merged[0].mpn, "NO-STOCK-DIRECT")

    def test_real_substitutes_collapse_to_fewer_candidates(self) -> None:
        payload = fixture("digikey", "substitutions_populated.json")
        records = extract_candidates(
            SourceResult(
                source=SOURCE_DIGIKEY,
                query={},
                status="ok",
                raw=payload,
                retrieved_at="2026-09-18T12:00:00+00:00",
            )
        )

        merged, dropped = merge_and_rank(records, original_mpn="GRM1885C1H330GA01D")

        self.assertEqual(len(merged), 8)
        self.assertGreater(dropped, 0)
        self.assertEqual(merged[0].rank, min(item.rank for item in merged))


class EvidenceTests(unittest.TestCase):
    def merged(self, **kwargs) -> MergedCandidate:
        record = raw("CC2500-RTB1", manufacturer="Texas Instruments", **kwargs)
        return MergedCandidate(
            mpn="CC2500-RTB1", manufacturer="Texas Instruments", records=[record]
        )

    def test_every_record_is_dated_and_attributed(self) -> None:
        evidence = build_evidence(
            self.merged(substitute_type="Direct", quantity=1200, specs=[("Package", "QFN")])
        )

        self.assertTrue(evidence)
        for record in evidence:
            self.assertTrue(record["evidence_id"].startswith("ev_"))
            self.assertEqual(record["subject"]["value"], "CC2500-RTB1")
            self.assertEqual(record["retrieved_at"], "2026-09-18T12:00:00+00:00")
            self.assertTrue(record["source_locator"])
            self.assertTrue(record["publisher"])
            self.assertIsNone(record["published_on"])
            self.assertIsNone(record["effective_on"])

    def test_a_spec_claim_names_the_attribute_and_value(self) -> None:
        evidence = build_evidence(self.merged(specs=[("Package / Case", "8-SOIC")]))
        claims = [record["claim"] for record in evidence]
        self.assertIn('DigiKey lists Package / Case = "8-SOIC"', claims)

    def test_stock_is_its_own_record_and_says_it_is_not_compatibility(self) -> None:
        evidence = build_evidence(self.merged(quantity=1200))
        stock = [r for r in evidence if STOCK_LIMITATION in r["limitations"]]
        self.assertEqual(len(stock), 1)
        self.assertIn("1200", stock[0]["claim"])

    def test_a_placeholder_never_becomes_a_claim(self) -> None:
        # DigiKey writes a dash where nothing is published. A live run turned
        # that into 'DigiKey lists Frequency = "-"', which reads as a claim
        # about the part. The attribute should simply be absent.
        evidence = build_evidence(
            self.merged(specs=[("Frequency", "-"), ("Package / Case", "32-VFQFN")])
        )

        claims = [record["claim"] for record in evidence]
        self.assertNotIn('DigiKey lists Frequency = "-"', claims)
        self.assertFalse([claim for claim in claims if "Frequency" in claim])
        self.assertTrue([claim for claim in claims if "32-VFQFN" in claim])

    def test_a_placeholder_in_product_details_is_dropped_too(self) -> None:
        details = {
            "Product": {
                "ProductUrl": "https://www.digikey.com/x",
                "Parameters": [
                    {"ParameterText": "Frequency", "ValueText": "-"},
                    {"ParameterText": "Data Rate (Max)", "ValueText": "1Mbps"},
                ],
            }
        }

        claims = [record["claim"] for record in build_evidence(self.merged(), details=details)]

        self.assertFalse([claim for claim in claims if "Frequency" in claim])
        self.assertTrue([claim for claim in claims if "1Mbps" in claim])

    def test_lifecycle_comes_from_product_details(self) -> None:
        details = fixture("digikey", "product_details.json")

        evidence = build_evidence(self.merged(), details=details)

        claims = " ".join(record["claim"] for record in evidence)
        self.assertIn("Not For New Designs", claims)

    def test_product_details_parameters_become_evidence(self) -> None:
        details = fixture("digikey", "product_details.json")

        evidence = build_evidence(self.merged(), details=details)

        spec_records = [r for r in evidence if r["claim"].startswith("DigiKey lists ")]
        self.assertGreaterEqual(len(spec_records), 10)

    def test_evidence_ids_are_stable_and_unique(self) -> None:
        first = build_evidence(self.merged(specs=[("Package", "QFN")], quantity=5))
        second = build_evidence(self.merged(specs=[("Package", "QFN")], quantity=5))

        self.assertEqual(
            [r["evidence_id"] for r in first], [r["evidence_id"] for r in second]
        )
        self.assertEqual(
            len({r["evidence_id"] for r in first}), len(first), "ids must not repeat"
        )

    def test_candidate_record_uses_the_contract_field_names(self) -> None:
        merged = self.merged(substitute_type="Direct")
        evidence = build_evidence(merged)

        candidate = build_candidate(
            merged, original=ORIGINAL, reason=describe_candidate(merged), evidence=evidence
        )

        self.assertEqual(
            sorted(candidate),
            [
                "candidate_id",
                "evidence_ids",
                "original",
                "proposed",
                "reason",
                "specifications",
            ],
        )
        self.assertEqual(candidate["proposed"]["kind"], "mpn")
        self.assertEqual(
            candidate["evidence_ids"], [r["evidence_id"] for r in evidence]
        )

    def test_the_template_reason_claims_nothing(self) -> None:
        reason = describe_candidate(self.merged(substitute_type="Direct"))
        for word in ("approved", "suitable replacement", "drop-in", "guaranteed"):
            self.assertNotIn(word, reason.casefold())


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)

    def test_a_missing_client_never_reaches_the_network(self) -> None:
        result = fetch_digikey_crosses(None, self.cache, "CC2400-RTB1")

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, "w4_live_calls_disabled")

    def test_a_second_call_is_served_from_cache(self) -> None:
        client = FakeDigiKey(substitutions=fixture("digikey", "substitutions_populated.json"))

        first = fetch_digikey_crosses(client, self.cache, "GRM1885C1H330GA01D")
        second = fetch_digikey_crosses(client, self.cache, "GRM1885C1H330GA01D")

        self.assertEqual(len(client.calls), 1, "the second call must not hit the source")
        self.assertFalse(first.from_cache)
        self.assertTrue(second.from_cache)
        self.assertEqual(second.raw, first.raw)

    def test_an_empty_answer_is_empty_not_failed(self) -> None:
        client = FakeDigiKey(substitutions=fixture("digikey", "substitutions.json"))

        result = fetch_digikey_crosses(client, self.cache, "CC2400-RTB1")

        self.assertEqual(result.status, "empty")
        self.assertFalse(result.failed)

    def test_a_cached_answer_survives_without_a_client(self) -> None:
        client = FakeDigiKey(substitutions=fixture("digikey", "substitutions_populated.json"))
        fetch_digikey_crosses(client, self.cache, "GRM1885C1H330GA01D")

        offline = fetch_digikey_crosses(None, self.cache, "GRM1885C1H330GA01D")

        self.assertEqual(offline.status, "ok")
        self.assertTrue(offline.from_cache)

    def test_the_nexar_limit_is_part_of_the_key(self) -> None:
        client = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))

        fetch_nexar_crosses(client, self.cache, "CC2400-RTB1", "Texas Instruments", limit=1)
        fetch_nexar_crosses(client, self.cache, "CC2400-RTB1", "Texas Instruments", limit=3)

        self.assertEqual(len(client.calls), 2)

    def test_a_stock_figure_is_refetched_the_next_day(self) -> None:
        # ProductDetails carries specifications and stock in one payload. It is
        # cached as stock, the strictest rule, so the quantity in the evidence
        # can never be a month old.
        clock = _Clock()
        cache = W4Cache(":memory:", now=clock)
        self.addCleanup(cache.close)
        client = FakeDigiKey(product_details=_details(quantity=1200))

        first = fetch_product_details(client, cache, "CC2500-RTB1")
        clock.advance(hours=23)
        same_day = fetch_product_details(client, cache, "CC2500-RTB1")
        clock.advance(hours=2)
        next_day = fetch_product_details(client, cache, "CC2500-RTB1")

        self.assertEqual(first.status, "ok")
        self.assertTrue(same_day.from_cache, "within the day the cache answers")
        self.assertFalse(next_day.from_cache, "past a day the source is asked again")
        self.assertEqual(len(client.calls), 2)

    def test_a_stale_quantity_never_reaches_the_evidence(self) -> None:
        # The bug this guards: cached for 30 days as specs, a month-old
        # quantity would have been published as a current stock claim.
        clock = _Clock()
        cache = W4Cache(":memory:", now=clock)
        self.addCleanup(cache.close)
        client = FakeDigiKey(product_details=_details(quantity=1200))
        fetch_product_details(client, cache, "CC2500-RTB1")

        clock.advance(days=8)
        client._product_details = _details(quantity=0)
        refetched = fetch_product_details(client, cache, "CC2500-RTB1")

        merged = MergedCandidate(
            mpn="CC2500-RTB1",
            manufacturer="Texas Instruments",
            records=[raw("CC2500-RTB1", manufacturer="Texas Instruments")],
        )
        stock = [
            record
            for record in build_evidence(merged, details=refetched.raw)
            if STOCK_LIMITATION in record["limitations"]
        ]
        self.assertEqual(len(stock), 1)
        self.assertIn("0 units", stock[0]["claim"])

    def test_both_sources_are_asked_together(self) -> None:
        digikey = FakeDigiKey(substitutions=fixture("digikey", "substitutions.json"))
        nexar = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))

        results = run_crosses(
            cache=self.cache,
            mpn="CC2400-RTB1",
            manufacturer="Texas Instruments",
            digikey_client=digikey,
            nexar_client=nexar,
        )

        self.assertEqual({result.source for result in results}, {SOURCE_DIGIKEY, SOURCE_NEXAR})
        self.assertEqual(len(digikey.calls), 1)
        self.assertEqual(len(nexar.calls), 1)


if __name__ == "__main__":
    unittest.main()
