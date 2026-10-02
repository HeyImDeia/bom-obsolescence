"""The W4 response cache: keys, freshness per operation, and concurrency.

Offline. A controllable clock stands in for real time so the day-scale TTLs can
be tested without waiting.
"""
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bom_scaffold.alternatives.cache import (
    CACHE_TTL_SECONDS,
    FAILURE_TTL_SECONDS,
    CachedResponse,
    W4Cache,
    default_cache_path,
    normalize_query,
    ttl_seconds,
)


FIXTURES = Path(__file__).resolve().parent / "fixtures"
START = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class CacheTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.cache = W4Cache(":memory:", now=self.clock)
        self.addCleanup(self.cache.close)


class NormalisationTests(unittest.TestCase):
    def test_case_and_whitespace_fold_to_one_key(self) -> None:
        self.assertEqual(
            normalize_query("  CC2400-RTB1 "), normalize_query("cc2400-rtb1")
        )

    def test_inner_whitespace_is_collapsed(self) -> None:
        self.assertEqual(
            normalize_query("0.1uF   50V"), normalize_query("0.1uF 50V")
        )

    def test_different_parts_keep_different_keys(self) -> None:
        self.assertNotEqual(
            normalize_query("CC2400-RTB1"), normalize_query("CC2400-RTB1T")
        )

    def test_a_mapping_is_canonicalised_by_key(self) -> None:
        # The same keyword search written in a different order is one entry.
        first = {"keywords": "capacitor", "category_id": 3, "filters": {2049: ["a1"]}}
        second = {"filters": {2049: ["a1"]}, "category_id": 3, "keywords": "capacitor"}
        self.assertEqual(normalize_query(first), normalize_query(second))

    def test_list_order_is_significant(self) -> None:
        # Filter order is the caller's choice, but two different selections
        # must not collide.
        self.assertNotEqual(normalize_query(["a", "b"]), normalize_query(["b", "c"]))

    def test_request_arguments_belong_in_the_key(self) -> None:
        # A recording made for one match must never be replayed to a caller
        # asking for ten, so the limit is part of the key, not just the MPN.
        one = {"mpn": "CC2400-RTB1", "manufacturer": "Texas Instruments", "limit": 1}
        ten = {"mpn": "CC2400-RTB1", "manufacturer": "Texas Instruments", "limit": 10}
        self.assertNotEqual(normalize_query(one), normalize_query(ten))

    def test_manufacturer_is_part_of_the_key(self) -> None:
        self.assertNotEqual(
            normalize_query({"mpn": "X", "manufacturer": "Murata"}),
            normalize_query({"mpn": "X", "manufacturer": "Yageo"}),
        )

    def test_slashes_and_dots_survive(self) -> None:
        key = normalize_query("MCP23S17-E/SS")
        self.assertIn("mcp23s17-e/ss", key)


class TtlTests(unittest.TestCase):
    def test_documented_freshness_per_operation(self) -> None:
        day = 24 * 60 * 60
        self.assertEqual(CACHE_TTL_SECONDS["stock"], day)
        self.assertEqual(CACHE_TTL_SECONDS["specs"], 30 * day)
        self.assertEqual(CACHE_TTL_SECONDS["crosses"], 30 * day)
        self.assertEqual(CACHE_TTL_SECONDS["filter_options"], 90 * day)
        self.assertEqual(FAILURE_TTL_SECONDS, 10 * 60)

    def test_a_failure_is_short_lived_whatever_the_operation(self) -> None:
        for operation in CACHE_TTL_SECONDS:
            with self.subTest(operation=operation):
                self.assertEqual(
                    ttl_seconds(operation, "failed"), FAILURE_TTL_SECONDS
                )

    def test_an_unknown_operation_is_refused(self) -> None:
        with self.assertRaises(ValueError) as caught:
            ttl_seconds("crosses_typo", "ok")
        self.assertIn("crosses_typo", str(caught.exception))


