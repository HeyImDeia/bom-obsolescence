"""Application coordination that keeps each BOM handoff visible."""
from collections.abc import Callable
from copy import deepcopy
from typing import Literal
from uuid import uuid4

from .alternatives import invoke_alternative_finder
from .assessment import check_candidate
from .contracts import (
    AlternativeSearchRequest, AlternativeSearchResult, AssessmentContext, BomLine,
    CandidateAssessment, Evidence, IdentityResult, Issue, LifecycleResult, Outcome,
    PartIdentity, PartResult, ReplacementCandidate, RunResult,
)
from .ingestion import (
    apply_identity_mismatches, confirm_manufacturer, ingest_bom, lookup_subject,
    prepare_identity,
)
from .lifecycle import (
    assess_lifecycle, lookup_lifecycle, lookup_manufacturers, research_if_needed,
)

AlternativeFinder = Callable[
    [AlternativeSearchRequest], Outcome[AlternativeSearchResult]
]


def _evidence_ids(value: object) -> set[str]:
    """Find carried evidence records without treating references as records."""
    found: set[str] = set()
    if isinstance(value, dict):
        if {"evidence_id", "subject", "claim", "source_locator"} <= value.keys():
            evidence_id = value.get("evidence_id")
            if isinstance(evidence_id, str):
                found.add(evidence_id)
        for child in value.values():
            found.update(_evidence_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_evidence_ids(child))
    return found


def _remove_dangling_references(value: object, available: set[str]) -> set[str]:
    """Remove unusable links while returning their IDs for a visible issue."""
    missing: set[str] = set()
    if isinstance(value, dict):
        references = value.get("evidence_ids")
        if isinstance(references, list):
            kept = []
            for evidence_id in references:
                if isinstance(evidence_id, str) and evidence_id in available:
                    kept.append(evidence_id)
                elif isinstance(evidence_id, str):
                    missing.add(evidence_id)
            value["evidence_ids"] = kept
        for child in value.values():
            missing.update(_remove_dangling_references(child, available))
    elif isinstance(value, list):
        for child in value:
            missing.update(_remove_dangling_references(child, available))
    return missing


def _part_progress(part: PartResult) -> Literal["complete", "partial", "failed"]:
    """Classify the original-part path; optional replacement work is later work."""
    identity = part["identity"]
    lifecycle = part["lifecycle"]
    if identity["status"] == "failed" or lifecycle["status"] == "failed":
        return "failed"
    identity_value = identity["value"]
    if (
        identity["status"] != "complete"
        or not identity_value
        or identity_value["state"] != "resolved"
        or lifecycle["status"] != "complete"
        or lifecycle["value"] is None
    ):
        return "partial"
    return "complete"


def _run_status(
    ingestion: Outcome[list[BomLine]], parts: list[PartResult], *, assembly_problem: bool,
) -> Literal["complete", "partial", "failed", "unsupported"]:
    if ingestion["status"] == "unsupported":
        return "unsupported"
    if ingestion["status"] == "failed":
        return "failed"
    progress = [_part_progress(part) for part in parts]
    if progress and all(item == "failed" for item in progress):
        return "failed"
    if (
        ingestion["status"] != "complete"
        or assembly_problem
        or any(item != "complete" for item in progress)
    ):
        return "partial"
    return "complete"


def _merge_evidence(*groups: list[Evidence]) -> list[Evidence]:
    """Carry one copy of each source record in its first-seen order."""
    merged: list[Evidence] = []
    seen: set[str] = set()
    for group in groups:
        for record in group:
            if record["evidence_id"] not in seen:
                seen.add(record["evidence_id"])
                merged.append(record)
    return merged


def _replacement_context(context: AssessmentContext) -> AssessmentContext:
    """The tracer bullet has one fixed purpose while retaining user input."""
    return AssessmentContext(
        scope="replacement",
        requirements=list(context["requirements"]),
        source_notes=context["source_notes"],
    )


def _alternatives_not_attempted(
    line: BomLine, message: str,
) -> Outcome[list[ReplacementCandidate]]:
    return Outcome(
        status="not_attempted",
        value=None,
        issues=[{
            "kind": "operational",
            "code": "alternatives_not_attempted",
            "message": message,
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }],
        evidence=[],
    )


def _needs_alternatives(identity: Outcome[IdentityResult]) -> bool:
    """False for a wrong-part line: the researcher said a source is for another part.

    Alternatives for such a line could replace the wrong part, so none are
    searched until W2 confirms the identity again. The resolved identity and
    the risk level decide the rest (see ``_alternatives_for_part``).
    """
    return not any(
        issue["code"] == "identity_mismatch_reported" for issue in identity["issues"]
    )


