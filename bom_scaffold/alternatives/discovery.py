"""Discovery mechanics for W4: fetching, extracting, merging, evidence.

Python owns every fact here. This module calls the sources through the cache,
reads their payloads into a neutral shape, merges duplicates, ranks what
survives and turns it into contract records. No model is involved, and nothing
in this module reads the environment or builds a client: callers inject the
clients they want used, and a missing client means that source did not run.

Ranking follows the architecture: DigiKey's own ``SubstituteType`` first
(Direct, Parametric Equivalent, Upgrade, Similar), parametric hits last,
because a cross list is a distributor's equivalence claim while a parametric
hit only means "matches the filters we chose".
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..contracts import Evidence, PartIdentity, ReplacementCandidate
from ..clients.digikey import DigiKeyClient, DigiKeyError, DigiKeyNoRecord
from ..clients.nexar import NexarClient, NexarError, NexarNoRecord
from .cache import W4Cache


SOURCE_DIGIKEY = "digikey"
SOURCE_NEXAR = "nexar"
SOURCE_PARAMETRIC = "digikey_parametric"

PUBLISHERS = {
    SOURCE_DIGIKEY: "DigiKey",
    SOURCE_NEXAR: "Nexar",
    SOURCE_PARAMETRIC: "DigiKey",
}

CANDIDATE_CAP = 8

# Lower sorts first. A cross list is somebody's equivalence claim; a parametric
# hit is only "matches the filters we chose". Nexar publishes no substitute
# type, so its similarParts rank with Similar.
SUBSTITUTE_RANK = {
    "direct": 1,
    "parametric equivalent": 2,
    "upgrade": 3,
    "similar": 4,
}
UNTYPED_CROSS_RANK = 4
PARAMETRIC_RANK = 5

# DigiKey writes a dash where a part has no published value for a parameter.
# It is the absence of a value, not a value, so it never becomes a claim: the
# attribute is simply missing, which is what "unknown stays unknown" means.
# Offering it as a filter choice cost a live run its whole parametric search.
PLACEHOLDER_VALUES = frozenset(
    {"", "-", "--", "–", "—", "n/a", "na", "none", "not applicable"}
)

STOCK_LIMITATION = "Snapshot of distributor stock; stock is not compatibility."
SPEC_LIMITATION = "Published catalogue value; test conditions are not restated."

# Packaging suffixes that mark the same die in a different reel or tube. Kept
# deliberately short and explicit: the raw string is always preserved.
_PACKAGING_SUFFIXES = ("-nd", "-tr", "-t", "ct")


def now_iso() -> str:
    """Retrieval time as ISO 8601 with a timezone, per the contract rules."""
    return datetime.now(timezone.utc).isoformat()


def normalize_mpn(value: str | None) -> str:
    """Explicit rules only: trim, collapse, casefold, strip packaging tails."""
    text = " ".join((value or "").split()).casefold()
    for suffix in _PACKAGING_SUFFIXES:
        if len(text) > len(suffix) + 2 and text.endswith(suffix):
            return text[: -len(suffix)]
    return text


def normalize_manufacturer(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def candidate_id(original: PartIdentity, mpn: str, manufacturer: str | None) -> str:
    """Deterministic id from the original, the proposed MPN and its maker."""
    digest = _digest(
        normalize_mpn(original.get("value")),
        normalize_manufacturer(original.get("namespace")),
        normalize_mpn(mpn),
        normalize_manufacturer(manufacturer),
    )
    return f"cand_{digest}"


def evidence_id(subject: PartIdentity, claim: str, locator: str) -> str:
    digest = _digest(
        normalize_mpn(subject.get("value")),
        normalize_manufacturer(subject.get("namespace")),
        claim,
        locator,
    )
    return f"ev_{digest}"


def _digest(*parts: str) -> str:
    joined = "\0".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:10]


def is_placeholder(value: Any) -> bool:
    """True when a source published no value, however it spelled that."""
    return str(value if value is not None else "").strip().casefold() in PLACEHOLDER_VALUES


def mpn_identity(mpn: str, manufacturer: str | None) -> PartIdentity:
    return {"kind": "mpn", "value": mpn, "namespace": manufacturer}


@dataclass
class SourceResult:
    """One source's answer, before any interpretation.

    ``status`` is ``ok`` when records came back, ``empty`` when the source
    answered but knows nothing, and ``failed`` when it could not be asked.
    An empty search is not a failed one.
    """

    source: str
    query: Any
    status: str
    raw: Any | None = None
    retrieved_at: str | None = None
    error_code: str | None = None
    from_cache: bool = False

    @property
    def failed(self) -> bool:
        return self.status == "failed"


@dataclass
class RawCandidate:
    """A candidate as one source described it, before merging."""

    mpn: str
    manufacturer: str | None
    source: str
    retrieved_at: str
    substitute_type: str | None = None
    product_url: str | None = None
    digikey_product_number: str | None = None
    quantity_available: int | None = None
    description: str | None = None
    specifications: list[tuple[str, str]] = field(default_factory=list)
    lifecycle_label: str | None = None

    @property
    def rank(self) -> int:
        if self.source == SOURCE_PARAMETRIC:
            return PARAMETRIC_RANK
        if not self.substitute_type:
            return UNTYPED_CROSS_RANK
        return SUBSTITUTE_RANK.get(
            self.substitute_type.strip().casefold(), UNTYPED_CROSS_RANK
        )


@dataclass
class MergedCandidate:
    """One candidate after duplicates from every source are collapsed."""

    mpn: str
    manufacturer: str | None
    records: list[RawCandidate]

    @property
    def found_by(self) -> list[str]:
        return sorted({record.source for record in self.records})

    @property
    def substitute_types(self) -> list[str]:
        return sorted(
            {record.substitute_type for record in self.records if record.substitute_type}
        )

    @property
    def rank(self) -> int:
        return min(record.rank for record in self.records)

    @property
    def quantity_available(self) -> int | None:
        quantities = [
            record.quantity_available
            for record in self.records
            if isinstance(record.quantity_available, int)
        ]
        return max(quantities) if quantities else None

    @property
    def specifications(self) -> list[tuple[str, str]]:
        seen: dict[str, str] = {}
        for record in self.records:
            for name, value in record.specifications:
                seen.setdefault(name, value)
        return sorted(seen.items())

    @property
    def product_url(self) -> str | None:
        for record in self.records:
            if record.product_url:
                return record.product_url
        return None

    @property
    def retrieved_at(self) -> str:
        return min(record.retrieved_at for record in self.records)


# --------------------------------------------------------------------------
# Fetching, always through the cache
# --------------------------------------------------------------------------


def fetch_digikey_crosses(
    client: DigiKeyClient | None,
    cache: W4Cache,
    mpn: str,
    manufacturer: str | None = None,
) -> SourceResult:
    """DigiKey Substitutions for one exact MPN."""
    query = {"operation": "substitutions", "mpn": mpn, "manufacturer": manufacturer}

    def call() -> tuple[Any, str]:
        payload = client.substitutions(mpn)
        substitutes = payload.get("ProductSubstitutes") or []
        return payload, "ok" if substitutes else "empty"

    return _fetch(
        cache=cache,
        source=SOURCE_DIGIKEY,
        operation="crosses",
        query=query,
        client=client,
        call=call,
        no_record=DigiKeyNoRecord,
        error=DigiKeyError,
    )


def fetch_nexar_crosses(
    client: NexarClient | None,
    cache: W4Cache,
    mpn: str,
    manufacturer: str | None = None,
    limit: int = 1,
) -> SourceResult:
    """Nexar similarParts for one exact MPN.

    The limit is part of the cache key: a recording made for one match must
    not answer a request for more.
    """
    query = {
        "operation": "similar_parts",
        "mpn": mpn,
        "manufacturer": manufacturer,
        "limit": limit,
    }

    def call() -> tuple[Any, str]:
        payload = client.similar_parts(mpn, manufacturer, limit=limit)
        return payload, "ok" if _nexar_similar(payload) else "empty"

    return _fetch(
        cache=cache,
        source=SOURCE_NEXAR,
        operation="crosses",
        query=query,
        client=client,
        call=call,
        no_record=NexarNoRecord,
        error=NexarError,
    )


def fetch_parametric(
    client: DigiKeyClient | None,
    cache: W4Cache,
    *,
    keywords: str,
    category_id: int | str | None,
    parametric_filters: Mapping[int | str, Sequence[int | str]] | None,
    limit: int = 10,
) -> SourceResult:
    """KeywordSearch call 2: the search with the chosen filters applied."""
    query = {
        "operation": "keyword_search",
        "keywords": keywords,
        "category_id": category_id,
        "filters": _canonical_filters(parametric_filters),
        "limit": limit,
    }

    def call() -> tuple[Any, str]:
        payload = client.keyword_search(
            keywords,
            limit=limit,
            category_id=category_id,
            parametric_filters=parametric_filters,
        )
        return payload, "ok" if (payload.get("Products") or []) else "empty"

    return _fetch(
        cache=cache,
        source=SOURCE_PARAMETRIC,
        operation="parametric",
        query=query,
        client=client,
        call=call,
        no_record=DigiKeyNoRecord,
        error=DigiKeyError,
    )


def fetch_filter_options(
    client: DigiKeyClient | None,
    cache: W4Cache,
    *,
    category_id: int | str,
    keywords: str = "",
) -> SourceResult:
    """KeywordSearch call 1: the filter options a leaf category offers.

    Cached per category, not per part, so every later part in that category
    reuses it.
    """
    query = {"operation": "filter_options", "category_id": category_id, "keywords": keywords}

    def call() -> tuple[Any, str]:
        payload = client.category_filter_options(keywords, category_id=category_id)
        options = (payload.get("FilterOptions") or {}).get("ParametricFilters") or []
        return payload, "ok" if options else "empty"

    return _fetch(
        cache=cache,
        source=SOURCE_DIGIKEY,
        operation="filter_options",
        query=query,
        client=client,
        call=call,
        no_record=DigiKeyNoRecord,
        error=DigiKeyError,
    )


def fetch_product_details(
    client: DigiKeyClient | None,
    cache: W4Cache,
    product_number: str,
) -> SourceResult:
    """ProductDetails for one part: specifications, status and stock together.

    Cached under ``stock``, the shortest of the freshness rules, because one
    payload carries all three and the cache stores it whole. A stale
    specification is harmless, a stale quantity is not, so the mixed payload
    takes the strictest TTL that applies to any part of it. The cost is
    re-fetching specifications daily; the alternative is publishing a stock
    figure up to a month old as if it were current.
    """
    query = {"operation": "product_details", "product_number": product_number}

    def call() -> tuple[Any, str]:
        payload = client.product_details(product_number)
        return payload, "ok" if payload.get("Product") else "empty"

    return _fetch(
        cache=cache,
        source=SOURCE_DIGIKEY,
        operation="stock",
        query=query,
        client=client,
        call=call,
        no_record=DigiKeyNoRecord,
        error=DigiKeyError,
    )


def _fetch(
    *,
    cache: W4Cache,
    source: str,
    operation: str,
    query: Mapping[str, Any],
    client: Any,
    call: Callable[[], tuple[Any, str]],
    no_record: type[Exception],
    error: type[Exception],
) -> SourceResult:
    """Cache first, then the source. A missing client never reaches the network."""
    cached = cache.get(source, operation, query)
    if cached is not None:
        return SourceResult(
            source=source,
            query=query,
            status=cached.status,
            raw=cached.payload,
            retrieved_at=cached.retrieved_at,
            error_code=cached.error_code,
            from_cache=True,
        )

    if client is None:
        # Live calls are opt-in, so this is a source that did not run rather
        # than one that answered.
        return SourceResult(
            source=source,
            query=query,
            status="failed",
            error_code="w4_live_calls_disabled",
        )

    try:
        payload, status = call()
    except no_record as exc:
        stored = cache.put(
            source, operation, query, status="empty", error_code=getattr(exc, "code", None)
        )
        return SourceResult(
            source=source,
            query=query,
            status="empty",
            retrieved_at=stored.retrieved_at,
            error_code=getattr(exc, "code", None),
        )
    except error as exc:
        stored = cache.put(
            source, operation, query, status="failed", error_code=getattr(exc, "code", None)
        )
        return SourceResult(
            source=source,
            query=query,
            status="failed",
            retrieved_at=stored.retrieved_at,
            error_code=getattr(exc, "code", None),
        )

    stored = cache.put(source, operation, query, status=status, payload=payload)
    return SourceResult(
        source=source,
        query=query,
        status=status,
        raw=payload,
        retrieved_at=stored.retrieved_at,
    )


def run_crosses(
    *,
    cache: W4Cache,
    mpn: str,
    manufacturer: str | None,
    digikey_client: DigiKeyClient | None,
    nexar_client: NexarClient | None,
    nexar_limit: int = 1,
) -> list[SourceResult]:
    """Ask the cross sources that have a client. One failing never stops the other.

    A missing Nexar client means Nexar was not asked, so it is left out of the
    results rather than reported as a failed source; DigiKey is required, so a
    missing DigiKey client still returns a source that did not run.
    """
    jobs = [
        lambda: fetch_digikey_crosses(digikey_client, cache, mpn, manufacturer),
    ]
    if nexar_client is not None:
        jobs.append(
            lambda: fetch_nexar_crosses(
                nexar_client, cache, mpn, manufacturer, limit=nexar_limit
            )
        )
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return [future.result() for future in [pool.submit(job) for job in jobs]]


# --------------------------------------------------------------------------
# Reading payloads into candidates
# --------------------------------------------------------------------------


def extract_candidates(result: SourceResult) -> list[RawCandidate]:
    """Read one source's payload into candidates, dropping nothing silently."""
    if result.status != "ok" or result.raw is None:
        return []
    retrieved_at = result.retrieved_at or now_iso()
    if result.source == SOURCE_DIGIKEY:
        return _digikey_substitutes(result.raw, retrieved_at)
    if result.source == SOURCE_NEXAR:
        return _nexar_candidates(result.raw, retrieved_at)
    if result.source == SOURCE_PARAMETRIC:
        return _parametric_candidates(result.raw, retrieved_at)
    return []


