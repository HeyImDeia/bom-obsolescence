"""Evidence Researcher on a decision model (Nimble): no tool request, no analysis call.

The UI installs this runner. Python calls the source adapter directly, the model
classifies notices and selects supporting sentences, and Python builds the research
result. The previous Qwen runner remains available for historical benchmark replay.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from ..contracts import EvidenceResearchRequest, EvidenceResearchResult, Issue, Outcome, PartIdentity
from .evidence_records import SourceBatch
from .pcn_classifier import PcnReport, classify_notices_nimble, report
from .research_steps import (
    ResearchFailure, add_notice_records, assemble, checked_request, failed, finished, model_call,
    search_sources, source_records,
)


# How the source adapter (sources.py) starts the limitation that says why it has no status or
# read no notice. The line is repeated in the unresolved question, so the question names its
# own reason.
_STATUS_REASONS = ("DigiKey returned no product record", "The returned DigiKey record has no product status",
                   "DigiKey lists this part number under several manufacturers",
                   "This source adapter supports MPN identities only")
_NOTICE_REASONS = ("PCNs were not searched:", "DigiKey lists no change notices", "DigiKey's change-notice list",
                   "PCN documents were not read:", "Change notices not read:")
_OTHER_PART = "DigiKey's record names a different part or manufacturer than requested."


@dataclass
class NimbleResearcher:
    ask: Callable[[Any, dict[str, Any]], dict[str, Any]]
    search: Callable[[PartIdentity], SourceBatch]
    approved_hosts: frozenset[str]
    evidence_id_factory: Callable[[], str] = field(default=lambda: f"ev_{uuid4().hex}", repr=False)

    def _ask(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        # An outage fails the part's research; it never leaves a notice `unclear`.
        return model_call(self.ask, state, questions)

    def invoke(self, raw: EvidenceResearchRequest) -> Outcome[EvidenceResearchResult]:
        issues: list[Issue] = []
        try:
            request = checked_request(raw)
            batch, issues = search_sources(self.search, request["subject"])
            records = source_records(batch, self.approved_hosts)
            pcn: PcnReport | None = None
            if batch.notices:
                pcn = report(classify_notices_nimble(self._ask, batch.notices))
                records = add_notice_records(records, pcn, self.approved_hosts)
            result = assemble(request, records, batch.limitations, self.evidence_id_factory, pcn,
                              unresolved_questions=_open_questions(request["subject"], batch, issues),
                              ask_which_source=False)
            return finished(result, issues)
        except ResearchFailure as exc:
            return failed(exc.code, issues)
        except Exception:
            # No raw exception, answer or request text enters issues.
            return failed("evidence_researcher_failed", issues)


def _open_questions(subject: PartIdentity, batch: SourceBatch, issues: list[Issue]) -> list[str]:
    """The research questions the sources left open, each with its reason.

    Question 1 is answered by a DigiKey status record for the exact subject, question 3 by a
    notice for it that was read (and so classified). The manufacturer-declaration question is
    not here: `assemble` reports that gap once, as missing information.
    """
    statuses = [r["subject"] for r in batch.records if r["publisher"] == "DigiKey" and r["lifecycle_status"]]
    read = [n.record["subject"] for n in batch.notices if n.excerpt is not None]
    failure = issues[0]["message"] if issues else None
    questions: list[str] = []
    if subject not in statuses:
        questions.append("DigiKey's lifecycle status for this exact part is not known. " + (
            _OTHER_PART if statuses else
            _reason(batch, _STATUS_REASONS) or failure or "The source search returned no DigiKey status record."))
    if subject not in read:
        questions.append("Whether the manufacturer has announced a change or discontinuance is not known. " + (
            _OTHER_PART if read else
            _reason(batch, _NOTICE_REASONS) or failure or "The source search returned no change notices."))
    return questions


def _reason(batch: SourceBatch, starts: tuple[str, ...]) -> str | None:
    return next((line for line in batch.limitations if line.startswith(starts)), None)
