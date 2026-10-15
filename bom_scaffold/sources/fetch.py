"""Retail vendor pages: the one module that opens a socket to a retail site.

Layer 1 of three. The vendor-link path reads a BOM row whose only identifier is
a product link, and this layer answers exactly one question: what did that page
say, and did we already ask. It never interprets the answer.

    vendor URL
       |  1. FETCH     browser headers, timeout, size cap, robots, per-host
       |               delay, SQLite cache  <- this module
       |  2. IDENTIFY  JSON-LD -> og:title -> <title>   sources/identify.py
       |  3. RESOLVE   name -> DigiKey keyword match    sources/resolve.py

The URL comes out of an uploaded BOM file, which is untrusted input, and this
is the one place in the pipeline that dials a host named by a stranger. So the
target is checked before every request and again after every redirect: public
HTTP(S) only, no credentials in the URL, no port but 80 and 443, and no address
inside a machine's own network. Redirects are followed by hand rather than by
urllib, because a redirect is the standard way to smuggle such an address past
a check that ran once.

Robots rules are obeyed per RFC 9309, including its awkward corner: a host we
cannot read ``robots.txt`` from is treated as forbidding, not as permitting.
Being wrong politely costs an unresolved row; being wrong the other way is a
policy problem, and this is a compliance tool.

Failures are reported as codes, not exceptions to the caller's flow, matching
the rest of the pipeline. ``integration.py`` maps them onto the guard.
"""
from __future__ import annotations

import ipaddress
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from .cache import CachedFetch, SourcesCache

# Issue codes, spelled as ``integration._OUTAGE_CODES`` expects them.
FETCH_FAILED = "vendor_fetch_failed"
HOST_BLOCKED = "vendor_host_blocked"
RATE_LIMITED = "vendor_rate_limited"

# A real browser's header set. Retail sites answer a bare urllib request with a
# 403 often enough that the plain user agent costs rows for no benefit; the
# probe behind this feature found all four target sites answering a browser
# agent and blocking nothing.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
}

TIMEOUT_SECONDS = 15.0
# One page, and the whole redirect chain, must finish inside this.
DEADLINE_SECONDS = 30.0
# A marketplace product page is mostly markup: Amazon's run past 2 MB, and
# anything smaller starts refusing real pages for no gain.
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
CHUNK = 64 * 1024

# The shortest gap this client leaves between two requests to the same host.
MIN_INTERVAL_SECONDS = 2.0

HTML_TYPES = ("text/html", "application/xhtml+xml", "text/plain")

# Host suffixes that never name a public retail site. Rejected before a socket
# is opened, and again on every redirect hop.
_PRIVATE_SUFFIXES = (".local", ".internal", ".localhost", ".home", ".lan", ".test", ".invalid")
_BAD_URL_CHARS = re.compile(r"[\s\\\x00-\x1f\x7f]")