def _digikey_substitutes(payload: Any, retrieved_at: str) -> list[RawCandidate]:
    candidates = []
    for item in (payload or {}).get("ProductSubstitutes") or []:
        mpn = (item.get("ManufacturerProductNumber") or "").strip()
        if not mpn:
            continue
        candidates.append(
            RawCandidate(
                mpn=mpn,
                manufacturer=((item.get("Manufacturer") or {}).get("Name") or "").strip()
                or None,
                source=SOURCE_DIGIKEY,
                retrieved_at=retrieved_at,
                substitute_type=item.get("SubstituteType"),
                product_url=item.get("ProductUrl"),
                digikey_product_number=item.get("DigiKeyProductNumber"),
                quantity_available=item.get("QuantityAvailable"),
                description=item.get("Description"),
            )
        )
    return candidates


def _nexar_similar(payload: Any) -> list[dict]:
    matches = ((payload or {}).get("data") or {}).get("supMultiMatch") or []
    for match in matches:
        for part in match.get("parts") or []:
            similar = part.get("similarParts") or []
            if similar:
                return similar
    return []


def _nexar_candidates(payload: Any, retrieved_at: str) -> list[RawCandidate]:
    candidates = []
    for part in _nexar_similar(payload):
        mpn = (part.get("mpn") or "").strip()
        if not mpn:
            continue
        specs = [
            ((spec.get("attribute") or {}).get("name") or "", spec.get("displayValue") or "")
            for spec in part.get("specs") or []
        ]
        candidates.append(
            RawCandidate(
                mpn=mpn,
                manufacturer=((part.get("manufacturer") or {}).get("name") or "").strip()
                or None,
                source=SOURCE_NEXAR,
                retrieved_at=retrieved_at,
                product_url=part.get("octopartUrl"),
                quantity_available=part.get("totalAvail"),
                description=part.get("shortDescription"),
                specifications=[(name, value) for name, value in specs if name and value],
            )
        )
    return candidates


