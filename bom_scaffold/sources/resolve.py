"""Turning a product name into a real manufacturer part number.

Layer 3 of three, and the only layer allowed to produce an MPN. Layers 1 and 2
established that a page says something; this layer asks DigiKey whether that
something is a part it sells, and answers with a manufacturer part number, a
manufacturer, and the evidence that connects them.

The name comes from a retail listing, so it is written for shoppers: "Adafruit
BME280 I2C or SPI Temperature Humidity Pressure Sensor", "Pi Zero 2 W", "USB
Sound Card". DigiKey's catalogue is written for engineers, and its keyword
search narrows on every word it is given. Searching a full shopper title
therefore finds the *retailer's own* product -- Adafruit's breakout board,
whose catalogue number 2652 is not a part number at all -- and never the chip
on it. So a name is searched more than once, narrowing each time:

    1. the listing's own words;
    2. the same words with the seller's and the marketing's removed
       ("Adafruit", "breakout", "module"), which is what lets the BME280 chip
       be found behind the Adafruit breakout;
    3. any part-number-shaped word in the listing, searched on its own.

The first attempt that produces a match wins, and the attempt is recorded.

Matching is then a scoring problem with one hard rule behind it, a collision
the two sides cannot fake: **the candidate's own part number appearing in the
listing's name**, or DigiKey returning exactly the part number that was
searched for. A listing that says BME280 is selling a BME280, whatever else the
title adds, and the breakout board resolves to the bare chip -- which is the
part whose lifecycle actually matters.

Failing that, a name can still match on coverage: every meaningful word of the
listing turning up in the candidate's description. That is weaker, because "USB
Sound Card" would match any USB audio part, so it demands near-total coverage,
at least two matched words, and one of them distinctive.

Two things this layer will not do. It will not resolve on its own authority:
every match carries a confidence well below what a confirmed identity gets, and
the caller is told in ``ProposedPart.confidence`` that this is proposed, not
established. And it will not fail quietly: a DigiKey outage raises
``DigiKeyError`` for the caller to record against the service guard, because
"DigiKey is down" and "DigiKey does not stock this" are different answers and
must not be confused. ``DigiKeyNoRecord`` is a genuine answer and is caught
here as simply a miss.

The client is a parameter. This module never builds one, so the caller controls
whose quota it spends.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, NamedTuple
from urllib.parse import quote
from uuid import uuid4

from ..clients.digikey import DigiKeyClient, DigiKeyNoRecord
from ..contracts import Evidence, PartIdentity
from ..bom.identity_rules import is_value_only, mpn_shaped


# The swagger's page size. A name search wants breadth rather than depth: the
# right part is usually on the first page or not in the catalogue at all.
SEARCH_LIMIT = 50

# A match needs this much of the listing's own wording explained by the
# candidate before it is worth proposing at all.
MIN_COVERAGE = 0.75
# Two matched words, so one lucky word cannot carry a match on its own, and at
# least one long enough to mean something ("2" and "W" are not evidence).
MIN_MATCHES = 2
MIN_DISTINCTIVE = 3

# The winner has to beat the runner-up by this much, or the answer is a coin
# toss and the honest result is no match.
MIN_MARGIN = 0.10

# Deliberately below anything a DigiKey-path identity carries: these are
# proposals for a person to verify, not established identities.
CONFIDENCE_EXACT = 0.6
CONFIDENCE_MPN_IN_NAME = 0.5
CONFIDENCE_BY_NAME = 0.3

# Words that carry no identifying weight. Kept short on purpose: an aggressive
# list starts discarding the words that distinguish two similar parts.
_STOPWORDS = frozenset({
    "AND", "OR", "THE", "FOR", "WITH", "A", "AN", "OF", "TO", "IN", "ON",
    "NEW", "GENUINE", "ORIGINAL", "FREE", "SHIPPING", "PCS", "PC", "PIECE",
    "PIECES", "PACK", "LOT", "SET", "HIGH", "LOW", "QUALITY", "BEST", "SALE",
})

# The words a shopper's title carries that a catalogue's does not: the shop, and
# the shape of the board rather than the part on it. Dropping these is what
# turns "Adafruit BME280 ... breakout" into a search that finds the BME280.
_SELLER_WORDS = frozenset({
    "ADAFRUIT", "SPARKFUN", "SEEED", "PIMORONI", "DFROBOT", "WAVESHARE",
    "ARDUINO", "AMAZON", "ALIEXPRESS", "ALIBABA", "EBAY", "TINDIE",
    "BREAKOUT", "BOARD", "MODULE", "SHIELD", "HAT", "PHAT", "BONNET",
    "KIT", "GENERIC", "COMPATIBLE", "REPLACEMENT", "ALTERNATIVE",
})


@dataclass(frozen=True)
class ProposedPart:
    """An MPN this layer proposes, with the reason it proposes it."""

    mpn: str
    manufacturer: str
    confidence: float
    listing_name: str
    matched_terms: tuple[str, ...]
    evidence: Evidence

    @property
    def identity(self) -> PartIdentity:
        return {"kind": "mpn", "value": self.mpn, "namespace": self.manufacturer}


@dataclass(frozen=True)
class Resolution:
    """What one name search concluded.

    ``part`` is None when there is no match, and ``reason`` says why in a
    sentence fit to show a person: a name that fits nothing, or a name that
    fits several candidates equally well. ``queries`` are the searches that were
    made, in order.
    """

    part: ProposedPart | None
    listing_name: str
    considered: int
    reason: str
    runner_up: str | None = None
    candidates: tuple[tuple[str, float], ...] = field(default=())
    queries: tuple[str, ...] = field(default=())

    @property
    def matched(self) -> bool:
        return self.part is not None


@dataclass(frozen=True)
class _Candidate:
    """One DigiKey product, reduced to what scoring needs."""

    mpn: str
    manufacturer: str
    words: frozenset[str]
    product_url: str | None


class _Score(NamedTuple):
    """How well one candidate explains one listing. ``why`` is shown to a person."""

    confidence: float
    matched: frozenset[str]
    why: str

    @property
    def ok(self) -> bool:
        return self.confidence > 0.0


def resolve_name(
    name: str,
    client: DigiKeyClient,
    *,
    retrieved_at: str | None = None,
    evidence_id: Callable[[], str] | None = None,
) -> Resolution:
    """Search DigiKey for a retail listing's name and propose the best match.

    The name is searched as written, then narrowed, until something matches.
    Raises ``DigiKeyError`` when a search itself failed, which is the caller's
    cue to record the outage against the service guard.
    """
    listing = " ".join(str(name).split()).strip()
    if not listing:
        return Resolution(None, listing, 0, "The page named no product to search for.")

    stamp = retrieved_at or datetime.now(timezone.utc).isoformat()
    make_id = evidence_id or (lambda: f"ev_{uuid4().hex}")

    attempts: list[Resolution] = []
    for query in _queries(listing):
        result = _search(query, listing, client, stamp, make_id)
        if result.matched:
            return result
        attempts.append(result)
    return _no_match(listing, attempts)


def _queries(name: str) -> list[str]:
    """The searches to try, most specific first."""
    queries = [name]
    narrowed = " ".join(
        word for word in name.split()
        if word.strip(".,:;()[]").upper() not in _SELLER_WORDS
    ).strip()
    if narrowed and narrowed != name:
        queries.append(narrowed)
    queries.extend(_mpn_words(name))
    return list(dict.fromkeys(queries))


def _mpn_words(name: str, limit: int = 2) -> list[str]:
    """Part-number-shaped words in the listing, longest first.

    This is the last resort: it finds a chip whose catalogue entry the listing
    buries, but a search for a bare part number cannot discriminate between its
    own variants, so it is tried only after the fuller searches have failed.
    """
    words = [
        word for word in re.split(r"[^A-Za-z0-9:/+.#-]+", name)
        if _is_queryable_part_number(word)
    ]
    return sorted(dict.fromkeys(words), key=lambda word: (-len(word), word))[:limit]


# A number with a unit on it is a dimension, not a part number: "3.5mm" passes
# mpn_shaped and would be searched for as though it named a component.
_DIMENSION = re.compile(r"^\d+(?:\.\d+)?[A-Z]{1,3}$")


def _is_queryable_part_number(word: str) -> bool:
    """Whether a word is worth searching DigiKey for on its own."""
    if not mpn_shaped(word) or is_value_only(word):
        return False
    if word.isdigit():
        # A bare number is a legitimate part number (Wurth's 742792664) but a
        # useless query: it cannot tell that part from any other.
        return False
    return not _DIMENSION.match(word.upper())


def _search(
    query: str, listing: str, client: DigiKeyClient, stamp: str,
    make_id: Callable[[], str],
) -> Resolution:
    """One keyword search, scored."""
    try:
        response = client.keyword_search(query, limit=SEARCH_LIMIT)
    except DigiKeyNoRecord:
        # Not an outage: DigiKey answered, and the answer was nothing.
        return _miss(listing, query, 0, "DigiKey returned no record for this name.")
    if not isinstance(response, dict):
        return _miss(listing, query, 0, "DigiKey returned no readable answer for this name.")

    candidates = [
        candidate for product in _products(response)
        if (candidate := _candidate(product)) is not None
    ]
    if not candidates:
        return _miss(
            listing, query, 0,
            "DigiKey returned no usable product for this name: what it matched "
            "carried no manufacturer part number.",
        )

    name_tokens = _tokens(listing)
    name_words = _collapsed_words(listing)
    collapsed_query = _collapsed(query)
    scored = sorted(
        ((_score(name_tokens, name_words, collapsed_query, candidate), candidate)
         for candidate in candidates),
        key=lambda pair: (-pair[0].confidence, pair[1].mpn),
    )
    best_score, best = scored[0]
    # DigiKey returns one row per orderable variation, so the same part number
    # turns up several times. The runner-up has to be a *different* part, or a
    # part that is simply listed twice looks like a coin toss.
    rivals = [pair for pair in scored[1:] if not _same_part(pair[1], best)]
    runner_up = rivals[0][0].confidence if rivals else 0.0
    listed = tuple((candidate.mpn, score.confidence) for score, candidate in scored[:5])

    if not best_score.ok:
        return Resolution(
            None, listing, len(candidates),
            f"DigiKey sells {len(candidates)} parts for this kind of name, but none "
            f"matches {listing!r} closely enough to call it the same part.",
            runner_up=rivals[0][1].mpn if rivals else None,
            candidates=listed, queries=(query,),
        )
    if rivals and best_score.confidence - runner_up < MIN_MARGIN:
        return Resolution(
            None, listing, len(candidates),
            f"DigiKey's results contain both {best.mpn!r} and {rivals[0][1].mpn!r}, "
            f"which match {listing!r} equally well, so no single part can be proposed.",
            runner_up=rivals[0][1].mpn, candidates=listed, queries=(query,),
        )

    return Resolution(
        ProposedPart(
            mpn=best.mpn,
            manufacturer=best.manufacturer,
            confidence=best_score.confidence,
            listing_name=listing,
            matched_terms=tuple(sorted(best_score.matched)),
            evidence=_evidence(
                best, listing, query, best_score.confidence, best_score.why,
                stamp, make_id(),
            ),
        ),
        listing, len(candidates), best_score.why,
        candidates=listed, queries=(query,),
    )


def _miss(listing: str, query: str, considered: int, reason: str) -> Resolution:
    return Resolution(None, listing, considered, reason, queries=(query,))


def _no_match(listing: str, attempts: list[Resolution]) -> Resolution:
    """No attempt matched. Report the one that got furthest, and say what was tried."""
    if not attempts:
        return Resolution(None, listing, 0, f"Nothing was searched for {listing!r}.")
    best = max(attempts, key=lambda attempt: attempt.considered)
    tried = tuple(query for attempt in attempts for query in attempt.queries)
    if len(tried) == 1:
        return Resolution(
            None, listing, best.considered, best.reason,
            runner_up=best.runner_up, candidates=best.candidates, queries=tried,
        )
    return Resolution(
        None, listing, best.considered,
        f"The name was searched as {listing!r} and then narrowed to "
        f"{', '.join(repr(query) for query in tried[1:])}. {best.reason}",
        runner_up=best.runner_up, candidates=best.candidates, queries=tried,
    )


# -- scoring -------------------------------------------------------------------


def _score(
    name_tokens: frozenset[str], name_words: frozenset[str], collapsed_query: str,
    candidate: _Candidate,
) -> _Score:
    """How well one candidate explains the listing. Confidence 0.0 means no proposal."""
    if not name_tokens:
        return _Score(0.0, frozenset(), "")
    matched = name_tokens & candidate.words

    # DigiKey returned exactly the part number that was asked for. Strongest of
    # all, and the reason the last-resort part-number search works at all.
    if collapsed_query == _collapsed(candidate.mpn) and mpn_shaped(candidate.mpn):
        return _Score(
            CONFIDENCE_EXACT, matched,
            f"DigiKey returned exactly the part number {candidate.mpn!r} for this listing.",
        )

    # A titled listing that spells out a part number is selling that part,
    # however much else the title adds. Requiring coverage here would fail
    # exactly the verbose retail titles this feature exists for.
    if _mpn_in_name(candidate.mpn, name_words):
        return _Score(
            CONFIDENCE_MPN_IN_NAME, matched,
            f"The listing names DigiKey's part number {candidate.mpn!r}.",
        )

    coverage = len(matched) / len(name_tokens)
    distinctive = any(len(word) >= MIN_DISTINCTIVE for word in matched)
    if coverage >= MIN_COVERAGE and len(matched) >= MIN_MATCHES and distinctive:
        return _Score(
            CONFIDENCE_BY_NAME, matched,
            f"Every word of the listing is described by DigiKey's {candidate.mpn!r} "
            f"({', '.join(sorted(matched))}), though the listing does not name the part number.",
        )
    return _Score(0.0, matched, "")


def _mpn_in_name(mpn: str, name_words: frozenset[str]) -> bool:
    """Whether the listing contains the candidate's part number as a word.

    Compared with punctuation removed on both sides, so a listing writing
    "BME-280" still matches the part number BME280. The comparison is per word
    rather than against the whole name: joining the name up would let a part
    number match across a boundary, and "MPU-6050 MPU6050" does contain
    "MPU6050M" once the separators are gone.
    """
    needle = _collapsed(mpn)
    return len(needle) >= 4 and any(needle in word for word in name_words)


def _products(response: dict[str, Any]) -> list[Any]:
    """Every product DigiKey returned, exact matches first."""
    products: list[Any] = []
    for key in ("ExactMatches", "Products"):
        found = response.get(key)
        if isinstance(found, list):
            products.extend(found)
    return products


def _candidate(product: Any) -> _Candidate | None:
    """DigiKey's product reduced to a proposable part, or None if unusable."""
    if not isinstance(product, dict):
        return None
    mpn = product.get("ManufacturerProductNumber")
    if not isinstance(mpn, str) or not mpn.strip():
        return None
    mpn = mpn.strip()
    # A catalogue entry whose part number is not shaped like one is not
    # something to put into a lifecycle lookup. This is what keeps a
    # marketplace's own listing number out: Adafruit's board is "2652".
    if not mpn_shaped(mpn):
        return None
    manufacturer = product.get("Manufacturer")
    name = manufacturer.get("Name") if isinstance(manufacturer, dict) else None
    if not isinstance(name, str) or not name.strip():
        return None
    product_url = product.get("ProductUrl")
    located = product_url.strip() if isinstance(product_url, str) else ""
    return _Candidate(
        mpn=mpn,
        manufacturer=name.strip(),
        words=_tokens(" ".join(filter(None, (mpn, name, *_description_text(product))))),
        product_url=located or None,
    )


