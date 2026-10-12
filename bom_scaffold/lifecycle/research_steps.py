"""The Evidence Researcher's steps that involve no model, shared by every runner.

A runner validates the request, runs the source adapter, lets its model review or
classify, and hands what the model said to `assemble`. Python owns every other
field. A `ResearchFailure` raised on the way fails the part's research with a
stable code; the runner turns it into an outcome with `failed`.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import combinations
import json
from typing import Any, Callable, Sequence

from ..contracts import (Evidence, EvidenceResearchRequest, EvidenceResearchResult, Issue, Outcome,
                         PartIdentity, PcnClassification)
from ..clients.model_client import ModelClientError
from .evidence_records import (
    SourceBatch, SourceRecord, list_schema, string_schema, validate_records, validate_request, validate_shape,
)
from .pcn_classifier import PcnReport, unclear_reason, validate_notices


_MESSAGES = {
    "evidence_research_request_invalid": "The research request is invalid or exceeds the supported budget.",
    "evidence_researcher_not_configured": "No Evidence Researcher runtime is configured.",
    "evidence_researcher_timeout": "The model request timed out.",
    "evidence_researcher_transport_failed": "The model endpoint did not return a usable response.",
    "evidence_researcher_tool_call_invalid": "The model did not request the required tool with the exact subject.",
    "evidence_researcher_source_invalid": "An approved tool returned invalid source records.",
    "evidence_researcher_output_invalid": "The model analysis failed validation after one repair attempt.",
    "evidence_researcher_tool_failed": "An approved source lookup failed; source coverage is incomplete.",
    "evidence_researcher_tool_timeout": "An approved source lookup timed out; source coverage is incomplete.",
    "evidence_researcher_failed": "The Evidence Researcher could not finish the investigation.",
}
_TOOL_FAILURES = {"evidence_researcher_tool_failed", "evidence_researcher_tool_timeout"}


class ResearchFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code if code in _MESSAGES else "evidence_researcher_failed"
        super().__init__(_MESSAGES[self.code])


def _issue(code: str) -> Issue:
    return {"kind": "input" if code == "evidence_research_request_invalid" else "operational",
            "code": code, "message": _MESSAGES[code], "scope": "invoke_evidence_researcher"}


def failed(code: str, issues: list[Issue] | None = None) -> Outcome[EvidenceResearchResult]:
    return {"status": "failed", "value": None,
            "issues": (issues or []) + [_issue(code)], "evidence": []}


def finished(result: EvidenceResearchResult, issues: list[Issue]) -> Outcome[EvidenceResearchResult]:
    """The outcome of research that ran to the end: `partial` when the adapter reported a failure."""
    return {"status": "partial" if issues else "complete", "value": result,
            "issues": issues, "evidence": result["findings"]}


def model_call(call: Callable[..., Any], *args: Any) -> Any:
    """One model call. A timeout or any other failure of it fails the part's research."""
    try:
        return call(*args)
    except ModelClientError as exc:
        code = ("evidence_researcher_timeout" if exc.code == "model_timeout"
                else "evidence_researcher_transport_failed")
        raise ResearchFailure(code) from exc
    except ResearchFailure:
        raise
    except TimeoutError as exc:
        raise ResearchFailure("evidence_researcher_timeout") from exc
    except Exception as exc:
        raise ResearchFailure("evidence_researcher_transport_failed") from exc


def checked_request(raw: Any) -> EvidenceResearchRequest:
    """A validated copy of the request; an invalid one is the `input` failure."""
    try:
        return validate_request(raw)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ResearchFailure("evidence_research_request_invalid") from exc


def tool_failure_code(code: str) -> str:
    """Adapter failure codes are untrusted: anything unknown is a plain tool failure."""
    return code if code in _TOOL_FAILURES else "evidence_researcher_tool_failed"


def search_sources(search: Callable[[PartIdentity], SourceBatch],
                   subject: PartIdentity) -> tuple[SourceBatch, list[Issue]]:
    """Run the source adapter; returns its batch and one issue per failure it reported.

    An adapter that raises is an empty batch with a failure code, so the research goes on
    and ends `partial`. Assign the issues before the next step: they belong on a later failure too.
    """
    try:
        batch = search(deepcopy(subject))
    except TimeoutError:
        batch = SourceBatch(failure_codes=["evidence_researcher_tool_timeout"])
    except Exception:
        batch = SourceBatch(failure_codes=["evidence_researcher_tool_failed"])
    try:
        if not isinstance(batch, SourceBatch):
            raise ValueError("Invalid source batch")
        validate_shape(batch.failure_codes, list_schema(string_schema(100), 8))
        validate_shape(batch.limitations, list_schema(string_schema(240), 8))
    except (ValueError, TypeError) as exc:
        raise ResearchFailure("evidence_researcher_source_invalid") from exc
    return batch, [_issue(tool_failure_code(code)) for code in dict.fromkeys(batch.failure_codes)]


def source_records(batch: SourceBatch, approved_hosts: frozenset[str]) -> list[SourceRecord]:
    """A validated copy of the batch's records; its notices are checked with them, not returned."""
    try:
        records = validate_records(batch, approved_hosts)
        validate_notices(batch.notices)
        validate_records(SourceBatch(records=records + [n.record for n in batch.notices]), approved_hosts)
    except (ValueError, TypeError) as exc:
        raise ResearchFailure("evidence_researcher_source_invalid") from exc
    return records