def _parametric_candidates(payload: Any, retrieved_at: str) -> list[RawCandidate]:
    candidates = []
    for product in (payload or {}).get("Products") or []:
        mpn = (product.get("ManufacturerProductNumber") or "").strip()
        if not mpn:
            continue
        specs = [
            (parameter.get("ParameterText") or "", parameter.get("ValueText") or "")
            for parameter in product.get("Parameters") or []
        ]
        candidates.append(
            RawCandidate(
                mpn=mpn,
                manufacturer=((product.get("Manufacturer") or {}).get("Name") or "").strip()
                or None,
                source=SOURCE_PARAMETRIC,
                retrieved_at=retrieved_at,
                product_url=product.get("ProductUrl"),
                quantity_available=product.get("QuantityAvailable"),
                description=product.get("Description", {}).get("ProductDescription")
                if isinstance(product.get("Description"), dict)
                else product.get("Description"),
                specifications=[(name, value) for name, value in specs if name and value],
                lifecycle_label=(product.get("ProductStatus") or {}).get("Status"),
            )
        )
    return candidates


def filter_options_for_model(payload: Any) -> list[dict[str, Any]]:
    """The parametric filters a category offers, in a shape M5 can enumerate.

    The full list runs to hundreds of values per filter, far past the model's
    context, so pruning happens before this is offered to it. Here it is only
    flattened; choosing what to show is M5's job.
    """
    options = ((payload or {}).get("FilterOptions") or {}).get("ParametricFilters") or []
    flattened = []
    for filter_option in options:
        values = [
            {
                "value_id": str(value.get("ValueId")),
                "value_name": value.get("ValueName"),
                "product_count": value.get("ProductCount"),
            }
            for value in filter_option.get("FilterValues") or []
            if value.get("ValueId") is not None
        ]
        if not values:
            continue
        flattened.append(
            {
                "parameter_id": filter_option.get("ParameterId"),
                "parameter_name": filter_option.get("ParameterName"),
                "values": values,
            }
        )
    return flattened