def _alternatives_skipped(line: BomLine) -> Outcome[list[ReplacementCandidate]]:
    return Outcome(
        status="not_attempted",
        value=None,
        issues=[{
            "kind": "uncertainty",
            "code": "alternatives_skipped_identity_mismatch",
            "message": "No alternatives were searched: the Evidence Researcher "
                       "reported a source for a different part, so the original "
                       "part must be confirmed first.",
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }],
        evidence=[],
    )


def _withdrawn_lifecycle(
    lifecycle: Outcome[LifecycleResult], line: BomLine,
) -> Outcome[LifecycleResult]:
    """Keep the result and its evidence, but never as a complete answer."""
    marked: Outcome[LifecycleResult] = deepcopy(lifecycle)
    if marked["status"] == "complete":
        marked["status"] = "partial"
    marked["issues"].append({
        "kind": "uncertainty",
        "code": "lifecycle_identity_withdrawn",
        "message": "The Evidence Researcher reported a source for a different "
                   "part, so this line's identity was withdrawn. This lifecycle "
                   "result is kept for review but may not describe the BOM part.",
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
    })
    return marked


# Progress events: ("reading", 0, 0), then per line ("identity" | "lifecycle" |
# "research" | "candidates", line number, line count). The local UI server
# (#24) shows them; "candidates" is sent only when a replacement search runs.
Progress = Callable[[str, int, int], None]


def coordinate_bom(
    source_locator: str, context: AssessmentContext,
    *, alternative_finder: AlternativeFinder | None = None,
    progress: Progress | None = None,
) -> RunResult:
    """Run each BOM line sequentially so one shared model stays safe.

    High and Medium risk parts then get replacement candidates found and
    checked (``_alternatives_for_part``). ``alternative_finder`` replaces the
    Alternative Finder, for tests; by default W4 builds its own sources and model.
    """
    base_finder = alternative_finder or invoke_alternative_finder
    report = progress or (lambda step, done, total: None)
    report("reading", 0, 0)
    ingestion = ingest_bom(source_locator)
    parts: list[PartResult] = []
    part_context = _replacement_context(context)
    lines = ingestion["value"] or []
    for number, line in enumerate(lines, 1):
        def finder(
            request: AlternativeSearchRequest, number: int = number,
        ) -> Outcome[AlternativeSearchResult]:
            report("candidates", number, len(lines))
            return base_finder(request)

        report("identity", number, len(lines))
        identity = prepare_identity(line, [])
        subject = lookup_subject(identity)
        if subject is not None and subject["namespace"] is None:
            identity = confirm_manufacturer(identity, lookup_manufacturers(subject))
            subject = lookup_subject(identity)
        if (
            subject is None
            or identity["value"] is None
            or identity["value"]["state"] != "resolved"
        ):
            lifecycle = _blocked_lifecycle(line)
        else:
            report("lifecycle", number, len(lines))
            lookup = lookup_lifecycle(subject, include_notices=False)
            report("research", number, len(lines))
            research = research_if_needed(subject, lookup)
            lifecycle = assess_lifecycle(subject, lookup, research)
            mismatches = research["value"]["identity_mismatches"] if research["value"] else []
            if mismatches:
                identity = apply_identity_mismatches(identity, mismatches, "Evidence Researcher")
                lifecycle = _withdrawn_lifecycle(lifecycle, line)
        candidates, assessments, found = _alternatives_for_part(
            line, identity, lifecycle, part_context, finder,
        )
        parts.append(PartResult(
            line=line,
            identity=identity,
            lifecycle=lifecycle,
            context=deepcopy(part_context),
            candidates=candidates,
            assessments=assessments,
            evidence=_merge_evidence(identity["evidence"], lifecycle["evidence"], found),
        ))
    return assemble_run(
        f"run_{uuid4().hex}", source_locator, ingestion, parts,
    )


def _blocked_lifecycle(line: BomLine) -> Outcome[LifecycleResult]:
    """Represent an unresolved original identity without inventing a lookup."""
    return Outcome(
        status="not_attempted",
        value=None,
        issues=[{
            "kind": "uncertainty",
            "code": "lifecycle_blocked_by_identity",
            "message": "Lifecycle lookup needs one resolved manufacturer part number.",
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }],
        evidence=[],
    )


# --------------------------------------------------------------------------
# Alternatives for High and Medium risk parts (#20)
# --------------------------------------------------------------------------

# One replacement search per part keeps at most this many candidates. Only the
# top-ranked one gets the full lifecycle check (change notices and research);
# the others get the light check, so a part spends at most one PCN call.
_MAX_CANDIDATES = 3
_SEARCHED_RISKS = frozenset({"High", "Medium"})

