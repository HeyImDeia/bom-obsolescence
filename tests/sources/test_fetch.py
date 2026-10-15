"""Fetching a retail vendor page: the rules, the cache and the failures.

Offline. ``sources.fetch.urlopen`` is the module's single network seam and is
replaced here, so nothing opens a socket and no test spends the per-host delay.
"""
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from unittest import mock
from urllib.error import HTTPError, URLError

from bom_scaffold.sources import fetch
from bom_scaffold.sources.cache import SourcesCache

AMAZON = "https://www.amazon.com/dp/B00IRVQ0F8"
ROBOTS = "https://www.amazon.com/robots.txt"
ALLOW_ALL = "User-agent: *\nAllow: /"

HTML = "<html><head><title>Adafruit BME280</title></head><body>x</body></html>"


class Page:
    """The slice of an HTTP response the fetcher uses."""

    def __init__(self, body=HTML, *, status=200,
                 content_type="text/html; charset=utf-8", content_length=None):
        self._body = body.encode("utf-8")
        self._offset = 0
        self.status = status
        headers = Message()
        if content_type is not None:
            headers["Content-Type"] = content_type
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        self.headers = headers

    def read(self, size=-1):
        if size is None or size < 0:
            chunk, self._offset = self._body[self._offset:], len(self._body)
            return chunk
        chunk = self._body[self._offset:self._offset + size]
        self._offset += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class Transport:
    """Answer by URL; record what would have been asked for."""

    def __init__(self, answers=None, default=None):
        self.answers = dict(answers or {})
        self.default = default
        self.urls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.urls.append(url)
        answer = self.answers.get(url, self.default)
        if answer is None:
            raise AssertionError(f"transport has no answer for {url}")
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    """A monotonic clock a test can hold still."""

    def __init__(self, start=1000.0):
        self.now = start
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def http_error(url, code, headers=None):
    """A real ``HTTPError``; an empty body keeps stdlib from making a temp file."""
    return HTTPError(url, code, "test", headers or {}, BytesIO(b""))


def redirect(url, target):
    return http_error(url, 301, {"Location": target})


def fetcher(case, transport, *, clock=None, **kwargs):
    clock = clock or Clock()
    cache = SourcesCache(":memory:")
    case.addCleanup(cache.close)
    built = fetch.VendorFetcher(
        cache, monotonic=clock, sleep=clock.sleep, **kwargs,
    )
    return built, mock.patch.object(fetch, "urlopen", transport)


class CanonicalUrlTests(unittest.TestCase):
    def test_folds_scheme_and_host_only(self):
        self.assertEqual(
            fetch.canonical_url("HTTPS://WWW.Amazon.com/dp/B00IRVQ0F8#reviews"),
            AMAZON,
        )

    def test_keeps_path_case_because_asins_are_case_sensitive(self):
        self.assertEqual(
            fetch.canonical_url("https://www.amazon.com/dp/b00irvq0f8"),
            "https://www.amazon.com/dp/b00irvq0f8",
        )

    def test_drops_a_trailing_fragment_and_defaults_the_path(self):
        self.assertEqual(
            fetch.canonical_url("https://rpilocator.com?a=1#x"), "https://rpilocator.com/?a=1",
        )

    def test_refuses_what_is_not_a_link(self):
        for value in (None, "", "   ", "not a url", "https://a b/c", 7):
            with self.subTest(value=value):
                self.assertIsNone(fetch.canonical_url(value))


class BlockedReasonTests(unittest.TestCase):
    def test_allows_a_public_retail_page(self):
        self.assertIsNone(fetch.blocked_reason(AMAZON))

    def test_refuses_credentials_scheme_port_and_local_hosts(self):
        for url, expected in [
            ("http://user:pw@www.amazon.com/dp/X", "credentials"),
            ("ftp://www.amazon.com/dp/X", "http or https"),
            ("https://www.amazon.com:8080/dp/X", "port 8080"),
            ("http://localhost/dp/X", "not a public host"),
            ("http://127.0.0.1/dp/X", "not a public address"),
            ("http://169.254.169.254/latest/meta-data/", "not a public address"),
            ("http://192.168.1.1/admin", "not a public address"),
            ("http://router.local/admin", "not a public host"),
        ]:
            with self.subTest(url=url):
                reason = fetch.blocked_reason(url)
                self.assertIsNotNone(reason)
                self.assertIn(expected, reason)