def leaf_category_id(product_details: Any) -> tuple[int | None, str | None]:
    """Descend to the leaf category: parametric filters exist only there.

    ``CC2400-RTB1`` reports category 37 (*RF and Wireless*), which offers no
    parametric filters at all; its child 879 (*RF Transceiver ICs*) offers 21.
    """
    node = ((product_details or {}).get("Product") or {}).get("Category") or {}
    category_id = node.get("CategoryId")
    name = node.get("Name")
    while node.get("ChildCategories"):
        node = node["ChildCategories"][0]
        category_id = node.get("CategoryId")
        name = node.get("Name")
    return category_id, name


# --------------------------------------------------------------------------
# Merge and rank
# --------------------------------------------------------------------------


def merge_and_rank(
    candidates: Iterable[RawCandidate],
    *,
    original_mpn: str,
    cap: int = CANDIDATE_CAP,
) -> tuple[list[MergedCandidate], int]:
    """Collapse duplicates, rank, then cap. Returns the kept list and the drop count.

    DigiKey lists one row per product variation, so the same MPN arrives
    several times with different quantities; those become one candidate.
    """
    original_key = normalize_mpn(original_mpn)
    grouped: dict[tuple[str, str], MergedCandidate] = {}
    for record in candidates:
        key = (normalize_mpn(record.mpn), normalize_manufacturer(record.manufacturer))
        if key[0] == original_key:
            continue  # the original is never its own replacement
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = MergedCandidate(
                mpn=record.mpn, manufacturer=record.manufacturer, records=[record]
            )
        else:
            existing.records.append(record)

    ordered = sorted(
        grouped.values(),
        key=lambda merged: (merged.rank, normalize_mpn(merged.mpn)),
    )
    if len(ordered) <= cap:
        return ordered, 0
    return ordered[:cap], len(ordered) - cap


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------