PartAlternatives = tuple[
    Outcome[list[ReplacementCandidate]],
    dict[str, Outcome[CandidateAssessment]],
    list[Evidence],
]


def _alternatives_for_part(
    line: BomLine, identity: Outcome[IdentityResult],
    lifecycle: Outcome[LifecycleResult], context: AssessmentContext,
    finder: AlternativeFinder,
) -> PartAlternatives:
    """Search High and Medium parts; flag Unknown; leave Low and blocked lines."""
    if not _needs_alternatives(identity):
        return _alternatives_skipped(line), {}, []
    if identity["value"] is None or identity["value"]["state"] != "resolved":
        return _alternatives_not_attempted(
            line, "No alternatives were searched: replacement search needs one "
                  "resolved manufacturer part number.",
        ), {}, []
    selected = identity["value"]["selected"]
    risk = lifecycle["value"]["risk_level"] if lifecycle["value"] else None
    if selected is None or risk is None:
        return _alternatives_not_attempted(
            line, "No alternatives were searched: the part has no lifecycle risk level.",
        ), {}, []
    if risk == "Unknown":
        return _alternatives_flagged(line), {}, []
    if risk not in _SEARCHED_RISKS:
        return _alternatives_not_attempted(
            line, f"No alternatives were searched: the risk level is {risk}.",
        ), {}, []
    return _search_alternatives(line, selected, lifecycle, context, finder)


def _alternatives_flagged(line: BomLine) -> Outcome[list[ReplacementCandidate]]:
    return Outcome(
        status="not_attempted",
        value=None,
        issues=[{
            "kind": "uncertainty",
            "code": "alternatives_flagged_unknown_risk",
            "message": "The risk level is Unknown, so no alternatives were searched "
                       "automatically; check this part's lifecycle by hand.",
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }],
        evidence=[],
    )


def _search_alternatives(
    line: BomLine, original: PartIdentity, lifecycle: Outcome[LifecycleResult],
    context: AssessmentContext, finder: AlternativeFinder,
) -> PartAlternatives:
    """Find, check and, when nothing passed, explain up to three candidates."""
    request = AlternativeSearchRequest(
        original=deepcopy(original),
        lifecycle=deepcopy(lifecycle),
        context=deepcopy(context),
        known_specifications=deepcopy(lifecycle["evidence"]),
        questions=[],
    )
    found = finder(request)
    result = found["value"]
    found_candidates = list(result["candidates"]) if result else []
    candidates = found_candidates[:_MAX_CANDIDATES]
    issues = list(found["issues"])
    evidence = _kept_evidence(found["evidence"], candidates, found_candidates)
    if len(found_candidates) > _MAX_CANDIDATES:
        issues.append(_part_issue(
            "alternatives_capped", line,
            f"{len(found_candidates)} candidates were found; the "
            f"{_MAX_CANDIDATES} ranked highest were checked and the rest were "
            "not carried forward.",
        ))
    if result:
        issues.extend(_candidate_notes(result, candidates, line))

    assessments: dict[str, Outcome[CandidateAssessment]] = {}
    checked: list[Evidence] = []
    for rank, candidate in enumerate(candidates):
        candidate_lifecycle = _candidate_lifecycle(candidate["proposed"], full=rank == 0)
        checked = _merge_evidence(checked, candidate_lifecycle["evidence"])
        assessments[candidate["candidate_id"]] = check_candidate(
            candidate, context,
            _merge_evidence(lifecycle["evidence"], evidence, candidate_lifecycle["evidence"]),
            candidate_lifecycle,
        )

    status = found["status"]
    if candidates and not any(_candidate_passed(a) for a in assessments.values()):
        issues.append(_part_issue(
            "alternatives_none_passed", line,
            f"None of the {len(candidates)} candidates passed its checks; the "
            "Alternative Finder explains each near miss.",
        ))
        near_issues, near_status = _explain_near_misses(
            line, request, candidates, assessments, finder, asked=_asked(issues),
        )
        issues.extend(near_issues)
        if near_status != "complete" and status == "complete":
            status = "partial"

    outcome: Outcome[list[ReplacementCandidate]] = Outcome(
        status=status,
        value=candidates if result is not None else None,
        issues=issues,
        evidence=evidence,
    )
    return outcome, assessments, _merge_evidence(evidence, checked)


def _candidate_lifecycle(subject: PartIdentity, *, full: bool) -> Outcome[LifecycleResult]:
    """Full check reads change notices and may research; a light check does neither."""
    lookup = lookup_lifecycle(subject, include_notices=full)
    research = research_if_needed(subject, lookup)
    return assess_lifecycle(subject, lookup, research)