class FetchTests(unittest.TestCase):
    def test_reads_the_page_and_asks_for_robots_first(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: Page()})
        built, patched = fetcher(self, transport)
        with patched:
            page = built.fetch(AMAZON)
        self.assertEqual(page.text, HTML)
        self.assertEqual(page.host, "www.amazon.com")
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.from_cache)
        self.assertEqual(transport.urls, [ROBOTS, AMAZON])

    def test_a_second_fetch_costs_no_request(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: Page()})
        built, patched = fetcher(self, transport)
        with patched:
            built.fetch(AMAZON)
            again = built.fetch(AMAZON)
        self.assertTrue(again.from_cache)
        self.assertEqual(again.text, HTML)
        self.assertEqual(transport.urls, [ROBOTS, AMAZON])

    def test_robots_is_read_once_per_host(self):
        second = "https://www.amazon.com/dp/B07GBZ4Q68"
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: Page(), second: Page()})
        built, patched = fetcher(self, transport)
        with patched:
            built.fetch(AMAZON)
            built.fetch(second)
        self.assertEqual(transport.urls, [ROBOTS, AMAZON, second])

    def test_robots_disallow_blocks_the_page(self):
        transport = Transport({ROBOTS: Page("User-agent: *\nDisallow: /dp/")})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)
        self.assertEqual(transport.urls, [ROBOTS])

    def test_robots_that_cannot_be_read_blocks_the_page(self):
        transport = Transport({ROBOTS: Page(status=500, body="")})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)
        self.assertIn("robots.txt could not be read", caught.exception.message)

    def test_a_missing_robots_file_forbids_nothing(self):
        transport = Transport({
            ROBOTS: http_error(ROBOTS, 404), AMAZON: Page(),
        })
        built, patched = fetcher(self, transport)
        with patched:
            self.assertEqual(built.fetch(AMAZON).text, HTML)

    def test_rate_limiting_on_robots_is_not_read_as_permission(self):
        transport = Transport({ROBOTS: http_error(ROBOTS, 429)})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)

    def test_an_unreadable_robots_file_is_asked_for_only_once(self):
        transport = Transport({ROBOTS: http_error(ROBOTS, 500)})
        built, patched = fetcher(self, transport)
        with patched:
            for _ in range(2):
                with self.assertRaises(fetch.VendorFetchError):
                    built.fetch(AMAZON)
        self.assertEqual(transport.urls, [ROBOTS])

    def test_a_redirect_is_followed_and_the_final_url_is_kept(self):
        short = "https://amzn.to/3xYz"
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               "https://amzn.to/robots.txt": Page(ALLOW_ALL),
                               short: redirect(short, AMAZON), AMAZON: Page()})
        built, patched = fetcher(self, transport)
        with patched:
            page = built.fetch(short)
        self.assertEqual(page.url, short)
        self.assertEqual(page.final_url, AMAZON)

    def test_a_redirect_into_a_private_address_is_refused(self):
        short = "https://amzn.to/3xYz"
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               "https://amzn.to/robots.txt": Page(ALLOW_ALL),
                               short: redirect(short, "http://169.254.169.254/latest/")})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(short)
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)
        self.assertNotIn("169.254.169.254/latest/", transport.urls)

    def test_rate_limiting_is_reported_as_its_own_code(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               AMAZON: http_error(AMAZON, 429, {"Retry-After": "60"})})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.RATE_LIMITED)
        self.assertIn("60", caught.exception.message)

    def test_a_refused_request_is_reported_as_blocked(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               AMAZON: http_error(AMAZON, 403)})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)

    def test_an_unreachable_host_is_a_fetch_failure(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: URLError("no route")})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.FETCH_FAILED)

    def test_a_page_past_the_size_cap_is_refused(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               AMAZON: Page(content_length=fetch.MAX_BYTES + 1)})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.FETCH_FAILED)
        self.assertIn("larger than", caught.exception.message)

    def test_a_non_page_document_is_refused(self):
        transport = Transport({ROBOTS: Page(ALLOW_ALL),
                               AMAZON: Page(content_type="application/pdf")})
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch(AMAZON)
        self.assertEqual(caught.exception.code, fetch.FETCH_FAILED)
        self.assertIn("application/pdf", caught.exception.message)

    def test_a_refused_target_never_reaches_the_network(self):
        transport = Transport()
        built, patched = fetcher(self, transport)
        with patched, self.assertRaises(fetch.VendorFetchError) as caught:
            built.fetch("http://127.0.0.1/admin")
        self.assertEqual(caught.exception.code, fetch.HOST_BLOCKED)
        self.assertEqual(transport.urls, [])

    def test_two_requests_to_one_host_are_spaced_out(self):
        clock = Clock()
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: Page()})
        built, patched = fetcher(self, transport, clock=clock)
        with patched:
            built.fetch(AMAZON)
        self.assertEqual(clock.slept, [fetch.MIN_INTERVAL_SECONDS])

    def test_the_delay_is_configurable(self):
        clock = Clock()
        transport = Transport({ROBOTS: Page(ALLOW_ALL), AMAZON: Page()})
        built, patched = fetcher(self, transport, clock=clock, min_interval=0.0)
        with patched:
            built.fetch(AMAZON)
        self.assertEqual(clock.slept, [])


class CacheFreshnessTests(unittest.TestCase):
    def test_a_stale_page_is_fetched_again(self):
        moment = datetime(2026, 10, 12, tzinfo=timezone.utc)
        cache = SourcesCache(":memory:", now=lambda: moment)
        self.addCleanup(cache.close)
        cache.put("page", AMAZON, status="ok", body=HTML)
        later = moment + timedelta(days=31)
        self.assertIsNotNone(cache.get("page", AMAZON))
        cache._now = lambda: later
        self.assertIsNone(cache.get("page", AMAZON))

    def test_a_failure_is_forgotten_sooner_than_a_page(self):
        moment = datetime(2026, 10, 12, tzinfo=timezone.utc)
        cache = SourcesCache(":memory:", now=lambda: moment)
        self.addCleanup(cache.close)
        cache.put("page", AMAZON, status="failed", error_code=fetch.HOST_BLOCKED)
        cache._now = lambda: moment + timedelta(minutes=11)
        self.assertIsNone(cache.get("page", AMAZON))


if __name__ == "__main__":
    unittest.main()