def build_evidence(
    merged: MergedCandidate,
    *,
    details: Any | None = None,
    retrieved_at: str | None = None,
) -> list[Evidence]:
    """One Evidence record per published claim, each dated and attributed.

    Specifications, lifecycle status and stock are separate records: stock is
    availability, never compatibility, and its limitation says so.
    """
    subject = mpn_identity(merged.mpn, merged.manufacturer)
    stamp = retrieved_at or merged.retrieved_at
    records: list[Evidence] = []

    detail_product = ((details or {}).get("Product") or {}) if details else {}
    locator = (
        detail_product.get("ProductUrl")
        or merged.product_url
        or f"urn:mpn:{merged.mpn}"
    )

    for name, value in merged.specifications:
        if is_placeholder(value):
            continue
        records.append(
            _evidence(
                subject,
                claim=f'{PUBLISHERS[merged.records[0].source]} lists {name} = "{value}"',
                locator=merged.product_url or locator,
                publisher=PUBLISHERS[merged.records[0].source],
                retrieved_at=stamp,
                limitations=[SPEC_LIMITATION],
            )
        )

    for parameter in detail_product.get("Parameters") or []:
        name = parameter.get("ParameterText") or parameter.get("Parameter")
        value = parameter.get("ValueText") or parameter.get("Value")
        if not name or is_placeholder(value):
            continue
        records.append(
            _evidence(
                subject,
                claim=f'DigiKey lists {name} = "{value}"',
                locator=locator,
                publisher="DigiKey",
                retrieved_at=stamp,
                limitations=[SPEC_LIMITATION],
            )
        )

    status = (detail_product.get("ProductStatus") or {}).get("Status")
    lifecycle = status or merged.records[0].lifecycle_label
    if lifecycle and not is_placeholder(lifecycle):
        records.append(
            _evidence(
                subject,
                claim=f'DigiKey lists the product status as "{lifecycle}"',
                locator=locator,
                publisher="DigiKey",
                retrieved_at=stamp,
                limitations=[
                    "Lifecycle wording is the distributor's, not the manufacturer's."
                ],
            )
        )

    quantity = detail_product.get("QuantityAvailable")
    if quantity is None:
        quantity = merged.quantity_available
    if quantity is not None:
        publisher = "DigiKey" if detail_product else PUBLISHERS[merged.records[0].source]
        records.append(
            _evidence(
                subject,
                claim=f"{publisher} reported {quantity} units available",
                locator=locator,
                publisher=publisher,
                retrieved_at=stamp,
                limitations=[STOCK_LIMITATION],
            )
        )

    for substitute_type in merged.substitute_types:
        records.append(
            _evidence(
                subject,
                claim=f'DigiKey lists this part as a "{substitute_type}" substitute',
                locator=merged.product_url or locator,
                publisher="DigiKey",
                retrieved_at=stamp,
                limitations=["A distributor's equivalence claim, not an approval."],
            )
        )

    return _deduplicate(records)