def _candidate_passed(assessment: Outcome[CandidateAssessment]) -> bool:
    """Every requirement met, not known to be unavailable, not itself High risk."""
    value = assessment["value"]
    if assessment["status"] != "complete" or value is None:
        return False
    candidate_lifecycle = value["lifecycle"]["value"]
    return (
        value["technical_status"] == "compatible"
        and value["availability_status"] != "unavailable"
        and (candidate_lifecycle is None or candidate_lifecycle["risk_level"] != "High")
    )


def _explain_near_misses(
    line: BomLine, request: AlternativeSearchRequest, candidates: list[ReplacementCandidate],
    assessments: dict[str, Outcome[CandidateAssessment]], finder: AlternativeFinder,
    *, asked: set[str],
) -> tuple[list[Issue], str]:
    """One near-miss pass; its explanations travel as candidate-scoped issues."""
    near_request = deepcopy(request)
    # W4 rewrites the reasons of the candidates it is given; keep ours intact.
    near_request["candidates"] = deepcopy(candidates)
    near_request["checks"] = deepcopy(assessments)
    near = finder(near_request)
    issues = list(near["issues"])
    value = near["value"]
    if value:
        for candidate in candidates:
            text = value["explanations"].get(candidate["candidate_id"])
            if text:
                issues.append(_candidate_issue(
                    "alternatives_near_miss", candidate, text,
                ))
        issues.extend(_question_issues(value["unresolved_questions"], line, asked))
    return issues, near["status"]


def _candidate_notes(
    result: AlternativeSearchResult, candidates: list[ReplacementCandidate],
    line: BomLine,
) -> list[Issue]:
    """Carry the finder's gaps and open questions, which the contract has no slot for."""
    issues: list[Issue] = []
    for candidate in candidates:
        gaps = result["missing_information"].get(candidate["candidate_id"]) or []
        if gaps:
            issues.append(_candidate_issue(
                "alternatives_missing_information", candidate,
                "Not established by the sources: " + "; ".join(gaps) + ".",
            ))
    return issues + _question_issues(result["unresolved_questions"], line, set())


def _question_issues(
    questions: list[str], line: BomLine, asked: set[str],
) -> list[Issue]:
    issues: list[Issue] = []
    for question in questions:
        if question and question not in asked:
            asked.add(question)
            issues.append(_part_issue("alternatives_question", line, question))
    return issues


def _asked(issues: list[Issue]) -> set[str]:
    return {i["message"] for i in issues if i["code"] == "alternatives_question"}


def _kept_evidence(
    records: list[Evidence], kept: list[ReplacementCandidate],
    found: list[ReplacementCandidate],
) -> list[Evidence]:
    """Drop the records only a candidate beyond the cap referred to."""
    kept_ids = {eid for candidate in kept for eid in candidate["evidence_ids"]}
    dropped_ids = {
        eid for candidate in found[len(kept):] for eid in candidate["evidence_ids"]
    } - kept_ids
    return [record for record in records if record["evidence_id"] not in dropped_ids]


def _part_issue(code: str, line: BomLine, message: str) -> Issue:
    return {
        "kind": "uncertainty", "code": code, "message": message,
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
    }


def _candidate_issue(code: str, candidate: ReplacementCandidate, message: str) -> Issue:
    return {
        "kind": "uncertainty", "code": code, "message": message,
        "scope": f"candidate:{candidate['candidate_id']}",
    }


def assemble_run(
    run_id: str, input_source: str,
    ingestion: Outcome[list[BomLine]], parts: list[PartResult],
) -> RunResult:
    """Keep all lines, sources, partial results and failures together."""
    safe_ingestion: Outcome[list[BomLine]] = deepcopy(ingestion)
    safe_parts: list[PartResult] = deepcopy(parts)
    carried = _evidence_ids({"ingestion": safe_ingestion, "parts": safe_parts})
    dangling = _remove_dangling_references(
        {"ingestion": safe_ingestion, "parts": safe_parts}, carried
    )
    issues = list(safe_ingestion["issues"])
    if dangling:
        issues.append({
            "kind": "operational",
            "code": "evidence_reference_missing",
            "message": "Removed evidence references with no carried record: "
                       + ", ".join(sorted(dangling)) + ".",
            "scope": f"run:{run_id}",
        })
    return RunResult(
        run_id=run_id,
        input_source=input_source,
        ingestion=safe_ingestion,
        parts=safe_parts,
        status=_run_status(safe_ingestion, safe_parts, assembly_problem=bool(dangling)),
        issues=issues,
    )
