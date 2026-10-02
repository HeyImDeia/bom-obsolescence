"""SQLite cache for W4's source responses.

Every DigiKey and Nexar response is stored raw, keyed by source, operation and
a normalised query, so a repeated part costs no call. The Nexar evaluation app
has a lifetime allowance of 10 parts and DigiKey production has a daily rate
limit, so this is a correctness requirement rather than an optimisation.

What is stored is what arrived: the raw payload, the status, any error code and
the retrieval time. Interpretation belongs to ``bom_scaffold.alternatives.finder``.

**The query key must describe the whole request, not just the part.** A cached
answer is replayed to any caller whose key matches, so every argument that
changes what the source returns belongs in the key: the manufacturer, a result
limit, a category, the selected filters. Keying a Nexar lookup on the MPN alone
would replay a one-match recording to a caller asking for ten, and keying a
keyword search on its keywords alone would replay unfiltered results to a
filtered query. Pass a mapping::

    cache.get("nexar", "crosses", {"mpn": mpn, "manufacturer": maker, "limit": 1})

Mappings are canonicalised by sorted key, so argument order does not matter.

Freshness is per operation. Stock goes stale within a day, published
specifications and cross-reference lists do not, and a category's parametric
filter set barely changes at all, so it is cached per leaf category and reused
by every part in that category. Failures are remembered only briefly, long
enough to stop a retry storm without hiding a service that has come back.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..settings import load_environment


DEFAULT_CACHE_FILENAME = "w4_cache.sqlite3"

_DAY = 24 * 60 * 60
# A payload takes the strictest TTL that applies to anything inside it: a
# response carrying both specifications and a stock figure is cached as stock,
# because stale specifications are harmless and a stale quantity is not.
CACHE_TTL_SECONDS: dict[str, int] = {
    "stock": _DAY,
    "specs": 30 * _DAY,
    "crosses": 30 * _DAY,
    "parametric": 30 * _DAY,
    "filter_options": 90 * _DAY,
    # Model output. Its key already carries a digest of the evidence, the
    # requirements, the model id and the prompt version, so anything W4 knows
    # about produces a different key rather than a stale hit. The TTL only
    # bounds drift the key cannot see, such as a different checkpoint served
    # under the same name. 30 days matches the evidence it describes, so an
    # explanation never outlives the freshness class of its inputs.
    "explanations": 30 * _DAY,
}

# A failure is remembered just long enough to stop a retry storm.
FAILURE_TTL_SECONDS = 10 * 60

STATUSES = frozenset({"ok", "empty", "failed"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS responses (
    source       TEXT NOT NULL,
    operation    TEXT NOT NULL,
    query        TEXT NOT NULL,
    status       TEXT NOT NULL,
    payload      TEXT,
    error_code   TEXT,
    retrieved_at TEXT NOT NULL,
    PRIMARY KEY (source, operation, query)
)
"""


@dataclass(frozen=True)
class CachedResponse:
    """One stored response. ``payload`` is the source's own JSON, decoded."""

    source: str
    operation: str
    query: str
    status: str
    payload: Any | None
    error_code: str | None
    retrieved_at: str

    @property
    def is_failure(self) -> bool:
        return self.status == "failed"


def normalize_query(query: Any) -> str:
    """Build a stable key from a query, whatever shape it has.

    Strings are trimmed, their inner whitespace collapsed and case folded, so
    ``" cc2400-rtb1 "`` and ``"CC2400-RTB1"`` are one entry. Mappings are
    canonicalised by sorted key, so a keyword search with the same filters in a
    different order reuses its answer.
    """
    return json.dumps(_normalize(query), sort_keys=True, separators=(",", ":"))


