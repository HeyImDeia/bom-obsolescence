"""Workstream 4: replacement research through Alternative Finder.

Discovery is Python's work: this module validates the entry, verifies any
successor named in a PCN, asks the cross sources concurrently, runs the
parametric search from filters it is given, merges and ranks what comes back,
and attaches dated evidence for every specification and stock claim. The model
layer arrives in M5 and only writes language; ``invoke_alternative_finder``
is wired end to end in M6.

One part per call. Nothing here loops over a BOM.

Live calls are opt-in twice over: ``W4_LIVE_CALLS`` must be set for this module
to build any client at all, and Nexar additionally honours its own
``NEXAR_LIVE_CALLS`` gate. Without them the sources are absent rather than
silent, and each reports itself as a source that did not run.
"""
from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .contracts import (
    AlternativeSearchRequest,
    AlternativeSearchResult,
    Evidence,
    Issue,
    Outcome,
    PartIdentity,
)
from .digikey import DigiKeyClient, DigiKeyError
from .nexar import NexarClient, NexarError
from .w4_cache import W4Cache
from .w4_discovery import (
    SOURCE_DIGIKEY,
    SOURCE_NEXAR,
    SOURCE_PARAMETRIC,
    MergedCandidate,
    RawCandidate,
    SourceResult,
    build_candidate,
    build_evidence,
    describe_candidate,
    extract_candidates,
    fetch_parametric,
    fetch_product_details,
    merge_and_rank,
    missing_information,
    mpn_identity,
    normalize_manufacturer,
    normalize_mpn,
    run_crosses,
)


SCOPE = "invoke_alternative_finder"
W4_LIVE_FLAG = "W4_LIVE_CALLS"
_ENABLED_VALUES = {"1", "true", "yes", "on"}

# A successor that is itself finished is no successor. DigiKey's wording, not
# the manufacturer's, so the match is deliberately loose.
_OBSOLETE_MARKERS = ("obsolete", "discontinued")


def live_calls_enabled() -> bool:
    """True when the operator has opted in to W4 reaching the network."""
    return os.getenv(W4_LIVE_FLAG, "").strip().casefold() in _ENABLED_VALUES


@dataclass
class Sources:
    """The clients discovery may use. ``None`` means that source did not run."""

    cache: W4Cache
    digikey: DigiKeyClient | None = None
    nexar: NexarClient | None = None
    nexar_limit: int = 1


def build_sources(
    cache: W4Cache, *, allow_live: bool | None = None
) -> tuple[Sources, list[Issue]]:
    """Build the clients the flags permit, reporting configuration problems."""
    allow = live_calls_enabled() if allow_live is None else allow_live
    if not allow:
        return Sources(cache=cache), []

    issues: list[Issue] = []
    digikey: DigiKeyClient | None = None
    nexar: NexarClient | None = None
    try:
        digikey = DigiKeyClient.from_environment()
    except DigiKeyError as exc:
        issues.append(_issue("operational", exc.code, str(exc), f"{SCOPE}:sources:digikey"))
    try:
        nexar = NexarClient.from_environment()
    except NexarError as exc:
        issues.append(_issue("operational", exc.code, str(exc), f"{SCOPE}:sources:nexar"))
    return Sources(cache=cache, digikey=digikey, nexar=nexar), issues


# --------------------------------------------------------------------------
# Entry
# --------------------------------------------------------------------------


@dataclass
class Entry:
    """The validated original, or the reason it cannot be worked on."""

    identity: PartIdentity | None
    issues: list[Issue] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def supported(self) -> bool:
        return self.identity is not None


def validate_entry(request: AlternativeSearchRequest, sources: Sources) -> Entry:
    """Require an exact MPN with a manufacturer, resolving a distributor number.

    Same rule as W3's lookup: anything that cannot be pinned to one MPN and
    one manufacturer is unsupported rather than guessed at.
    """
    original = request.get("original") or {}
    kind = original.get("kind")
    value = (original.get("value") or "").strip()
    namespace = (original.get("namespace") or "").strip() or None

    if not value:
        return Entry(None, [_issue(
            "unsupported",
            "w4_identity_missing",
            "The request carries no identifier to search on.",
            f"{SCOPE}:entry",
        )])

    if kind == "mpn":
        if not namespace:
            return Entry(None, [_issue(
                "unsupported",
                "w4_manufacturer_unknown",
                f"{value} has no manufacturer, so an exact match cannot be confirmed.",
                f"{SCOPE}:entry",
            )])
        return Entry(mpn_identity(value, namespace))

    if kind == "distributor":
        return _resolve_distributor_number(value, namespace, sources)

    return Entry(None, [_issue(
        "unsupported",
        "w4_identity_unsupported",
        f"Identity kind {kind!r} is not a manufacturer part number.",
        f"{SCOPE}:entry",
    )])