class RoundTripTests(CacheTestCase):
    def test_a_stored_response_comes_back_unchanged(self) -> None:
        payload = json.loads(
            (FIXTURES / "digikey" / "substitutions_populated.json").read_text(
                encoding="utf-8"
            )
        )
        self.cache.put(
            "digikey", "crosses", "GRM1885C1H330GA01D", status="ok", payload=payload
        )

        entry = self.cache.get("digikey", "crosses", "GRM1885C1H330GA01D")

        self.assertIsInstance(entry, CachedResponse)
        self.assertEqual(entry.payload, payload)
        self.assertEqual(entry.status, "ok")
        self.assertIsNone(entry.error_code)

    def test_a_miss_is_none(self) -> None:
        self.assertIsNone(self.cache.get("digikey", "crosses", "NOTHING-STORED"))

    def test_retrieved_at_is_iso_8601_with_a_timezone(self) -> None:
        entry = self.cache.put("nexar", "crosses", "CC2400-RTB1", status="empty")

        self.assertEqual(entry.retrieved_at, START.isoformat())
        self.assertIsNotNone(datetime.fromisoformat(entry.retrieved_at).tzinfo)

    def test_an_empty_answer_is_stored_as_a_real_result(self) -> None:
        # An empty search is not a failed one, and must not be retried as if
        # it were: it keeps the full operation TTL.
        self.cache.put("nexar", "crosses", "CONREVSMA003.031", status="empty")
        self.clock.advance(days=20)

        entry = self.cache.get("nexar", "crosses", "CONREVSMA003.031")

        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, "empty")
        self.assertIsNone(entry.payload)

    def test_a_failure_keeps_its_error_code(self) -> None:
        self.cache.put(
            "nexar",
            "crosses",
            "CC2400-RTB1",
            status="failed",
            error_code="nexar_quota_exceeded",
        )

        entry = self.cache.get("nexar", "crosses", "CC2400-RTB1")

        self.assertTrue(entry.is_failure)
        self.assertEqual(entry.error_code, "nexar_quota_exceeded")

    def test_writing_again_replaces_the_answer(self) -> None:
        self.cache.put("digikey", "specs", "X", status="failed", error_code="boom")
        self.cache.put("digikey", "specs", "X", status="ok", payload={"Product": {}})

        entry = self.cache.get("digikey", "specs", "X")

        self.assertEqual(entry.status, "ok")
        self.assertIsNone(entry.error_code)

    def test_an_unknown_status_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.cache.put("digikey", "specs", "X", status="maybe")

    def test_an_unknown_operation_is_refused_on_write(self) -> None:
        with self.assertRaises(ValueError):
            self.cache.put("digikey", "guesswork", "X", status="ok")


class KeyIsolationTests(CacheTestCase):
    def test_sources_do_not_collide(self) -> None:
        self.cache.put("digikey", "crosses", "CC2400-RTB1", status="ok", payload={"a": 1})
        self.cache.put("nexar", "crosses", "CC2400-RTB1", status="ok", payload={"b": 2})

        self.assertEqual(
            self.cache.get("digikey", "crosses", "CC2400-RTB1").payload, {"a": 1}
        )
        self.assertEqual(
            self.cache.get("nexar", "crosses", "CC2400-RTB1").payload, {"b": 2}
        )

    def test_a_different_limit_is_a_different_entry(self) -> None:
        one = {"mpn": "CC2400-RTB1", "manufacturer": "Texas Instruments", "limit": 1}
        ten = {"mpn": "CC2400-RTB1", "manufacturer": "Texas Instruments", "limit": 10}
        self.cache.put("nexar", "crosses", one, status="ok", payload={"matches": 1})

        self.assertEqual(self.cache.get("nexar", "crosses", one).payload, {"matches": 1})
        self.assertIsNone(
            self.cache.get("nexar", "crosses", ten),
            "a one-match recording must not answer a ten-match request",
        )

    def test_selected_filters_are_part_of_the_key(self) -> None:
        unfiltered = {"keywords": "", "category_id": 879}
        filtered = {"keywords": "", "category_id": 879, "filters": {306: ["73260"]}}
        self.cache.put("digikey", "parametric", unfiltered, status="ok", payload={"n": 5179})

        self.assertIsNone(self.cache.get("digikey", "parametric", filtered))

    def test_operations_do_not_collide(self) -> None:
        self.cache.put("digikey", "crosses", "X", status="ok", payload={"a": 1})
        self.cache.put("digikey", "specs", "X", status="ok", payload={"b": 2})

        self.assertEqual(self.cache.get("digikey", "specs", "X").payload, {"b": 2})

    def test_one_category_serves_every_part_in_it(self) -> None:
        # Filter options are keyed by leaf category, not by part, so the
        # second part of a category costs nothing.
        self.cache.put(
            "digikey", "filter_options", 879, status="ok", payload={"filters": 21}
        )

        self.assertIsNotNone(self.cache.get("digikey", "filter_options", 879))
        self.assertIsNone(self.cache.get("digikey", "filter_options", 37))


