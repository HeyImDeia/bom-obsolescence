"""Student-friendly shared data shapes, revision v1 plus agreed
BomLine.column_roles (Student 2, agreed on the integration branch). No validation code.
Python 3.11+ standard library only. See docs/contracts.md.
"""
from typing import Generic, Literal, NotRequired, TypeVar, TypedDict


class ColumnRole(TypedDict):
    field: str
    confidence: float
    status: Literal["accepted", "maybe"]
    method: str
    reason: str


class BomLine(TypedDict):
    line_id: str
    source_file: str
    source_location: str
    raw_cells: list[str | None]
    headers: NotRequired[list[str | None]]
    column_roles: NotRequired[list[ColumnRole | None]]


class PartIdentity(TypedDict):
    kind: Literal["mpn", "distributor", "other"]
    value: str
    namespace: str | None
    # Vendor-link identities (see docs/decisions.md): a retail listing's name was
    # matched against a catalogue, so the part number is proposed rather than
    # observed, and carries how sure that match was. Absent for every other
    # identity, which is how a consumer tells the two apart.
    confidence: NotRequired[float]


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
    # Proposed (W2 → W1, see docs/decisions.md): part numbers the BOM itself
    # lists as accepted substitutes for this line, kind "mpn", namespace the
    # canonical paired manufacturer or None. They never change state or
    # selected and are never looked up. Absent means none were listed.
    approved_alternates: NotRequired[list[PartIdentity]]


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
    # Decided by Python in assess_lifecycle from the evidence, never by an agent.
    # risk_summary keeps the "<Level>: <sentence>" prefix for readability, but
    # consumers read risk_level.
    risk_level: Literal["Low", "Medium", "High", "Unknown"]
    risk_summary: str
    explanation: str
    evidence_ids: list[str]
    # Optional (#22): which cited evidence_ids the Evidence Researcher (the AI)
    # found, and the change-notice classifications that fed risk_level, so the
    # report can mark what the AI contributed. Absent means none were recorded.
    ai_evidence_ids: NotRequired[list[str]]
    pcn_classifications: NotRequired[list["PcnClassification"]]
    # Optional: DigiKey's DateLastBuyChance as an ISO date, set only for EOL and
    # OBSOLETE parts that have one. Also named in risk_summary; this copy is
    # for consumers such as the Odoo sync that need the date itself.
    last_buy_date: NotRequired[str]


class AssessmentContext(TypedDict):
    scope: str
    # W5's requirement keys (assessment.REQUIREMENTS, e.g. "package"); any
    # other text is carried and reported as not checked automatically (#21).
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
    # #21: one "<requirement>: not checked automatically" note per requirement
    # that is not one of W5's keys (assessment.REQUIREMENTS). These are never
    # passed or failed. Absent in runs saved before #21.
    checks_not_run: NotRequired[list[str]]


class EvidenceResearchRequest(TypedDict):
    subject: PartIdentity
    lookup: Outcome[list[Evidence]]
    known_evidence: list[Evidence]
    questions: list[str]


class PcnClassification(TypedDict):
    evidence_id: str
    category: Literal["end_of_life", "design_or_part_change", "unclear"]
    quote: str | None
    # Why an "unclear" notice is unclear; absent for the other categories.
    # eol_signal wins over the other two: Python found an end-of-life word.
    reason: NotRequired[Literal["eol_signal", "quote_unverified", "model_unclear"] | None]


class EvidenceResearchResult(TypedDict):
    findings: list[Evidence]
    conflicts: list[str]
    missing_information: list[str]
    limitations: list[str]
    unresolved_questions: list[str]
    identity_mismatches: list[str]
    # Agreed (W3, see docs/decisions.md): one entry per reported change notice.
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
