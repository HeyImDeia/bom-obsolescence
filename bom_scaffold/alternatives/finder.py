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

TEMPORARY: the Nexar cross-reference source is switched off (``NEXAR_ENABLED``
below), so replacement discovery runs on DigiKey alone. Flip that constant back
to ``True`` to restore Nexar; nothing else needs to change.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..contracts import (
    AlternativeSearchRequest,
    AlternativeSearchResult,
    Evidence,
    Issue,
    Outcome,
    PartIdentity,
    ReplacementCandidate,
)
from ..clients.digikey import DigiKeyClient, DigiKeyError
from ..clients.model_client import ModelClientError, OpenAICompatibleClient
from ..clients.nexar import NexarClient, NexarError
from .cache import W4Cache
from .model import (
    choose_parametric_filters,
    explain_candidates,
    explain_near_misses,
    extract_successors,
)
from . import stages as stage
from .stages import StageLog, StageRecord, render_trace
from .discovery import (
    CANDIDATE_CAP,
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
    fetch_filter_options,
    fetch_parametric,
    fetch_product_details,
    filter_options_for_model,
    leaf_category_id,
    merge_and_rank,
    missing_information,
    mpn_identity,
    normalize_manufacturer,
    normalize_mpn,
    run_crosses,
)


SCOPE = "invoke_alternative_finder"

# "Not supplied" and "deliberately absent" are different instructions: passing
# model=None means run without one, which is what --no-model asks for.
UNSET: Any = object()
# What discovery reports for a source whose client was never built.
LIVE_CALLS_DISABLED = "w4_live_calls_disabled"
W4_LIVE_FLAG = "W4_LIVE_CALLS"
_ENABLED_VALUES = {"1", "true", "yes", "on"}

# TEMPORARY. Replacement discovery is DigiKey-only while this is False: the
# Nexar client is never built, so no Nexar request is made and its
# cross-references are left out of the search. Set it back to True to restore
# Nexar as a second source (its own NEXAR_LIVE_CALLS gate still applies).
NEXAR_ENABLED = False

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
    if NEXAR_ENABLED:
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
    log: StageLog | None = None,
) -> Outcome[AlternativeSearchResult]:
    """Run the cascade for one part and return the contract's Outcome.

    ``successors`` and ``parametric_filters`` are supplied by the caller; in
    M5 they come from the model, and Python still verifies everything. Each
    stage it reaches, or skips, is recorded in ``log``.
    """
    log = log if log is not None else StageLog()
    issues: list[Issue] = list(extra_issues)
    evidence: list[Evidence] = []

    entry = validate_entry(request, sources)
    issues.extend(entry.issues)
    evidence.extend(entry.evidence)
    if not entry.supported:
        _record_unsupported(log, entry)
        return _outcome("unsupported", None, issues, evidence)
    original = entry.identity
    if not log.has(stage.ENTRY):
        _record_entry(log, entry)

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
    if not log.has(stage.SUCCESSORS):
        log.record(
            stage.SUCCESSORS,
            stage.OK if accepted else stage.EMPTY,
            count_in=len(checks),
            count_out=len(accepted),
        )
    if accepted:
        log.skip(_DISCOVERY_STAGES, "a verified successor stands")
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
        _record_source(log, result)
        if result.failed:
            issues.append(_issue(
                "operational",
                result.error_code or "w4_source_failed",
                f"The {result.source} search could not be completed.",
                f"{SCOPE}:crosses:{result.source}",
            ))

    _skip_unasked_nexar(log, issues)
    log.skip([stage.PARAMETRIC], "no parametric filters were supplied")

    if source_results and all(result.failed for result in source_results):
        log.skip([stage.MERGE, stage.CAP], "every source failed")
        return _outcome("failed", None, issues, evidence)

    raw_candidates: list[RawCandidate] = []
    for result in source_results:
        raw_candidates.extend(extract_candidates(result))

    merged, dropped = merge_and_rank(raw_candidates, original_mpn=original["value"])
    found = len(merged) + dropped
    log.record(
        stage.MERGE,
        stage.OK if found else stage.EMPTY,
        count_in=len(raw_candidates),
        count_out=found,
    )
    log.record(
        stage.CAP,
        stage.OK if merged else stage.EMPTY,
        count_in=found,
        count_out=len(merged),
        cap=CANDIDATE_CAP,
    )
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


