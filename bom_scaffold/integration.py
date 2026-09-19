"""Application coordination that keeps each BOM handoff visible."""
from copy import deepcopy
from typing import Literal
from uuid import uuid4

from .contracts import (
    AssessmentContext, BomLine, Evidence, IdentityResult, LifecycleResult, Outcome,
    PartResult, ReplacementCandidate, RunResult,
)
from .ingestion import (
    apply_identity_mismatches, confirm_manufacturer, ingest_bom, lookup_subject,
    prepare_identity,
)
from .lifecycle import (
    assess_lifecycle, lookup_lifecycle, lookup_manufacturers, research_if_needed,
)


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


def _alternatives_deferred(line: BomLine) -> Outcome[list[ReplacementCandidate]]:
    return Outcome(
        status="not_attempted",
        value=None,
        issues=[{
            "kind": "operational",
            "code": "alternatives_not_attempted",
            "message": "Replacement discovery is outside this tracer-bullet run.",
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }],
        evidence=[],
    )


def _needs_alternatives(identity: Outcome[IdentityResult]) -> bool:
    """False for a wrong-part line: the researcher said a source is for another part.

    Alternatives for such a line could replace the wrong part, so none are
    searched until W2 confirms the identity again.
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


def coordinate_bom(source_locator: str, context: AssessmentContext) -> RunResult:
    """Run the original-part path sequentially so one shared model stays safe."""
    ingestion = ingest_bom(source_locator)
    parts: list[PartResult] = []
    part_context = _replacement_context(context)
    for line in ingestion["value"] or []:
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
            lookup = lookup_lifecycle(subject, include_notices=False)
            research = research_if_needed(subject, lookup)
            lifecycle = assess_lifecycle(subject, lookup, research)
            mismatches = research["value"]["identity_mismatches"] if research["value"] else []
            if mismatches:
                identity = apply_identity_mismatches(identity, mismatches, "Evidence Researcher")
                lifecycle = _withdrawn_lifecycle(lifecycle, line)
        parts.append(PartResult(
            line=line,
            identity=identity,
            lifecycle=lifecycle,
            context=deepcopy(part_context),
            candidates=(
                _alternatives_deferred(line) if _needs_alternatives(identity)
                else _alternatives_skipped(line)
            ),
            assessments={},
            evidence=_merge_evidence(identity["evidence"], lifecycle["evidence"]),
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
