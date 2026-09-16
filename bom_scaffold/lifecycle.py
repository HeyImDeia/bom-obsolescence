"""Workstream 3: normal lookups, Evidence Researcher and lifecycle interpretation."""
from .contracts import (
    Evidence, EvidenceResearchRequest, EvidenceResearchResult,
    LifecycleResult, Outcome, PartIdentity,
)


def lookup_lifecycle(subject: PartIdentity) -> Outcome[list[Evidence]]:
    """Python performs the standard lookup before deciding whether research is needed."""
    raise NotImplementedError("The team will implement standard lifecycle lookup")


def invoke_evidence_researcher(request: EvidenceResearchRequest) -> Outcome[EvidenceResearchResult]:
    """Boundary for the Evidence Researcher role; no prompt, model or tool is provided."""
    raise NotImplementedError("The team will implement the Evidence Researcher")


def assess_lifecycle(
    subject: PartIdentity, lookup: Outcome[list[Evidence]],
    research: Outcome[EvidenceResearchResult],
) -> Outcome[LifecycleResult]:
    """Python interprets evidence and preserves lookup/research problems."""
    raise NotImplementedError("The team will implement lifecycle assessment")