class FreshnessTests(CacheTestCase):
    def store(self, operation: str, status: str = "ok") -> None:
        self.cache.put("digikey", operation, "X", status=status, payload={"v": 1})

    def test_stock_goes_stale_after_a_day(self) -> None:
        self.store("stock")
        self.clock.advance(hours=23)
        self.assertIsNotNone(self.cache.get("digikey", "stock", "X"))

        self.clock.advance(hours=2)
        self.assertIsNone(self.cache.get("digikey", "stock", "X"))

    def test_specs_and_crosses_last_a_month(self) -> None:
        for operation in ("specs", "crosses"):
            with self.subTest(operation=operation):
                self.clock.now = START
                self.store(operation)
                self.clock.advance(days=29)
                self.assertIsNotNone(self.cache.get("digikey", operation, "X"))

                self.clock.advance(days=2)
                self.assertIsNone(self.cache.get("digikey", operation, "X"))

    def test_filter_options_last_a_quarter(self) -> None:
        self.store("filter_options")
        self.clock.advance(days=89)
        self.assertIsNotNone(self.cache.get("digikey", "filter_options", "X"))

        self.clock.advance(days=2)
        self.assertIsNone(self.cache.get("digikey", "filter_options", "X"))

    def test_a_failure_is_retried_after_ten_minutes(self) -> None:
        self.cache.put(
            "nexar", "crosses", "X", status="failed", error_code="nexar_unavailable"
        )
        self.clock.advance(minutes=9)
        self.assertIsNotNone(self.cache.get("nexar", "crosses", "X"))

        self.clock.advance(minutes=2)
        self.assertIsNone(self.cache.get("nexar", "crosses", "X"))

    def test_an_unreadable_timestamp_is_never_fresh(self) -> None:
        self.cache.put(
            "digikey", "specs", "X", status="ok", payload={}, retrieved_at="whenever"
        )
        self.assertIsNone(self.cache.get("digikey", "specs", "X"))

    def test_purge_removes_only_stale_rows(self) -> None:
        self.cache.put("digikey", "stock", "old", status="ok", payload={})
        self.cache.put("digikey", "filter_options", "young", status="ok", payload={})
        self.clock.advance(days=2)

        self.assertEqual(self.cache.purge_expired(), 1)
        self.clock.now = START
        self.assertIsNone(self.cache.get("digikey", "stock", "old"))
        self.assertIsNotNone(self.cache.get("digikey", "filter_options", "young"))


class PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "nested" / "w4_cache.sqlite3"

    def test_entries_survive_reopening(self) -> None:
        clock = Clock()
        with W4Cache(self.path, now=clock) as cache:
            cache.put("digikey", "crosses", "CC2400-RTB1", status="ok", payload={"a": 1})

        self.assertTrue(self.path.exists())
        with W4Cache(self.path, now=clock) as reopened:
            entry = reopened.get("digikey", "crosses", "CC2400-RTB1")
        self.assertEqual(entry.payload, {"a": 1})

    def test_default_path_follows_the_environment(self) -> None:
        with mock.patch.dict(os.environ, {"W4_CACHE_PATH": str(self.path)}), mock.patch(
            "bom_scaffold.alternatives.cache.load_environment"
        ) as loader:
            self.assertEqual(default_cache_path(), self.path)
            loader.assert_called_once_with()
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "bom_scaffold.alternatives.cache.load_environment"
        ):
            self.assertEqual(default_cache_path().name, "w4_cache.sqlite3")


class ConcurrencyTests(CacheTestCase):
    def test_threads_may_share_one_cache(self) -> None:
        # The crosses stage queries DigiKey and Nexar at the same time.
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                for step in range(20):
                    key = f"part-{index}-{step}"
                    self.cache.put(
                        "digikey", "crosses", key, status="ok", payload={"i": index}
                    )
                    entry = self.cache.get("digikey", "crosses", key)
                    assert entry is not None and entry.payload == {"i": index}
            except BaseException as exc:  # noqa: BLE001 - reported to the test
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