def _evidence(
    subject: PartIdentity,
    *,
    claim: str,
    locator: str,
    publisher: str,
    retrieved_at: str,
    limitations: list[str],
) -> Evidence:
    return {
        "evidence_id": evidence_id(subject, claim, locator),
        "subject": subject,
        "claim": claim,
        "source_locator": locator,
        "publisher": publisher,
        "retrieved_at": retrieved_at,
        "published_on": None,
        "effective_on": None,
        "limitations": list(limitations),
    }


def _deduplicate(records: list[Evidence]) -> list[Evidence]:
    seen: dict[str, Evidence] = {}
    for record in records:
        seen.setdefault(record["evidence_id"], record)
    return list(seen.values())


def build_candidate(
    merged: MergedCandidate,
    *,
    original: PartIdentity,
    reason: str,
    evidence: list[Evidence],
) -> ReplacementCandidate:
    """A ReplacementCandidate with exactly the contract's field names."""
    return {
        "candidate_id": candidate_id(original, merged.mpn, merged.manufacturer),
        "original": original,
        "proposed": mpn_identity(merged.mpn, merged.manufacturer),
        "reason": reason,
        "specifications": list(evidence),
        "evidence_ids": [record["evidence_id"] for record in evidence],
    }


def describe_candidate(merged: MergedCandidate) -> str:
    """The Python template used until the model writes a reason in M5."""
    sources = ", ".join(merged.found_by)
    if merged.substitute_types:
        claim = "listed by DigiKey as " + ", ".join(
            f"a {kind} substitute" for kind in merged.substitute_types
        )
    elif merged.found_by == [SOURCE_PARAMETRIC]:
        claim = "found by parametric search on the original's category filters"
    else:
        claim = "listed as a similar part"
    return (
        f"{merged.mpn} was {claim} (source: {sources}). "
        "Specifications and availability are attached as evidence; "
        "suitability has not been checked."
    )


def missing_information(merged: MergedCandidate, evidence: list[Evidence]) -> list[str]:
    """What the sources did not publish. Missing is unknown, not a mismatch."""
    gaps = []
    if not any("lists" in record["claim"] for record in evidence):
        gaps.append("published specifications")
    if not any(STOCK_LIMITATION in record["limitations"] for record in evidence):
        gaps.append("distributor stock")
    if not any("product status" in record["claim"] for record in evidence):
        gaps.append("lifecycle status")
    if merged.manufacturer is None:
        gaps.append("manufacturer")
    return gaps


def _canonical_filters(
    filters: Mapping[int | str, Sequence[int | str]] | None,
) -> str:
    if not filters:
        return ""
    return json.dumps(
        {str(key): sorted(str(value) for value in values) for key, values in filters.items()},
        sort_keys=True,
    )