def _resolve_distributor_number(
    value: str, namespace: str | None, sources: Sources
) -> Entry:
    """A distributor number becomes an MPN only through a lookup, never by edit."""
    result = fetch_product_details(sources.digikey, sources.cache, value)
    if result.status != "ok":
        return Entry(None, [_issue(
            "unsupported",
            result.error_code or "w4_identity_unresolved",
            f"{value} could not be resolved to a manufacturer part number.",
            f"{SCOPE}:entry",
        )])
    product = (result.raw or {}).get("Product") or {}
    mpn = (product.get("ManufacturerProductNumber") or "").strip()
    manufacturer = ((product.get("Manufacturer") or {}).get("Name") or "").strip() or None
    if not mpn or not manufacturer:
        return Entry(None, [_issue(
            "unsupported",
            "w4_identity_unresolved",
            f"{value} resolved without a manufacturer part number and manufacturer.",
            f"{SCOPE}:entry",
        )])
    identity = mpn_identity(mpn, manufacturer)
    evidence = build_evidence(
        MergedCandidate(
            mpn=mpn,
            manufacturer=manufacturer,
            records=[RawCandidate(
                mpn=mpn,
                manufacturer=manufacturer,
                source=SOURCE_DIGIKEY,
                retrieved_at=result.retrieved_at or "",
            )],
        ),
        details=result.raw,
        retrieved_at=result.retrieved_at,
    )
    return Entry(identity, [], evidence)


# --------------------------------------------------------------------------
# PCN successor [D8-1]
# --------------------------------------------------------------------------


@dataclass
class SuccessorCheck:
    """One proposed successor and what Python could confirm about it."""

    mpn: str
    evidence_id: str | None
    accepted: bool
    reason: str
    details: Any | None = None
    manufacturer: str | None = None
    retrieved_at: str | None = None


def verify_successors(
    successors: Iterable[Mapping[str, Any] | str],
    *,
    original: PartIdentity,
    lifecycle_evidence: Sequence[Evidence],
    sources: Sources,
) -> list[SuccessorCheck]:
    """Keep a successor only if the PCN really says it and DigiKey confirms it.

    Two gates, both Python's: the MPN must appear verbatim in the claim text
    of the evidence it was drawn from, and an exact ProductDetails lookup must
    return that same part, from a manufacturer that matches, in a status that
    is not obsolete. M5 supplies the candidates; it never decides.
    """
    by_id = {
        record.get("evidence_id"): record
        for record in lifecycle_evidence
        if isinstance(record, dict)
    }
    checks: list[SuccessorCheck] = []
    for item in successors:
        mpn = (item if isinstance(item, str) else item.get("mpn") or "").strip()
        source_evidence_id = None if isinstance(item, str) else item.get("evidence_id")
        if not mpn:
            continue

        claims = (
            [by_id[source_evidence_id]["claim"]]
            if source_evidence_id in by_id
            else [
                record.get("claim") or ""
                for record in lifecycle_evidence
                if isinstance(record, dict)
            ]
        )
        if not any(mpn.casefold() in (claim or "").casefold() for claim in claims):
            checks.append(SuccessorCheck(
                mpn=mpn,
                evidence_id=source_evidence_id,
                accepted=False,
                reason=(
                    f"{mpn} does not appear verbatim in the change notice text it "
                    "was attributed to."
                ),
            ))
            continue

        result = fetch_product_details(sources.digikey, sources.cache, mpn)
        if result.status != "ok":
            checks.append(SuccessorCheck(
                mpn=mpn,
                evidence_id=source_evidence_id,
                accepted=False,
                reason=f"{mpn} could not be confirmed with a product lookup.",
            ))
            continue

        product = (result.raw or {}).get("Product") or {}
        returned_mpn = (product.get("ManufacturerProductNumber") or "").strip()
        returned_maker = ((product.get("Manufacturer") or {}).get("Name") or "").strip()
        status = (product.get("ProductStatus") or {}).get("Status") or ""

        if normalize_mpn(returned_mpn) != normalize_mpn(mpn):
            checks.append(SuccessorCheck(
                mpn=mpn,
                evidence_id=source_evidence_id,
                accepted=False,
                reason=f"The lookup for {mpn} returned {returned_mpn or 'another part'}.",
            ))
            continue

        original_maker = normalize_manufacturer(original.get("namespace"))
        if original_maker and returned_maker and normalize_manufacturer(
            returned_maker
        ) != original_maker:
            checks.append(SuccessorCheck(
                mpn=mpn,
                evidence_id=source_evidence_id,
                accepted=False,
                reason=(
                    f"{mpn} is made by {returned_maker}, not the original's "
                    f"manufacturer {original.get('namespace')}."
                ),
            ))
            continue

        if any(marker in status.casefold() for marker in _OBSOLETE_MARKERS):
            checks.append(SuccessorCheck(
                mpn=mpn,
                evidence_id=source_evidence_id,
                accepted=False,
                reason=f'{mpn} is itself listed as "{status}".',
            ))
            continue

        checks.append(SuccessorCheck(
            mpn=mpn,
            evidence_id=source_evidence_id,
            accepted=True,
            reason=f'{mpn} is named in the change notice and listed as "{status}".',
            details=result.raw,
            manufacturer=returned_maker or original.get("namespace"),
            retrieved_at=result.retrieved_at,
        ))
    return checks


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