# The stages after the successor check, all skipped when a successor stands.
_DISCOVERY_STAGES = (
    stage.SUBSTITUTIONS, stage.NEXAR, stage.PARAMETRIC, stage.MERGE, stage.CAP
)

_SOURCE_STAGES = {
    SOURCE_DIGIKEY: stage.SUBSTITUTIONS,
    SOURCE_NEXAR: stage.NEXAR,
    SOURCE_PARAMETRIC: stage.PARAMETRIC,
}


def _first_code(issues: Sequence[Issue]) -> str | None:
    return issues[0]["code"] if issues else None


def _skip_unasked_nexar(log: StageLog, issues: Sequence[Issue]) -> None:
    """Nexar was not asked: switched off, or its client could not be built."""
    if not NEXAR_ENABLED:
        log.skip([stage.NEXAR], "Nexar is switched off", error_code="w4_nexar_disabled")
        return
    build = [issue for issue in issues if issue["scope"] == f"{SCOPE}:sources:nexar"]
    log.skip(
        [stage.NEXAR],
        "no Nexar client",
        error_code=_first_code(build) or "w4_live_calls_disabled",
    )


def _record_entry(log: StageLog, entry: Entry) -> None:
    identity = entry.identity or {}
    log.record(
        stage.ENTRY,
        stage.OK,
        count_in=1,
        count_out=1,
        mpn=identity.get("value"),
        manufacturer=identity.get("namespace"),
    )


def _record_unsupported(log: StageLog, entry: Entry) -> None:
    log.record(
        stage.ENTRY,
        stage.FAILED,
        count_in=1,
        count_out=0,
        error_code=_first_code(entry.issues),
    )
    log.skip(stage.FIRST_PASS_STAGES, "the identity is unsupported")