def _normalize(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    if isinstance(value, Mapping):
        return {
            str(_normalize(key)): _normalize(item) for key, item in value.items()
        }
    if isinstance(value, (list, tuple)) or (
        isinstance(value, Sequence) and not isinstance(value, (str, bytes))
    ):
        return [_normalize(item) for item in value]
    return value


def ttl_seconds(operation: str, status: str) -> int:
    """How long an answer for this operation stays usable."""
    if status == "failed":
        return FAILURE_TTL_SECONDS
    try:
        return CACHE_TTL_SECONDS[operation]
    except KeyError:
        raise ValueError(
            f"Unknown cache operation {operation!r}. "
            f"Known operations: {', '.join(sorted(CACHE_TTL_SECONDS))}."
        ) from None


def default_cache_path() -> Path:
    """``W4_CACHE_PATH`` when set, otherwise a file in the working directory."""
    load_environment()
    configured = os.getenv("W4_CACHE_PATH", "").strip()
    return Path(configured) if configured else Path(DEFAULT_CACHE_FILENAME)


class W4Cache:
    """Store and read raw source responses, with per-operation freshness.

    Safe to share between threads: the crosses stage queries DigiKey and Nexar
    concurrently, and both use one cache.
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

    def __enter__(self) -> "W4Cache":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self.close()
        return False

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def get(self, source: str, operation: str, query: Any) -> CachedResponse | None:
        """Return a still-fresh entry, or None when absent or stale.

        ``query`` must carry every argument that changes the source's answer,
        not only the part number. See the module docstring.
        """
        key = normalize_query(query)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM responses"
                " WHERE source = ? AND operation = ? AND query = ?",
                (source, operation, key),
            ).fetchone()
        if row is None:
            return None
        if self._age_seconds(row["retrieved_at"]) >= ttl_seconds(
            operation, row["status"]
        ):
            return None
        return _row_to_response(row)

    def put(
        self,
        source: str,
        operation: str,
        query: Any,
        *,
        status: str,
        payload: Any | None = None,
        error_code: str | None = None,
        retrieved_at: str | None = None,
    ) -> CachedResponse:
        """Store one response, replacing any earlier answer for the same key.

        ``query`` must be the same full request shape used on lookup.
        """
        if status not in STATUSES:
            raise ValueError(
                f"Unknown status {status!r}. Use one of {', '.join(sorted(STATUSES))}."
            )
        # Reject unknown operations here too, so a typo cannot be written.
        ttl_seconds(operation, status)

        key = normalize_query(query)
        stamp = retrieved_at or self._now().isoformat()
        encoded = None if payload is None else json.dumps(payload)
        with self._lock:
            self._connection.execute(
                "INSERT INTO responses"
                " (source, operation, query, status, payload, error_code, retrieved_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(source, operation, query) DO UPDATE SET"
                " status = excluded.status, payload = excluded.payload,"
                " error_code = excluded.error_code,"
                " retrieved_at = excluded.retrieved_at",
                (source, operation, key, status, encoded, error_code, stamp),
            )
        return CachedResponse(
            source=source,
            operation=operation,
            query=key,
            status=status,
            payload=payload,
            error_code=error_code,
            retrieved_at=stamp,
        )

    def purge_expired(self) -> int:
        """Drop stale rows. Returns how many were removed."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT source, operation, query, status, retrieved_at FROM responses"
            ).fetchall()
        stale = [
            (row["source"], row["operation"], row["query"])
            for row in rows
            if self._age_seconds(row["retrieved_at"])
            >= ttl_seconds(row["operation"], row["status"])
        ]
        if not stale:
            return 0
        with self._lock:
            self._connection.executemany(
                "DELETE FROM responses"
                " WHERE source = ? AND operation = ? AND query = ?",
                stale,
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


def _row_to_response(row: sqlite3.Row) -> CachedResponse:
    payload = row["payload"]
    return CachedResponse(
        source=row["source"],
        operation=row["operation"],
        query=row["query"],
        status=row["status"],
        payload=None if payload is None else json.loads(payload),
        error_code=row["error_code"],
        retrieved_at=row["retrieved_at"],
    )
