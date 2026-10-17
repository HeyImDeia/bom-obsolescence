"""Workstream 5: replacement checks.

Plain Python exact/numeric comparisons only -- no model call, no research here.
W5 owns the requirement keys (``REQUIREMENTS``): the UI offers their labels and
sends the keys, and each key has a rule here (supply voltage range,
temperature range, package). Any other requirement text -- typed by hand, or a
phrase saved by a run before #21 -- is listed as not checked automatically; it
is never passed or failed by guessing. See
docs/replacement-checks-reporting-contract.md for the agreed input/output
shapes and docs/contracts.md for field meaning.
"""
import re

from .contracts import (
    AssessmentContext, CandidateAssessment, Evidence, Issue, LifecycleResult,
    Outcome, PartIdentity, ReplacementCandidate,
)

# The requirement keys W5 checks, with the label the UI and the report show,
# in the UI's order. Availability is not a requirement: every candidate's
# availability is checked anyway and reported as availability_status.
REQUIREMENTS: dict[str, str] = {
    "supply_voltage_range": "Same or wider voltage range",
    "temperature_range": "Same or wider temperature range",
    "package": "Same package",
}
NOT_CHECKED = "not checked automatically"


def requirement_options() -> list[dict[str, str]]:
    """The requirement list for the UI, as {key, label} in display order."""
    return [{"key": key, "label": label} for key, label in REQUIREMENTS.items()]


def requirement_label(requirement: str) -> str:
    """The label for a known key; any other text is shown as written."""
    return REQUIREMENTS.get(requirement, requirement)


_RANGE_SEPARATOR = r"\s*(?:-|to|–|~)\s*"  # DigiKey writes "2.7V ~ 5.5V"
_VOLTAGE_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*V" + _RANGE_SEPARATOR + r"(-?\d+(?:\.\d+)?)\s*V", re.IGNORECASE
)
_TEMPERATURE_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*°?\s*C" + _RANGE_SEPARATOR + r"(-?\d+(?:\.\d+)?)\s*°?\s*C", re.IGNORECASE
)
# W4's specification records read: DigiKey lists Supplier Device Package = "8-SOIC".
_LISTED_SPEC_RE = re.compile(r'\blists (.+?) = "(.*)"')
_PACKAGE_NAME_RE = re.compile(r"\bpackage\b", re.IGNORECASE)
# Free-text claims such as "package SOIC-8". The value must hold a digit, so a
# notice title like "Package material change" is not read as a package.
_PACKAGE_TEXT_RE = re.compile(r"\bpackage\b\s*[:=]?\s*([A-Za-z0-9-]*\d[A-Za-z0-9-]*)", re.IGNORECASE)


def _is_part_identity(value: object) -> bool:
    return isinstance(value, dict) and {"kind", "value", "namespace"} <= value.keys()


def _same_subject(a: PartIdentity, b: PartIdentity) -> bool:
    return a["kind"] == b["kind"] and a["value"] == b["value"] and a["namespace"] == b["namespace"]


def _records_for(subject: PartIdentity, records: list[Evidence]) -> list[Evidence]:
    return [r for r in records if _same_subject(r["subject"], subject)]


def _claims(records: list[Evidence]) -> list[tuple[str, str]]:
    """(evidence_id, claim) pairs."""
    return [(r["evidence_id"], r["claim"]) for r in records]


def _extract_range(claims: list[tuple[str, str]], pattern: re.Pattern) -> tuple[float, float, str] | None:
    """First range match across claims; returns (low, high, evidence_id)."""
    for evidence_id, claim in claims:
        match = pattern.search(claim)
        if match:
            low, high = float(match.group(1)), float(match.group(2))
            return min(low, high), max(low, high), evidence_id
    return None


_RANGE_REQUIREMENTS = {
    "supply_voltage_range": (_VOLTAGE_RANGE_RE, "V"),
    "temperature_range": (_TEMPERATURE_RANGE_RE, "C"),
}

# (bucket, message, evidence_ids, missing requirement key or None)
Check = tuple[str, str, list[str], str | None]


def _check_range_requirement(
    requirement: str, pattern: re.Pattern, unit: str,
    original_claims: list[tuple[str, str]], candidate_claims: list[tuple[str, str]],
) -> Check:
    label = REQUIREMENTS[requirement]
    required = _extract_range(original_claims, pattern)
    offered = _extract_range(candidate_claims, pattern)
    if required is None or offered is None:
        return "unknown", f"{label}: no {unit}-range data for {'original' if required is None else 'candidate'}", [], requirement
    req_low, req_high, req_id = required
    off_low, off_high, off_id = offered
    if off_low <= req_low and off_high >= req_high:
        return (
            "passed",
            f"{label}: {off_low}{unit}-{off_high}{unit} within required {req_low}{unit}-{req_high}{unit}",
            [req_id, off_id],
            None,
        )
    return (
        "failed",
        f"{label}: {off_low}{unit}-{off_high}{unit} does not cover required {req_low}{unit}-{req_high}{unit}",
        [req_id, off_id],
        None,
    )


# One package value: (publisher, attribute, value as written, comparable form, evidence_id).
PackageValue = tuple[str, str, str, frozenset[str], str]


def _attribute_key(name: str) -> str:
    """"Package / Case" (DigiKey) and "Case/Package" (Octopart) name one attribute."""
    return " ".join(sorted(re.findall(r"[a-z0-9]+", name.lower())))


def _package_form(value: str) -> frozenset[str]:
    """'8-SOIC (0.154", 3.90mm Width)' and 'SOIC-8' compare equal."""
    return frozenset(re.findall(r"[a-z]+|\d+", re.sub(r"\(.*?\)", "", value).lower()))