def _description_text(product: dict[str, Any]) -> list[str]:
    """The descriptive strings DigiKey attaches to a product, in any shape."""
    text: list[str] = []
    for key in ("Description", "ProductDescription", "DetailedDescription", "Name"):
        value = product.get(key)
        if isinstance(value, str):
            text.append(value)
        elif isinstance(value, dict):
            text.extend(
                item for item in value.values() if isinstance(item, str)
            )
    return text


def _tokens(text: str) -> frozenset[str]:
    """The words that carry meaning, punctuation and case removed."""
    return frozenset(
        word for word in re.split(r"[^A-Z0-9]+", text.upper())
        if word and word not in _STOPWORDS
    )


def _collapsed(text: str) -> str:
    """The text with everything but letters and digits removed."""
    return re.sub(r"[^A-Z0-9]+", "", text.upper())


def _collapsed_words(text: str) -> frozenset[str]:
    """Each word of the text collapsed on its own, so a match cannot span two."""
    return frozenset(
        collapsed for collapsed in (_collapsed(word) for word in text.split()) if collapsed
    )


def _same_part(left: _Candidate, right: _Candidate) -> bool:
    """Whether two DigiKey rows describe the same orderable part."""
    return (
        _collapsed(left.mpn) == _collapsed(right.mpn)
        and left.manufacturer.casefold() == right.manufacturer.casefold()
    )


def _evidence(
    candidate: _Candidate, listing: str, query: str, confidence: float, why: str,
    retrieved_at: str, evidence_id: str,
) -> Evidence:
    """One record tying the listing to the part DigiKey matched it against."""
    locator = candidate.product_url or (
        "https://www.digikey.com/en/products?keywords=" + quote(query, safe="")
    )
    return {
        "evidence_id": evidence_id,
        "subject": {"kind": "mpn", "value": candidate.mpn, "namespace": candidate.manufacturer},
        "claim": f"DigiKey keyword search matches the listing {listing!r} to {candidate.mpn!r}.",
        "source_locator": locator,
        "publisher": "DigiKey",
        "retrieved_at": retrieved_at,
        "published_on": None,
        "effective_on": None,
        "limitations": [
            why,
            f"The listing's own words were searched for as {query!r}.",
            "This is a name match, not a confirmed identity: the listing named a "
            "product in shopper's words and DigiKey was searched for them.",
            f"Proposed with confidence {confidence:.2f}; treat as unverified until checked.",
        ],
    }