class VendorFetchError(Exception):
    """A vendor page could not be fetched. ``code`` is safe to report.

    ``http_status`` is the status the host answered with, when there was one.
    It lets the caller tell "this URL is gone" from "this host is refusing",
    which the robots reader needs and a message string would not carry.
    """

    def __init__(self, code: str, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class _TooLarge(VendorFetchError):
    def __init__(self) -> None:
        super().__init__(FETCH_FAILED, f"The page is larger than {MAX_BYTES // 1024 // 1024} MB.")


class _NoRedirect(HTTPRedirectHandler):
    """Let urllib raise the 3xx instead of following it, so we can vet each hop."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: Any,
                         headers: Any, newurl: str) -> None:
        return None


@dataclass(frozen=True)
class VendorPage:
    """One fetched retail page. ``text`` is the response body, decoded."""

    url: str
    final_url: str
    host: str
    text: str
    status_code: int
    content_type: str | None
    retrieved_at: str
    from_cache: bool = False


def canonical_url(url: object) -> str | None:
    """The URL as this cache keys it: scheme and host folded, fragment dropped.

    Everything else is left alone. An Amazon ASIN is case-sensitive, so the
    path and query are never touched.
    """
    if not isinstance(url, str):
        return None
    text = url.strip()
    if not text or _BAD_URL_CHARS.search(text):
        return None
    parts = urlsplit(text)
    if not parts.scheme or not parts.netloc:
        return None
    path = parts.path or "/"
    return urlunsplit((
        parts.scheme.lower(), parts.netloc.lower(), path, parts.query, "",
    ))


def blocked_reason(url: str) -> str | None:
    """Why this URL must not be fetched, or None when it may be.

    Written for a URL that came out of an uploaded file, so it assumes nothing
    about who wrote it.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return f"the link does not use http or https ({parts.scheme or 'no scheme'})"
    if parts.username is not None or parts.password is not None:
        return "the link carries credentials"
    try:
        port = parts.port
    except ValueError:
        return "the link's port is not a number"
    if port not in (None, 80, 443):
        return f"the link uses port {port}, which is not a web port"
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        return "the link names no host"
    if host in ("localhost",) or host.endswith(_PRIVATE_SUFFIXES):
        return f"{host} is not a public host"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if (address.is_private or address.is_loopback or address.is_link_local
            or address.is_reserved or address.is_multicast or address.is_unspecified):
        return f"{host} is not a public address"
    return None


def urlopen(request: Request, timeout: float | None = None) -> Any:
    """The module's only network call, so a test can replace this name.

    Redirects are refused here and handled in ``VendorFetcher._request``, which
    vets each hop before taking it.
    """
    return build_opener(_NoRedirect()).open(request, timeout=timeout)


class VendorFetcher:
    """Fetch retail product pages, once each, within the rules above.

    ``sleep`` and ``monotonic`` are injected so a test can drive the per-host
    delay without spending it, and ``now`` so a cache entry's age is testable.
    """

    def __init__(
        self,
        cache: SourcesCache | None = None,
        *,
        min_interval: float = MIN_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.cache = cache if cache is not None else SourcesCache()
        self.min_interval = min_interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._last_call: dict[str, float] = {}

    def __enter__(self) -> "VendorFetcher":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.cache.close()

    def fetch(self, url: object) -> VendorPage:
        """The page's text, from the cache when it is still fresh.

        Raises ``VendorFetchError`` when the page cannot be had: a target that
        is not allowed, a host that forbids us, a host that is rate limiting, or
        a request that simply failed.
        """
        canonical = canonical_url(url)
        if canonical is None:
            raise VendorFetchError(FETCH_FAILED, "The cell does not hold a usable link.")
        reason = blocked_reason(canonical)
        if reason is not None:
            raise VendorFetchError(HOST_BLOCKED, f"The link was not fetched: {reason}.")

        cached = self.cache.get("page", canonical)
        if cached is not None:
            page = from_cache(cached)
            if page is not None:
                return page

        self._obey_robots(canonical)
        final_url, status, body, content_type = self._request(canonical)
        retrieved_at = self._now().isoformat()
        self.cache.put(
            "page", canonical, status="ok", body=body, final_url=final_url,
            retrieved_at=retrieved_at,
        )
        return VendorPage(
            url=canonical, final_url=final_url, host=urlsplit(final_url).hostname or "",
            text=body, status_code=status, content_type=content_type,
            retrieved_at=retrieved_at,
        )

    # -- the pieces --------------------------------------------------------------

    def _obey_robots(self, url: str) -> None:
        """Refuse the request when the host's rules do, per RFC 9309."""
        parts = urlsplit(url)
        origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        rules = self._robots(origin)
        if rules is None:
            # RFC 9309: an unreachable rules file is a host that forbids.
            raise VendorFetchError(
                HOST_BLOCKED,
                f"{parts.netloc} was not fetched: its robots.txt could not be read, "
                "and a host that cannot state its rules is left alone.",
            )
        path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
        if not rules.can_fetch(USER_AGENT, path):
            raise VendorFetchError(
                HOST_BLOCKED, f"{parts.netloc} asks robots to leave {path} alone.",
            )

    def _robots(self, origin: str) -> RobotFileParser | None:
        """The host's parsed rules, fetched once and cached, or None if unreadable."""
        robots_url = f"{origin}/robots.txt"
        cached = self.cache.get("robots", robots_url)
        if cached is not None:
            if cached.status == "ok" and cached.body is not None:
                return _parse_robots(cached.body)
            # A remembered failure stands for this run, which is all the
            # short failure TTL is for.
            return None
        try:
            _, _, body, _ = self._request(robots_url, expect_html=False)
        except VendorFetchError as exc:
            if _publishes_no_rules(exc.http_status):
                # 404 and friends: rules are absent, so nothing is forbidden.
                self.cache.put("robots", robots_url, status="ok", body="")
                return _parse_robots("")
            self.cache.put("robots", robots_url, status="failed", error_code=HOST_BLOCKED)
            return None
        self.cache.put("robots", robots_url, status="ok", body=body)
        return _parse_robots(body)

    def _request(
        self, url: str, *, expect_html: bool = True,
    ) -> tuple[str, int, str, str | None]:
        """One URL through its redirect chain. Returns (final, status, text, type)."""
        deadline = self._monotonic() + DEADLINE_SECONDS
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            self._wait_for_host(current)
            try:
                response = urlopen(
                    Request(current, headers=HEADERS), timeout=TIMEOUT_SECONDS,
                )
            except HTTPError as exc:
                moved = _redirect_target(exc)
                if moved is not None:
                    reason = blocked_reason(moved)
                    if reason is not None:
                        raise VendorFetchError(
                            HOST_BLOCKED,
                            f"The page redirected to a link that was not followed: {reason}.",
                        ) from exc
                    current = moved
                    continue
                raise _http_error(exc) from exc
            except (TimeoutError, URLError, OSError) as exc:
                timed_out = isinstance(exc, TimeoutError) or isinstance(
                    getattr(exc, "reason", None), TimeoutError
                )
                raise VendorFetchError(
                    FETCH_FAILED,
                    "The page timed out." if timed_out else "The host could not be reached.",
                ) from exc
            with response:
                status = _status_of(response)
                if 400 <= status:
                    raise VendorFetchError(
                        HOST_BLOCKED if status in (401, 403, 451) else FETCH_FAILED,
                        f"The page answered HTTP {status}.", http_status=status,
                    )
                content_type = _content_type(response)
                if expect_html and content_type is not None and not any(
                    content_type.startswith(kind) for kind in HTML_TYPES
                ):
                    raise VendorFetchError(
                        FETCH_FAILED, f"The link is a {content_type} document, not a page.",
                    )
                return current, status, self._read_body(response, deadline), content_type
        raise VendorFetchError(FETCH_FAILED, "The page redirected too many times.")

    def _read_body(self, response: Any, deadline: float) -> str:
        """The response text, refusing anything past the size cap or the deadline."""
        headers = getattr(response, "headers", None)
        declared = headers.get("Content-Length") if headers is not None else None
        if declared and declared.isdigit() and int(declared) > MAX_BYTES:
            raise _TooLarge()
        chunks: list[bytes] = []
        size = 0
        while chunk := response.read(CHUNK):
            size += len(chunk)
            if size > MAX_BYTES:
                raise _TooLarge()
            if self._monotonic() > deadline:
                raise VendorFetchError(FETCH_FAILED, "The page timed out while downloading.")
            chunks.append(chunk)
        charset = None
        if headers is not None and hasattr(headers, "get_content_charset"):
            charset = headers.get_content_charset()
        return b"".join(chunks).decode(charset or "utf-8", errors="replace")

    def _wait_for_host(self, url: str) -> None:
        """Leave the configured gap between two requests to one host."""
        host = urlsplit(url).netloc
        last = self._last_call.get(host)
        now = self._monotonic()
        if last is not None:
            remaining = self.min_interval - (now - last)
            if remaining > 0:
                self._sleep(remaining)
                now = self._monotonic()
        self._last_call[host] = now


def _parse_robots(text: str) -> RobotFileParser:
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    return parser


def _publishes_no_rules(status: int | None) -> bool:
    """RFC 9309: a 4xx means the host publishes no rules, with three exceptions.

    401 and 403 mean the host is refusing us, and 429 means it is refusing us
    for now. None of the three says anything about which paths are allowed, so
    none of them may be read as permission.
    """
    return status is not None and 400 <= status < 500 and status not in (401, 403, 429)


def _redirect_target(exc: HTTPError) -> str | None:
    """The Location of a 3xx, made absolute, or None when it is not one."""
    if not 300 <= exc.code < 400:
        return None
    location = exc.headers.get("Location") if exc.headers is not None else None
    if not location:
        return None
    if location.startswith(("http://", "https://")):
        return location
    parts = urlsplit(exc.url or "")
    if not parts.scheme or not parts.netloc:
        return None
    return urlunsplit((parts.scheme, parts.netloc, location, "", ""))


def _http_error(exc: HTTPError) -> VendorFetchError:
    if exc.code == 429:
        retry = exc.headers.get("Retry-After") if exc.headers is not None else None
        waited = f" It asked to wait {retry}." if retry else ""
        return VendorFetchError(
            RATE_LIMITED, f"The host is rate limiting this client (HTTP 429).{waited}",
            http_status=429,
        )
    if exc.code in (401, 403, 451):
        return VendorFetchError(
            HOST_BLOCKED, f"The host refused the request (HTTP {exc.code}).",
            http_status=exc.code,
        )
    return VendorFetchError(
        FETCH_FAILED, f"The request failed with HTTP {exc.code}.", http_status=exc.code,
    )


def _status_of(response: Any) -> int:
    status = getattr(response, "status", None)
    if status is None and hasattr(response, "getcode"):
        status = response.getcode()
    return int(status or 200)


def _content_type(response: Any) -> str | None:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    value = headers.get("Content-Type")
    if not value:
        return None
    return value.split(";", 1)[0].strip().lower()


def from_cache(entry: CachedFetch) -> VendorPage | None:
    """A ``VendorPage`` rebuilt from a cached body, or None when it is a failure."""
    if entry.status != "ok" or entry.body is None:
        return None
    final_url = entry.final_url or entry.url
    return VendorPage(
        url=entry.url, final_url=final_url,
        host=urlsplit(final_url).hostname or "",
        text=entry.body, status_code=200, content_type=None,
        retrieved_at=entry.retrieved_at, from_cache=True,
    )