def _package_values(records: list[Evidence]) -> list[PackageValue]:
    values: list[PackageValue] = []
    for record in records:
        claim = record["claim"]
        listed = _LISTED_SPEC_RE.search(claim)
        if listed:
            name, value = listed.group(1).strip(), listed.group(2).strip()
            if not _PACKAGE_NAME_RE.search(name):
                continue  # another attribute; "Packaging" (tube, reel) is not the package
        else:
            text = _PACKAGE_TEXT_RE.search(claim)
            if not text:
                continue
            name, value = "package", text.group(1)
        form = _package_form(value)
        if form:
            values.append((record["publisher"] or "", _attribute_key(name), value, form, record["evidence_id"]))
    return values


def _check_package(original: list[Evidence], candidate: list[Evidence]) -> Check:
    """Pass on any equal pair; fail only when one source lists the two differently.

    Sources spell packages differently ("SOIC" against "8-SOIC"), so values
    that differ across sources or attributes stay unknown, never a mismatch.
    """
    label = REQUIREMENTS["package"]
    required = _package_values(original)
    offered = _package_values(candidate)
    if not required or not offered:
        return "unknown", f"{label}: no package data for {'original' if not required else 'candidate'}", [], "package"
    for req in required:
        for off in offered:
            if req[3] == off[3]:
                return "passed", f"{label}: '{off[2]}' matches required '{req[2]}'", [req[4], off[4]], None
    for req in required:
        for off in offered:
            if (req[0], req[1]) == (off[0], off[1]):
                return "failed", f"{label}: '{off[2]}' does not match required '{req[2]}'", [req[4], off[4]], None
    return (
        "unknown",
        f"{label}: candidate '{offered[0][2]}' and original '{required[0][2]}' come from "
        "different sources or fields, so they cannot be compared",
        [], "package",
    )


_AVAILABLE_KEYWORDS = ("in stock", "available now", "available")
_UNAVAILABLE_KEYWORDS = (
    "not recommended for new designs", "nrnd", "obsolete", "discontinued",
    "last time buy", "not available", "out of stock", "end of life",
)


_FALSE_FACT = re.compile(r"\b(?:EndOfLife|Discontinued)=(?:True|False)\b")


def _assess_availability(records: list[tuple[str, str]]) -> str:
    # The status claim writes its facts as assignments ("Discontinued=False"), so the
    # field name alone must not read as an end-of-life keyword. A status that actually
    # says so, ProductStatus='Discontinued', still matches because the value stays.
    claims = [_FALSE_FACT.sub(" ", claim) for _, claim in records]
    hit_available = any(any(k in claim.lower() for k in _AVAILABLE_KEYWORDS) for claim in claims)
    hit_unavailable = any(any(k in claim.lower() for k in _UNAVAILABLE_KEYWORDS) for claim in claims)
    if hit_available and hit_unavailable:
        return "unknown"
    if hit_unavailable:
        return "unavailable"
    if hit_available:
        return "available"
    return "not_checked"


def _explain(scope: str, checked: int, passed: int, failed: int, unknown: int, not_run: list[str]) -> str:
    if not checked and not not_run:
        return f"No requirements declared for scope '{scope}'; nothing was checked."
    sentences = []
    if checked:
        sentences.append(
            f"{passed} of {checked} requirements checked; "
            f"{failed} failed; {unknown} unknown for lack of specification data."
        )
    if not_run:
        sentences.append(f"Not checked automatically, so check by hand: {', '.join(not_run)}.")
    return " ".join(sentences)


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

    original_records = _records_for(candidate["original"], evidence) + _records_for(candidate["original"], candidate["specifications"])
    candidate_records = _records_for(candidate["proposed"], candidate["specifications"]) + _records_for(candidate["proposed"], evidence)
    original_claims = _claims(original_records)
    candidate_claims = _claims(candidate_records)

    checks_passed: list[str] = []
    checks_failed: list[str] = []
    checks_unknown: list[str] = []
    not_run: list[str] = []
    missing_information: list[str] = []
    used_evidence_ids: set[str] = set()

    requirements = context.get("requirements", [])
    for requirement in requirements:
        if requirement in _RANGE_REQUIREMENTS:
            pattern, unit = _RANGE_REQUIREMENTS[requirement]
            bucket, message, ids, missing = _check_range_requirement(
                requirement, pattern, unit, original_claims, candidate_claims
            )
        elif requirement == "package":
            bucket, message, ids, missing = _check_package(original_records, candidate_records)
        else:
            not_run.append(requirement)  # no rule: shown, never passed or failed
            continue
        used_evidence_ids.update(ids)
        if bucket == "passed":
            checks_passed.append(message)
        elif bucket == "failed":
            checks_failed.append(message)
        else:
            checks_unknown.append(message)
            if missing:
                missing_information.append(missing)

    checked = len(requirements) - len(not_run)
    if checks_failed:
        technical_status = "incompatible"
    elif checks_unknown or not checked:
        technical_status = "undetermined"
    else:
        technical_status = "compatible"

    availability_status = _assess_availability(candidate_claims)

    assessment = CandidateAssessment(
        candidate_id=candidate_id,
        technical_status=technical_status,
        availability_status=availability_status,
        checks_passed=checks_passed,
        checks_failed=checks_failed,
        checks_unknown=checks_unknown,
        explanation=_explain(
            context.get("scope"), checked, len(checks_passed), len(checks_failed),
            len(checks_unknown), not_run,
        ),
        missing_information=missing_information,
        limitations=[],
        evidence_ids=sorted(used_evidence_ids),
        lifecycle=candidate_lifecycle,
        checks_not_run=[f"{requirement}: {NOT_CHECKED}" for requirement in not_run],
    )
    return Outcome(status="complete", value=assessment, issues=[], evidence=[])