def run_discovery(
    request: AlternativeSearchRequest,
    sources: Sources,
    *,
    successors: Sequence[Mapping[str, Any] | str] = (),
    parametric_filters: Mapping[int | str, Sequence[int | str]] | None = None,
    parametric_keywords: str = "",
    parametric_category_id: int | str | None = None,
    extra_issues: Sequence[Issue] = (),
) -> Outcome[AlternativeSearchResult]:
    """Run the cascade for one part and return the contract's Outcome.

    ``successors`` and ``parametric_filters`` are supplied by the caller; in
    M5 they come from the model, and Python still verifies everything.
    """
    issues: list[Issue] = list(extra_issues)
    evidence: list[Evidence] = []

    entry = validate_entry(request, sources)
    issues.extend(entry.issues)
    evidence.extend(entry.evidence)
    if not entry.supported:
        return _outcome("unsupported", None, issues, evidence)
    original = entry.identity

    # PCN successor [D8-1]: a verified successor is the only candidate.
    lifecycle_evidence = ((request.get("lifecycle") or {}).get("evidence")) or []
    checks = verify_successors(
        successors,
        original=original,
        lifecycle_evidence=lifecycle_evidence,
        sources=sources,
    )
    for check in checks:
        if not check.accepted:
            issues.append(_issue(
                "uncertainty",
                "w4_successor_rejected",
                check.reason,
                f"{SCOPE}:successor",
                evidence_ids=[check.evidence_id] if check.evidence_id else None,
            ))
    accepted = [check for check in checks if check.accepted]
    if accepted:
        return _assemble(
            original=original,
            merged=[_successor_candidate(check) for check in accepted],
            details={check.mpn: check.details for check in accepted},
            issues=issues,
            evidence=evidence,
            request=request,
            source_results=[],
            status="complete",
        )

    # Crosses [D8-3] and parametric [D8-4] run together.
    source_results = run_crosses(
        cache=sources.cache,
        mpn=original["value"],
        manufacturer=original.get("namespace"),
        digikey_client=sources.digikey,
        nexar_client=sources.nexar,
        nexar_limit=sources.nexar_limit,
    )
    if parametric_filters:
        source_results.append(fetch_parametric(
            sources.digikey,
            sources.cache,
            keywords=parametric_keywords,
            category_id=parametric_category_id,
            parametric_filters=parametric_filters,
            limit=10,
        ))

    for result in source_results:
        if result.failed:
            issues.append(_issue(
                "operational",
                result.error_code or "w4_source_failed",
                f"The {result.source} search could not be completed.",
                f"{SCOPE}:crosses:{result.source}",
            ))

    if source_results and all(result.failed for result in source_results):
        return _outcome("failed", None, issues, evidence)

    raw_candidates: list[RawCandidate] = []
    for result in source_results:
        raw_candidates.extend(extract_candidates(result))

    merged, dropped = merge_and_rank(raw_candidates, original_mpn=original["value"])
    if dropped:
        # Truncation does not make the run partial: the cap is a designed
        # bound applied after a defined ordering, not a source or model
        # failure. It is reported as uncertainty so it stays visible.
        issues.append(_issue(
            "uncertainty",
            "w4_candidates_truncated",
            f"{len(merged) + dropped} candidates were found; the {len(merged)} "
            f"ranked highest by substitute type were kept and {dropped} lower-ranked "
            "ones were not carried forward.",
            f"{SCOPE}:merge",
        ))

    status = "partial" if any(result.failed for result in source_results) else "complete"
    return _assemble(
        original=original,
        merged=merged,
        details={},
        issues=issues,
        evidence=evidence,
        request=request,
        source_results=source_results,
        status=status,
    )


