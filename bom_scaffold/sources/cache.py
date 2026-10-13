"""SQLite cache for retail vendor pages.

Layer 1 of the vendor-link path stores what it fetched: the page body, or the
error code that stopped it, keyed by URL. A repeated listing then costs no
request, which matters twice over here. Retail sites answer politely only when
asked rarely, and a board that lists the same breakout three times should not
spend three requests learning one product name.

What is stored is what arrived: the response body as text, the error code, the
retrieval time. Reading a product name out of it belongs to
``bom_scaffold.sources.identify``, and deciding whether that name resolves
belongs to ``bom_scaffold.sources.resolve``.

Robots rules are cached here too, under their own kind and a much shorter
freshness, so a host is asked for its rules once per host rather than once per
link.

**The key is the URL exactly as the caller passes it.** Unlike the W4 cache
this one folds no case and collapses no whitespace: an Amazon ASIN and a retail
path are both case-sensitive, so ``/dp/B00IRVQ0F8`` and ``/dp/b00irvq0f8`` are
different products. Canonicalising a URL is URL policy and lives in
``sources/fetch.py``; this module only stores the result.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..settings import load_environment


DEFAULT_CACHE_FILENAME = "sources_cache.sqlite3"

_HOUR = 60 * 60
_DAY = 24 * _HOUR

# Freshness is per kind. A product page's name and identifiers effectively do
# not change, so a month is conservative; a robots file is a policy a host may
# revise at any time, so it is re-read daily.
TTL_SECONDS: dict[str, int] = {
    "page": 30 * _DAY,
    "robots": _DAY,
}

# A failure is remembered just long enough to stop a retry storm without hiding
# a host that has come back.
FAILURE_TTL_SECONDS = 10 * 60

STATUSES = frozenset({"ok", "failed"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fetches (
    kind         TEXT NOT NULL,
    url          TEXT NOT NULL,
    final_url    TEXT,
    status       TEXT NOT NULL,
    body         TEXT,
    error_code   TEXT,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (kind, url)
)
"""


@dataclass(frozen=True)
class CachedFetch:
    """One stored fetch. ``body`` is the response text, already decoded."""

    kind: str
    url: str
    status: str
    body: str | None
    error_code: str | None
    retrieved_at: str
    # Where the request ended up once redirects were followed. A short link's
    # real product page is only readable from here, so it is kept rather than
    # discarded with the request.
    final_url: str | None = None

    @property
    def is_failure(self) -> bool:
        return self.status == "failed"


def ttl_seconds(kind: str, status: str) -> int:
    """How long a stored fetch stays usable."""
    if status == "failed":
        return FAILURE_TTL_SECONDS
    try:
        return TTL_SECONDS[kind]
    except KeyError:
        raise ValueError(
            f"Unknown fetch kind {kind!r}. "
            f"Known kinds: {', '.join(sorted(TTL_SECONDS))}."
        ) from None


def default_cache_path() -> Path:
    """``SOURCES_CACHE_PATH`` when set, otherwise a file in the working directory."""
    load_environment()
    configured = os.getenv("SOURCES_CACHE_PATH", "").strip()
    return Path(configured) if configured else Path(DEFAULT_CACHE_FILENAME)


class SourcesCache:
    """Store and read fetched vendor pages, with per-kind freshness.

    Kept separate from ``alternatives.cache.W4Cache`` on purpose: that cache
    speaks DigiKey and Nexar operations and folds case in its keys, and neither
    is right for a case-sensitive retail URL.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else default_cache_path()
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        if self.path.parent and str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            str(self.path), check_same_thread=False, isolation_level=None
        )
        self._connection.row_factory = sqlite3.Row
        with self._lock:
            self._connection.execute(_SCHEMA)

    def __enter__(self) -> "SourcesCache":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self.close()
        return False

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def get(self, kind: str, url: str) -> CachedFetch | None:
        """Return a still-fresh entry, or None when absent or stale."""
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM fetches WHERE kind = ? AND url = ?",
                (kind, url),
            ).fetchone()
        if row is None:
            return None
        if self._age_seconds(row["retrieved_at"]) >= ttl_seconds(kind, row["status"]):
            return None
        return _row_to_fetch(row)

    def put(
        self,
        kind: str,
        url: str,
        *,
        status: str,
        body: str | None = None,
        error_code: str | None = None,
        final_url: str | None = None,
        retrieved_at: str | None = None,
    ) -> CachedFetch:
        """Store one fetch, replacing any earlier answer for the same URL."""
        if status not in STATUSES:
            raise ValueError(
                f"Unknown status {status!r}. Use one of {', '.join(sorted(STATUSES))}."
            )
        # Reject unknown kinds here too, so a typo cannot be written.
        ttl_seconds(kind, status)

        stamp = retrieved_at or self._now().isoformat()
        with self._lock:
            self._connection.execute(
                "INSERT INTO fetches"
                " (kind, url, final_url, status, body, error_code, retrieved_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(kind, url) DO UPDATE SET"
                " final_url = excluded.final_url, status = excluded.status,"
                " body = excluded.body, error_code = excluded.error_code,"
                " retrieved_at = excluded.retrieved_at",
                (kind, url, final_url, status, body, error_code, stamp),
            )
        return CachedFetch(
            kind=kind, url=url, status=status, body=body,
            error_code=error_code, retrieved_at=stamp, final_url=final_url,
        )

    def purge_expired(self) -> int:
        """Drop stale rows. Returns how many were removed."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT kind, url, status, retrieved_at FROM fetches"
            ).fetchall()
        stale = [
            (row["kind"], row["url"])
            for row in rows
            if self._age_seconds(row["retrieved_at"])
            >= ttl_seconds(row["kind"], row["status"])
        ]
        if not stale:
            return 0
        with self._lock:
            self._connection.executemany(
                "DELETE FROM fetches WHERE kind = ? AND url = ?", stale
            )
        return len(stale)

    def _age_seconds(self, retrieved_at: str) -> float:
        try:
            stamp = datetime.fromisoformat(retrieved_at)
        except ValueError:
            # An unreadable timestamp cannot be trusted as fresh.
            return float("inf")
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (self._now() - stamp).total_seconds()


def _row_to_fetch(row: sqlite3.Row) -> CachedFetch:
    return CachedFetch(
        kind=row["kind"],
        url=row["url"],
        status=row["status"],
        body=row["body"],
        error_code=row["error_code"],
        retrieved_at=row["retrieved_at"],
        final_url=row["final_url"],
    )