def add_notice_records(records: list[SourceRecord], pcn: PcnReport,
                       approved_hosts: frozenset[str]) -> list[SourceRecord]:
    """R10: the classified notices' records join the others and are validated with them."""
    try:
        return validate_records(SourceBatch(records=records + pcn.records), approved_hosts)
    except (ValueError, TypeError) as exc:
        raise ResearchFailure("evidence_researcher_source_invalid") from exc


def comparable(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip("?.!")


def assemble(request: EvidenceResearchRequest, records: list[SourceRecord],
             tool_limits: list[str], make_id: Callable[[], str], pcn: PcnReport | None = None, *,
             conflicts: Sequence[dict[str, Any]] = (), missing_information: Sequence[str] = (),
             limitations: Sequence[str] = (),
             unresolved_questions: Sequence[str] = (), ask_which_source: bool = True) -> EvidenceResearchResult:
    """Build the result. Findings, IDs, mismatches and classifications are Python's alone.

    The keyword arguments are what the runner adds, placed before Python's own lines:
    `conflicts` as `{"record_ids": [...], "explanation": ...}` over record IDs (`prior_<n>`
    for prior evidence), the rest as text. Repeated lines are reported once.
    `ask_which_source=False` is for a runner whose own unresolved questions already say why
    no exact-subject record was found.
    """
    subject = request["subject"]
    exact = [r for r in records if r["subject"] == subject]
    findings: list[Evidence] = []
    for record in exact:
        findings.append({"evidence_id": make_id(), "subject": deepcopy(subject),
                         "claim": record["claim"], "source_locator": record["source_locator"],
                         "publisher": record["publisher"], "retrieved_at": record["retrieved_at"],
                         "published_on": record["published_on"], "effective_on": record["effective_on"],
                         "limitations": list(record["limitations"])})
    ids = [e["evidence_id"] for e in findings]
    prior_ids = {e["evidence_id"] for e in request["known_evidence"] + request["lookup"]["evidence"]
                 + (request["lookup"]["value"] or [])}
    if len(set(ids)) != len(ids) or prior_ids.intersection(ids) or any(not isinstance(i, str) or not i.strip() for i in ids):
        raise ResearchFailure("evidence_researcher_failed")
    references = {r["record_id"]: e["evidence_id"] for r, e in zip(exact, findings)}
    prior = {e["evidence_id"]: e for e in request["known_evidence"] + request["lookup"]["evidence"]
             + (request["lookup"]["value"] or [])}
    references.update({f"prior_{i}": e["evidence_id"] for i, e in enumerate(prior.values())})
    found = [f"{' / '.join(references[rid] for rid in c['record_ids'])}: {c['explanation']}"
             for c in conflicts]
    for left, right in combinations(exact, 2):
        a, b = left["lifecycle_status"], right["lifecycle_status"]
        if a and b and comparable(a) != comparable(b):
            found.append(f"Source status disagreement: {references[left['record_id']]} reports {a}; {references[right['record_id']]} reports {b}.")
    classifications: list[PcnClassification] = []
    if pcn:
        for rid, decision in pcn.decisions.items():
            category = decision.category
            if rid in references and category != "routine_change":  # report() already drops routine
                classification: PcnClassification = {
                    "evidence_id": references[rid], "category": category,
                    "quote": decision.quote,
                }
                reason = unclear_reason(decision)
                if reason is not None:  # NotRequired: absent for every other category
                    classification["reason"] = reason
                classifications.append(classification)
        found.extend(f"{references[rid]}: {text}" for rid, text in pcn.conflicts.items() if rid in references)
    limits = list(limitations) + tool_limits + (pcn.limitations if pcn else [])
    limits.extend(note for r in records for note in r["limitations"])
    if any(r["authority"] != "manufacturer" for r in exact):
        limits.append("Distributor status is distributor-scoped, not a manufacturer lifecycle declaration.")
    if any(r["category"] == "availability" for r in exact):
        limits.append("Stock and orderability describe availability, not lifecycle status.")
    missing = list(missing_information)
    unresolved = list(unresolved_questions)
    if not exact:
        missing.append("The approved search returned no usable exact-subject source records.")
        if ask_which_source:
            unresolved.append("Which approved source can establish lifecycle facts for this exact part?")
    if not any(r["authority"] == "manufacturer" and r["category"] == "lifecycle" for r in exact):
        missing.append("This search did not obtain an explicit manufacturer lifecycle declaration.")
    return {"findings": findings, "conflicts": list(dict.fromkeys(found)),
            "missing_information": list(dict.fromkeys(missing)), "limitations": list(dict.fromkeys(limits)),
            "unresolved_questions": list(dict.fromkeys(unresolved)),
            "identity_mismatches": [f"{r['record_id']}: source subject {json.dumps(r['subject'], sort_keys=True)} differs from the requested subject. Source: {r['source_locator']}"
                                    for r in records if r["subject"] != subject],
            "pcn_classifications": classifications}
