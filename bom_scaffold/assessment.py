"""Workstream 5: replacement checks.

Plain Python exact/numeric comparisons only -- no model call, no research here.
Scope for this narrow first pass: analog/discrete component fields that show
up as free-text specification claims (supply voltage range, temperature
range, package). Unrecognised requirement names fall back to a normalised
text-equality check rather than being rejected outright, so a new category
can add fields without changing this file's control flow. See
docs/replacement-checks-reporting-contract.md for the agreed input/output
shapes and docs/contracts.md for field meaning.
"""
import re

from .contracts import (
    AssessmentContext, CandidateAssessment, Evidence, Issue, LifecycleResult,
    Outcome, PartIdentity, ReplacementCandidate,
)

_VOLTAGE_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*V\s*(?:-|to|–)\s*(-?\d+(?:\.\d+)?)\s*V", re.IGNORECASE
)
_TEMPERATURE_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*°?\s*C\s*(?:-|to|–)\s*(-?\d+(?:\.\d+)?)\s*°?\s*C", re.IGNORECASE
)


def _is_part_identity(value: object) -> bool:
    return isinstance(value, dict) and {"kind", "value", "namespace"} <= value.keys()


def _same_subject(a: PartIdentity, b: PartIdentity) -> bool:
    return a["kind"] == b["kind"] and a["value"] == b["value"] and a["namespace"] == b["namespace"]


def _claims_for(subject: PartIdentity, records: list[Evidence]) -> list[tuple[str, str]]:
    """Return (evidence_id, claim) pairs whose subject matches ``subject``."""
    return [(r["evidence_id"], r["claim"]) for r in records if _same_subject(r["subject"], subject)]


def _extract_range(claims: list[tuple[str, str]], pattern: re.Pattern) -> tuple[float, float, str] | None:
    """First range match across claims; returns (low, high, evidence_id)."""
    for evidence_id, claim in claims:
        match = pattern.search(claim)
        if match:
            low, high = float(match.group(1)), float(match.group(2))
            return min(low, high), max(low, high), evidence_id
    return None


def _extract_token(claims: list[tuple[str, str]], requirement: str) -> tuple[str, str] | None:
    """Fallback: the comma/semicolon-separated clause naming the requirement word."""
    words = requirement.replace("_", " ").split()
    for evidence_id, claim in claims:
        for clause in re.split(r"[,;]", claim):
            clause = clause.strip()
            if clause and any(word.lower() in clause.lower() for word in words):
                return clause, evidence_id
    return None


def _normalize_token(text: str) -> str:
    return re.sub(r"[\s\-_]+", "", text).lower()


_RANGE_REQUIREMENTS = {
    "supply_voltage_range": (_VOLTAGE_RANGE_RE, "V"),
    "temperature_range": (_TEMPERATURE_RANGE_RE, "C"),
}


def _check_range_requirement(
    requirement: str, pattern: re.Pattern, unit: str,
    original_claims: list[tuple[str, str]], candidate_claims: list[tuple[str, str]],
) -> tuple[str, str, list[str], str | None]:
    """Returns (bucket, message, evidence_ids, missing_name_or_None)."""
    required = _extract_range(original_claims, pattern)
    offered = _extract_range(candidate_claims, pattern)
    if required is None or offered is None:
        return "unknown", f"{requirement}: no {unit}-range data for {'original' if required is None else 'candidate'}", [], requirement
    req_low, req_high, req_id = required
    off_low, off_high, off_id = offered
    if off_low <= req_low and off_high >= req_high:
        return (
            "passed",
            f"{requirement}: {off_low}{unit}-{off_high}{unit} within required {req_low}{unit}-{req_high}{unit}",
            [req_id, off_id],
            None,
        )
    return (
        "failed",
        f"{requirement}: {off_low}{unit}-{off_high}{unit} does not cover required {req_low}{unit}-{req_high}{unit}",
        [req_id, off_id],
        None,
    )


def _check_text_requirement(
    requirement: str,
    original_claims: list[tuple[str, str]], candidate_claims: list[tuple[str, str]],
) -> tuple[str, str, list[str], str | None]:
    required = _extract_token(original_claims, requirement)
    offered = _extract_token(candidate_claims, requirement)
    if required is None or offered is None:
        return "unknown", f"{requirement}: no data for {'original' if required is None else 'candidate'}", [], requirement
    req_text, req_id = required
    off_text, off_id = offered
    req_norm, off_norm = _normalize_token(req_text), _normalize_token(off_text)
    if req_norm in off_norm or off_norm in req_norm:
        return "passed", f"{requirement}: '{off_text}' matches required '{req_text}'", [req_id, off_id], None
    return "failed", f"{requirement}: '{off_text}' does not match required '{req_text}'", [req_id, off_id], None


