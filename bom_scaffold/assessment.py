"""Workstream 5: replacement checks. No comparison logic is implemented."""
from .contracts import (
    AssessmentContext, CandidateAssessment, Evidence, LifecycleResult,
    Outcome, ReplacementCandidate,
)


def check_candidate(
    candidate: ReplacementCandidate, context: AssessmentContext,
    evidence: list[Evidence], candidate_lifecycle: Outcome[LifecycleResult],
) -> Outcome[CandidateAssessment]:
    """Python performs agreed exact/numeric checks where reliable data permits."""
    raise NotImplementedError("The team will implement candidate checks")