def _successor_candidate(check: SuccessorCheck) -> MergedCandidate:
    return MergedCandidate(
        mpn=check.mpn,
        manufacturer=check.manufacturer,
        records=[RawCandidate(
            mpn=check.mpn,
            manufacturer=check.manufacturer,
            source=SOURCE_DIGIKEY,
            retrieved_at=check.retrieved_at or "",
            substitute_type="Direct",
        )],
    )


def _assemble(
    *,
    original: PartIdentity,
    merged: Sequence[MergedCandidate],
    details: Mapping[str, Any],
    issues: list[Issue],
    evidence: list[Evidence],
    request: AlternativeSearchRequest,
    source_results: Sequence[SourceResult],
    status: str,
) -> Outcome[AlternativeSearchResult]:
    """Turn merged candidates into contract records, with their evidence."""
    candidates = []
    explanations: dict[str, str] = {}
    gaps: dict[str, list[str]] = {}

    for item in merged:
        candidate_evidence = build_evidence(item, details=details.get(item.mpn))
        reason = describe_candidate(item)
        candidate = build_candidate(
            item, original=original, reason=reason, evidence=candidate_evidence
        )
        candidates.append(candidate)
        explanations[candidate["candidate_id"]] = reason
        gaps[candidate["candidate_id"]] = missing_information(item, candidate_evidence)
        evidence.extend(candidate_evidence)

    questions = list(request.get("questions") or [])
    if not candidates:
        questions.append(_no_candidate_explanation(source_results))

    value: AlternativeSearchResult = {
        "candidates": candidates,
        "explanations": explanations,
        "missing_information": gaps,
        "unresolved_questions": questions,
    }
    return _outcome(status, value, issues, _deduplicate_evidence(evidence))


def _no_candidate_explanation(source_results: Sequence[SourceResult]) -> str:
    """An empty search is a completed search, and says why it was empty."""
    if not source_results:
        return "No source was asked for replacements."
    empties = [result.source for result in source_results if result.status == "empty"]
    failures = [result.source for result in source_results if result.failed]
    parts = []
    if empties:
        parts.append(f"{', '.join(empties)} answered but listed no alternatives")
    if failures:
        parts.append(f"{', '.join(failures)} could not be reached")
    return (
        "No replacement candidates were established: "
        + ("; ".join(parts) if parts else "no source returned a usable record")
        + "."
    )


def _deduplicate_evidence(records: Sequence[Evidence]) -> list[Evidence]:
    seen: dict[str, Evidence] = {}
    for record in records:
        seen.setdefault(record["evidence_id"], record)
    return list(seen.values())


def _issue(
    kind: str,
    code: str,
    message: str,
    scope: str,
    *,
    evidence_ids: Sequence[str] | None = None,
) -> Issue:
    issue: Issue = {"kind": kind, "code": code, "message": message, "scope": scope}
    if evidence_ids:
        issue["evidence_ids"] = list(evidence_ids)
    return issue


def _outcome(
    status: str,
    value: AlternativeSearchResult | None,
    issues: Sequence[Issue],
    evidence: Sequence[Evidence],
) -> Outcome[AlternativeSearchResult]:
    return {
        "status": status,
        "value": value,
        "issues": list(issues),
        "evidence": list(evidence),
    }


def invoke_alternative_finder(
    request: AlternativeSearchRequest,
) -> Outcome[AlternativeSearchResult]:
    """Boundary for candidate research and later explanation by the same logical role.

    Wired end to end in M6, on top of ``run_discovery`` and the model layer.
    """
    raise NotImplementedError("The Alternative Finder is wired end to end in M6")