def _record_source(log: StageLog, result: SourceResult) -> None:
    """A source that failed and one that answered with nothing stay apart.

    A source with no client was never asked, so it is skipped, not failed.
    """
    name = _SOURCE_STAGES[result.source]
    if result.error_code == LIVE_CALLS_DISABLED:
        log.record(
            name, stage.SKIPPED, error_code=LIVE_CALLS_DISABLED, reason="live calls are off"
        )
        return
    detail: dict[str, Any] = {"from_cache": result.from_cache}
    if result.source == SOURCE_PARAMETRIC:
        detail["products_returned"] = len((result.raw or {}).get("Products") or [])
    log.record(
        name,
        result.status,
        count_out=len(extract_candidates(result)),
        error_code=result.error_code,
        **detail,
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


# --------------------------------------------------------------------------
# The boundary: both passes
# --------------------------------------------------------------------------


def _model_client() -> tuple[Any | None, list[Issue]]:
    """Build the model client, or report why there is none.

    The endpoint is optional. Without it the run still returns candidates and
    evidence, with Python template reasons and an operational issue.
    """
    try:
        return OpenAICompatibleClient.from_environment(), []
    except ModelClientError as exc:
        return None, [_issue("operational", exc.code, str(exc), f"{SCOPE}:model")]


def _plan_parametric(
    request: AlternativeSearchRequest,
    original: PartIdentity,
    sources: Sources,
    model: Any | None,
    log: StageLog,
) -> tuple[dict[str, list[str]], int | str | None, list[Issue]]:
    """Filter options in, chosen filters out. Two KeywordSearch calls, cached.

    The category comes from the original's ProductDetails, descended to the
    leaf: parametric filters exist only there.
    """
    issues: list[Issue] = []
    details = fetch_product_details(sources.digikey, sources.cache, original["value"])
    if details.status != "ok":
        if details.status == "failed" and details.error_code != LIVE_CALLS_DISABLED:
            log.record(stage.PARAMETRIC, stage.FAILED, error_code=details.error_code)
        else:
            log.record(
                stage.PARAMETRIC,
                stage.SKIPPED,
                error_code=details.error_code,
                reason="no product details",
            )
        return {}, None, issues

    category_id, category_name = leaf_category_id(details.raw)
    if category_id is None:
        log.record(
            stage.PARAMETRIC, stage.SKIPPED, reason="the part reports no category"
        )
        return {}, None, issues
    log.note(stage.PARAMETRIC, category_id=category_id, category_name=category_name)

    options_result = fetch_filter_options(
        sources.digikey, sources.cache, category_id=category_id
    )
    if options_result.status != "ok":
        issues.append(_issue(
            "operational",
            options_result.error_code or "w4_filter_options_unavailable",
            f"Filter options for category {category_id} could not be read, so the "
            "parametric search was skipped.",
            f"{SCOPE}:parametric",
        ))
        log.record(
            stage.PARAMETRIC,
            stage.FAILED,
            error_code=options_result.error_code or "w4_filter_options_unavailable",
        )
        return {}, category_id, issues

    options = filter_options_for_model(options_result.raw)
    log.note(stage.PARAMETRIC, filters_offered=len(options))
    if model is None:
        issues.append(_issue(
            "operational",
            "w4_model_unavailable",
            "No model was available to choose parametric filters, so the "
            "parametric search was skipped.",
            f"{SCOPE}:parametric",
        ))
        log.record(
            stage.PARAMETRIC,
            stage.SKIPPED,
            error_code="w4_model_unavailable",
            reason="no model to choose filters",
        )
        return {}, category_id, issues

    chosen = choose_parametric_filters(
        model,
        options=options,
        requirements=(request.get("context") or {}).get("requirements") or [],
        specifications=_known_specifications(request),
    )
    issues.extend(chosen.issues)
    log.note(stage.PARAMETRIC, filters_chosen=len(chosen.value))
    if not chosen.value:
        code = _first_code(chosen.issues)
        if code and code != "w4_no_filter_options":
            log.record(stage.PARAMETRIC, stage.FAILED, error_code=code)
        else:
            log.record(
                stage.PARAMETRIC,
                stage.SKIPPED,
                error_code=code,
                reason="no filter was chosen",
            )
    return chosen.value, category_id, issues


def _known_specifications(request: AlternativeSearchRequest) -> list[tuple[str, str]]:
    """Attribute and value pairs from the specifications W3 already gathered."""
    pairs = []
    for record in request.get("known_specifications") or []:
        match = re.search(r"lists (.+?) = \"(.+?)\"", record.get("claim") or "")
        if match:
            pairs.append((match.group(1).strip(), match.group(2).strip()))
    return pairs


def _apply_explanations(
    outcome: Outcome[AlternativeSearchResult],
    result: Any,
) -> None:
    """Put the model's text where the template was, in both places it lives."""
    value = outcome["value"]
    if value is None:
        return
    explanations = result.value.get("explanations") or {}
    gaps = result.value.get("missing_information") or {}
    for candidate in value["candidates"]:
        candidate_id = candidate["candidate_id"]
        text = explanations.get(candidate_id)
        if text:
            candidate["reason"] = text
            value["explanations"][candidate_id] = text
        if candidate_id in gaps and gaps[candidate_id]:
            value["missing_information"][candidate_id] = gaps[candidate_id]
    for question in result.value.get("unresolved_questions") or []:
        if question not in value["unresolved_questions"]:
            value["unresolved_questions"].append(question)
    outcome["issues"].extend(result.issues)
    if result.issues and outcome["status"] == "complete":
        # "A source or the model failed" is what partial means.
        outcome["status"] = "partial"


def rank_near_misses(
    candidates: Sequence[ReplacementCandidate],
    checks: Mapping[str, Any],
) -> list[ReplacementCandidate]:
    """Fewest failed checks first, then most passed. Nothing is dropped."""

    def score(candidate: ReplacementCandidate) -> tuple[int, int, str]:
        assessment = _assessment_for(checks, candidate["candidate_id"])
        return (
            len(assessment.get("checks_failed") or []),
            -len(assessment.get("checks_passed") or []),
            candidate["candidate_id"],
        )

    return sorted(candidates, key=score)


def _assessment_for(checks: Mapping[str, Any], candidate_id: str) -> dict[str, Any]:
    """Read one candidate's assessment out of W5's Outcome wrapper."""
    entry = checks.get(candidate_id)
    if not isinstance(entry, dict):
        return {}
    if "value" in entry or "status" in entry:  # an Outcome[CandidateAssessment]
        return entry.get("value") or {}
    return entry


def near_miss_pass(
    request: AlternativeSearchRequest,
    *,
    model: Any | None = None,
    cache: W4Cache | None = None,
    log: StageLog | None = None,
) -> Outcome[AlternativeSearchResult]:
    """Explain W5's near misses. No new searching, no check is ever reversed."""
    log = log if log is not None else StageLog()
    candidates = list(request.get("candidates") or [])
    checks = dict(request.get("checks") or {})
    evidence = list(request.get("known_specifications") or [])
    for candidate in candidates:
        evidence.extend(candidate.get("specifications") or [])

    ranked = rank_near_misses(candidates, checks)
    log.record(
        stage.NEAR_MISS,
        stage.OK if ranked else stage.EMPTY,
        count_in=len(candidates),
        count_out=len(ranked),
    )

    assessments = {
        candidate["candidate_id"]: _assessment_for(checks, candidate["candidate_id"])
        for candidate in ranked
    }
    templates = {
        candidate["candidate_id"]: _near_miss_template(
            candidate, assessments[candidate["candidate_id"]]
        )
        for candidate in ranked
    }

    issues: list[Issue] = []
    explanations = dict(templates)
    gaps = {
        candidate["candidate_id"]: list(
            assessments[candidate["candidate_id"]].get("checks_unknown") or []
        )
        for candidate in ranked
    }
    questions: list[str] = list(request.get("questions") or [])

    if model is None:
        issues.append(_issue(
            "operational",
            "w4_model_unavailable",
            "No model was available, so each near miss carries a Python template.",
            f"{SCOPE}:near_miss",
        ))
    elif ranked:
        result = explain_near_misses(
            model,
            candidates=ranked,
            checks=assessments,
            evidence=evidence,
            templates=templates,
            cache=cache,
        )
        for candidate_id, text in (result.value.get("explanations") or {}).items():
            if text:
                explanations[candidate_id] = text
        for candidate_id, listed in (result.value.get("missing_information") or {}).items():
            if listed:
                gaps[candidate_id] = listed
        questions.extend(result.value.get("unresolved_questions") or [])
        issues.extend(result.issues)

    for candidate in ranked:
        candidate["reason"] = explanations[candidate["candidate_id"]]

    value: AlternativeSearchResult = {
        "candidates": ranked,
        "explanations": explanations,
        "missing_information": gaps,
        "unresolved_questions": questions,
    }
    status = "partial" if issues else "complete"
    return _outcome(status, value, issues, [])


def _near_miss_template(
    candidate: ReplacementCandidate, assessment: Mapping[str, Any]
) -> str:
    """The Python wording used when the model cannot be trusted or reached."""
    failed = list(assessment.get("checks_failed") or [])
    unknown = list(assessment.get("checks_unknown") or [])
    passed = list(assessment.get("checks_passed") or [])
    parts = [f"{candidate['proposed']['value']} did not pass its checks."]
    if failed:
        parts.append(f"Failed: {', '.join(failed)}.")
    if passed:
        parts.append(f"Passed: {', '.join(passed)}.")
    if unknown:
        parts.append(f"No published value for: {', '.join(unknown)}.")
    parts.append("Whether any of this can be accepted is a human decision.")
    return " ".join(parts)


def invoke_alternative_finder(
    request: AlternativeSearchRequest,
    *,
    sources: Sources | None = None,
    model: Any | None = UNSET,
    cache: W4Cache | None = None,
    trace: list[str] | None = None,
    stages: list[StageRecord] | None = None,
) -> Outcome[AlternativeSearchResult]:
    """Research replacement candidates, or explain why W5's near misses failed.

    One part per call; nothing here loops over a BOM. The keyword arguments
    exist so tests and the smoke command can inject doubles. Left alone, the
    sources and the model are built from the environment, and both are
    optional: without them the run degrades to cached data and Python
    templates rather than failing.

    ``stages`` receives one structured record per stage, skipped ones
    included; ``trace`` receives the same records rendered as text.
    """
    owned_cache = cache is None and sources is None
    cache = cache or (sources.cache if sources is not None else W4Cache())
    issues: list[Issue] = []
    log = StageLog()
    pass_stages: tuple[str, ...] = stage.FIRST_PASS_STAGES
    try:
        if sources is None:
            sources, source_issues = build_sources(cache)
            issues.extend(source_issues)
        if model is UNSET:
            model, model_issues = _model_client()
            issues.extend(model_issues)

        if request.get("candidates") and request.get("checks"):
            pass_stages = stage.NEAR_MISS_STAGES
            log.record(stage.ENTRY, stage.OK, count_in=1, count_out=1, route="near_miss")
            outcome = near_miss_pass(request, model=model, cache=cache, log=log)
            outcome["issues"] = issues + outcome["issues"]
            return outcome

        entry = validate_entry(request, sources)
        if not entry.supported:
            _record_unsupported(log, entry)
            return _outcome("unsupported", None, issues + entry.issues, entry.evidence)
        original = entry.identity
        issues.extend(entry.issues)
        _record_entry(log, entry)

        successors: list[Mapping[str, Any]] = []
        lifecycle_evidence = ((request.get("lifecycle") or {}).get("evidence")) or []
        if not lifecycle_evidence:
            log.record(
                stage.SUCCESSORS,
                stage.SKIPPED,
                reason="no change notice evidence to read",
            )
        elif model is None:
            log.record(
                stage.SUCCESSORS,
                stage.SKIPPED,
                error_code="w4_model_unavailable",
                reason="no model to read the change notices",
            )
        else:
            found = extract_successors(model, evidence=lifecycle_evidence)
            successors = list(found.value)
            issues.extend(found.issues)
            failures = [
                issue["code"]
                for issue in found.issues
                if issue["code"] != "w4_successor_not_verbatim"
            ]
            if not successors and failures:
                log.record(stage.SUCCESSORS, stage.FAILED, error_code=failures[0])

        filters, category_id, parametric_issues = _plan_parametric(
            request, original, sources, model, log
        )
        issues.extend(parametric_issues)

        outcome = run_discovery(
            request,
            sources,
            successors=successors,
            parametric_filters=filters,
            parametric_category_id=category_id,
            extra_issues=issues,
            log=log,
        )

        value = outcome["value"]
        if not (value and value["candidates"]):
            log.skip([stage.EXPLAIN], "no candidates to explain")
        else:
            templates = {
                candidate["candidate_id"]: candidate["reason"]
                for candidate in value["candidates"]
            }
            count = len(value["candidates"])
            if model is None:
                outcome["issues"].append(_issue(
                    "operational",
                    "w4_model_unavailable",
                    "No model was available, so each candidate carries a Python "
                    "template reason.",
                    f"{SCOPE}:explain",
                ))
                if outcome["status"] == "complete":
                    outcome["status"] = "partial"
                log.record(
                    stage.EXPLAIN,
                    stage.SKIPPED,
                    count_in=count,
                    count_out=count,
                    error_code="w4_model_unavailable",
                    reason="no model, templates kept",
                )
            else:
                explained = explain_candidates(
                    model,
                    candidates=value["candidates"],
                    evidence=outcome["evidence"],
                    templates=templates,
                    requirements=(request.get("context") or {}).get("requirements") or [],
                    cache=cache,
                )
                _apply_explanations(outcome, explained)
                log.record(
                    stage.EXPLAIN,
                    stage.FAILED if explained.used_template else stage.OK,
                    count_in=count,
                    count_out=count,
                    error_code=(
                        _first_code(explained.issues) if explained.used_template else None
                    ),
                )
        return outcome
    except Exception:
        # The stage that raised is the first one without a record.
        crashed = next((name for name in pass_stages if not log.has(name)), None)
        if crashed is not None:
            log.record(crashed, stage.FAILED, error_code="w4_stage_raised")
        raise
    finally:
        log.skip(pass_stages, "not reached")
        records = log.records()
        if stages is not None:
            stages.extend(records)
        if trace is not None:
            trace.extend(render_trace(records))
        if owned_cache:
            cache.close()
