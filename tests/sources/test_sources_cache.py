"""The vendor page cache: keys, freshness, and the states a fetch can leave."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from bom_scaffold.sources.cache import (
    FAILURE_TTL_SECONDS,
    SourcesCache,
    TTL_SECONDS,
    default_cache_path,
    ttl_seconds,
)

URL = "https://www.amazon.com/dp/B00IRVQ0F8"


def cache_at(moment):
    return SourcesCache(":memory:", now=lambda: moment)


class TtlTests(unittest.TestCase):
    def test_each_kind_has_its_own_freshness(self):
        self.assertEqual(ttl_seconds("page", "ok"), TTL_SECONDS["page"])
        self.assertEqual(ttl_seconds("robots", "ok"), TTL_SECONDS["robots"])
        self.assertLess(TTL_SECONDS["robots"], TTL_SECONDS["page"])

    def test_a_failure_is_always_short_lived(self):
        self.assertEqual(ttl_seconds("page", "failed"), FAILURE_TTL_SECONDS)

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            ttl_seconds("nonsense", "ok")


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.moment = datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc)
        self.cache = cache_at(self.moment)

    def tearDown(self):
        self.cache.close()

    def test_an_absent_key_answers_none(self):
        self.assertIsNone(self.cache.get("page", URL))

    def test_a_body_round_trips_with_its_final_url(self):
        self.cache.put("page", URL, status="ok", body="<html/>",
                       final_url="https://www.amazon.com/dp/OTHER")
        entry = self.cache.get("page", URL)
        self.assertEqual(entry.body, "<html/>")
        self.assertEqual(entry.final_url, "https://www.amazon.com/dp/OTHER")
        self.assertFalse(entry.is_failure)

    def test_page_and_robots_do_not_collide(self):
        self.cache.put("page", URL, status="ok", body="page")
        self.cache.put("robots", URL, status="ok", body="robots")
        self.assertEqual(self.cache.get("page", URL).body, "page")
        self.assertEqual(self.cache.get("robots", URL).body, "robots")

    def test_urls_differing_only_in_case_are_different_keys(self):
        self.cache.put("page", URL, status="ok", body="upper")
        other = URL.replace("/dp/B00IRVQ0F8", "/dp/b00irvq0f8")
        self.cache.put("page", other, status="ok", body="lower")
        self.assertEqual(self.cache.get("page", URL).body, "upper")
        self.assertEqual(self.cache.get("page", other).body, "lower")

    def test_a_second_write_replaces_the_first(self):
        self.cache.put("page", URL, status="failed", error_code="vendor_fetch_failed")
        self.cache.put("page", URL, status="ok", body="<html/>")
        self.assertEqual(self.cache.get("page", URL).body, "<html/>")

    def test_an_unknown_status_is_refused(self):
        with self.assertRaises(ValueError):
            self.cache.put("page", URL, status="maybe", body="x")

    def test_an_unreadable_timestamp_is_never_fresh(self):
        self.cache.put("page", URL, status="ok", body="x", retrieved_at="not a date")
        self.assertIsNone(self.cache.get("page", URL))

    def test_purging_drops_only_the_stale_rows(self):
        self.cache.put("page", URL, status="ok", body="x")
        self.cache.put("robots", "https://www.amazon.com/robots.txt", status="ok", body="")
        self.cache.put("robots", "https://example.com/robots.txt", status="ok", body="")
        self.cache._now = lambda: self.moment + timedelta(days=2)
        self.assertEqual(self.cache.purge_expired(), 2)   # both robots files
        self.assertIsNotNone(self.cache.get("page", URL))

    def test_a_failure_is_stored_but_fresh_only_briefly(self):
        self.cache.put("page", URL, status="failed", error_code="vendor_host_blocked")
        entry = self.cache.get("page", URL)
        self.assertTrue(entry.is_failure)
        self.assertEqual(entry.error_code, "vendor_host_blocked")
        self.cache._now = lambda: self.moment + timedelta(seconds=FAILURE_TTL_SECONDS + 1)
        self.assertIsNone(self.cache.get("page", URL))


class PathTests(unittest.TestCase):
    def test_the_default_filename_is_the_vendor_one(self):
        with mock.patch.dict(os.environ, {"SOURCES_CACHE_PATH": ""}, clear=False):
            self.assertEqual(default_cache_path().name, "sources_cache.sqlite3")

    def test_the_environment_overrides_the_filename(self):
        with mock.patch.dict(
            os.environ, {"SOURCES_CACHE_PATH": "custom/pages.sqlite3"}, clear=False
        ):
            self.assertEqual(default_cache_path().name, "pages.sqlite3")


if __name__ == "__main__":
    unittest.main()