_AVAILABLE_KEYWORDS = ("in stock", "available now", "available")
_UNAVAILABLE_KEYWORDS = (
    "not recommended for new designs", "nrnd", "obsolete", "discontinued",
    "last time buy", "not available", "out of stock", "end of life",
)


def _assess_availability(records: list[Evidence]) -> str:
    hit_available = any(any(k in claim.lower() for k in _AVAILABLE_KEYWORDS) for _, claim in records)
    hit_unavailable = any(any(k in claim.lower() for k in _UNAVAILABLE_KEYWORDS) for _, claim in records)
    if hit_available and hit_unavailable:
        return "unknown"
    if hit_unavailable:
        return "unavailable"
    if hit_available:
        return "available"
    return "not_checked"


def check_candidate(
    candidate: ReplacementCandidate, context: AssessmentContext,
    evidence: list[Evidence], candidate_lifecycle: Outcome[LifecycleResult],
) -> Outcome[CandidateAssessment]:
    """Python performs agreed exact/numeric checks where reliable data permits."""
    candidate_id = candidate.get("candidate_id")
    if not candidate_id or not candidate.get("proposed") or not candidate.get("original"):
        return Outcome(
            status="failed", value=None,
            issues=[Issue(
                kind="operational", code="candidate-malformed",
                message="candidate is missing candidate_id, original or proposed identity",
                scope="candidate:unknown",
            )],
            evidence=[],
        )
    if not _is_part_identity(candidate["original"]) or not _is_part_identity(candidate["proposed"]):
        return Outcome(
            status="failed", value=None,
            issues=[Issue(
                kind="operational", code="identity-shape-mismatch",
                message=(
                    "candidate.original/proposed must be PartIdentity objects "
                    "({kind, value, namespace}), not a bare string or other shape"
                ),
                scope=f"candidate:{candidate_id}",
            )],
            evidence=[],
        )

    original_claims = _claims_for(candidate["original"], evidence) + _claims_for(candidate["original"], candidate["specifications"])
    candidate_claims = _claims_for(candidate["proposed"], candidate["specifications"]) + _claims_for(candidate["proposed"], evidence)

    checks_passed: list[str] = []
    checks_failed: list[str] = []
    checks_unknown: list[str] = []
    missing_information: list[str] = []
    used_evidence_ids: set[str] = set()

    requirements = context.get("requirements", [])
    for requirement in requirements:
        if requirement in _RANGE_REQUIREMENTS:
            pattern, unit = _RANGE_REQUIREMENTS[requirement]
            bucket, message, ids, missing = _check_range_requirement(
                requirement, pattern, unit, original_claims, candidate_claims
            )
        else:
            bucket, message, ids, missing = _check_text_requirement(
                requirement, original_claims, candidate_claims
            )
        used_evidence_ids.update(ids)
        if bucket == "passed":
            checks_passed.append(message)
        elif bucket == "failed":
            checks_failed.append(message)
        else:
            checks_unknown.append(message)
            if missing:
                missing_information.append(missing)

    if checks_failed:
        technical_status = "incompatible"
    elif checks_unknown or not requirements:
        technical_status = "undetermined"
    else:
        technical_status = "compatible"

    availability_status = _assess_availability(candidate_claims)

    if not requirements:
        explanation = f"No requirements declared for scope '{context.get('scope')}'; nothing was checked."
    else:
        explanation = (
            f"{len(checks_passed)} of {len(requirements)} requirements checked; "
            f"{len(checks_failed)} failed; {len(checks_unknown)} unknown for lack of specification data."
        )

    assessment = CandidateAssessment(
        candidate_id=candidate_id,
        technical_status=technical_status,
        availability_status=availability_status,
        checks_passed=checks_passed,
        checks_failed=checks_failed,
        checks_unknown=checks_unknown,
        explanation=explanation,
        missing_information=missing_information,
        limitations=[],
        evidence_ids=sorted(used_evidence_ids),
        lifecycle=candidate_lifecycle,
    )
    return Outcome(status="complete", value=assessment, issues=[], evidence=[])
