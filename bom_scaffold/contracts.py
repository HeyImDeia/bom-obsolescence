"""Student-friendly shared data shapes, revision v1. No validation code.
Python 3.11+ standard library only. See docs/contracts.md.
"""
from typing import Generic, Literal, NotRequired, TypeVar, TypedDict


class BomLine(TypedDict):
    line_id: str
    source_file: str
    source_location: str
    raw_cells: list[str | None]
    headers: NotRequired[list[str | None]]


class PartIdentity(TypedDict):
    kind: Literal["mpn", "distributor", "other"]
    value: str
    namespace: str | None


class Issue(TypedDict):
    kind: Literal["input", "uncertainty", "unsupported", "operational"]
    code: str
    message: str
    scope: str
    source_location: NotRequired[str]
    evidence_ids: NotRequired[list[str]]


T = TypeVar("T")


class Outcome(TypedDict, Generic[T]):
    status: Literal["complete", "partial", "failed", "unsupported", "not_attempted"]
    value: T | None
    issues: list[Issue]
    evidence: list["Evidence"]


class IdentityResult(TypedDict):
    line_id: str
    observed: list[PartIdentity]
    candidates: list[PartIdentity]
    selected: PartIdentity | None
    state: Literal["resolved", "ambiguous", "unresolved", "unsupported"]
    explanation: str
    evidence_ids: list[str]


class Evidence(TypedDict):
    evidence_id: str
    subject: PartIdentity
    claim: str
    source_locator: str
    publisher: str | None
    retrieved_at: str
    published_on: str | None
    effective_on: str | None
    limitations: list[str]


class LifecycleResult(TypedDict):
    subject: PartIdentity
    state: Literal["known", "unknown", "conflicting", "unsupported"]
    lifecycle_label: str | None
    risk_summary: str
    explanation: str
    evidence_ids: list[str]


class AssessmentContext(TypedDict):
    scope: str
    requirements: list[str]
    source_notes: str


class ReplacementCandidate(TypedDict):
    candidate_id: str
    original: PartIdentity
    proposed: PartIdentity
    reason: str
    specifications: list[Evidence]
    evidence_ids: list[str]


class CandidateAssessment(TypedDict):
    candidate_id: str
    technical_status: Literal["compatible", "incompatible", "undetermined", "unsupported"]
    availability_status: Literal["available", "unavailable", "unknown", "not_checked"]
    checks_passed: list[str]
    checks_failed: list[str]
    checks_unknown: list[str]
    explanation: str
    missing_information: list[str]
    limitations: list[str]
    evidence_ids: list[str]
    lifecycle: Outcome[LifecycleResult]


class EvidenceResearchRequest(TypedDict):
    subject: PartIdentity
    lookup: Outcome[list[Evidence]]
    known_evidence: list[Evidence]
    questions: list[str]


class PcnClassification(TypedDict):
    evidence_id: str
    category: Literal["end_of_life", "design_or_part_change", "unclear"]
    quote: str | None


class EvidenceResearchResult(TypedDict):
    findings: list[Evidence]
    conflicts: list[str]
    missing_information: list[str]
    limitations: list[str]
    unresolved_questions: list[str]
    identity_mismatches: list[str]
    # Proposed (W3, see docs/coordination.md): one entry per reported change notice.
    pcn_classifications: NotRequired[list[PcnClassification]]


class AlternativeSearchRequest(TypedDict):
    original: PartIdentity
    lifecycle: Outcome[LifecycleResult]
    context: AssessmentContext
    known_specifications: list[Evidence]
    questions: list[str]
    candidates: NotRequired[list[ReplacementCandidate]]
    checks: NotRequired[dict[str, Outcome[CandidateAssessment]]]


class AlternativeSearchResult(TypedDict):
    candidates: list[ReplacementCandidate]
    explanations: dict[str, str]
    missing_information: dict[str, list[str]]
    unresolved_questions: list[str]


class PartResult(TypedDict):
    line: BomLine
    identity: Outcome[IdentityResult]
    lifecycle: Outcome[LifecycleResult]
    context: AssessmentContext
    candidates: Outcome[list[ReplacementCandidate]]
    assessments: dict[str, Outcome[CandidateAssessment]]
    evidence: list[Evidence]


class RunResult(TypedDict):
    run_id: str
    input_source: str
    ingestion: Outcome[list[BomLine]]
    parts: list[PartResult]
    status: Literal["complete", "partial", "failed", "unsupported"]
    issues: list[Issue]
