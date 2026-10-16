"""Application coordination that keeps each BOM handoff visible."""
from collections.abc import Callable
from copy import deepcopy
from functools import lru_cache
from typing import Any, Literal, NamedTuple
from urllib.parse import urlsplit
from uuid import uuid4

from .alternatives.finder import build_sources, invoke_alternative_finder
from .assessment import REQUIREMENTS, check_candidate, went_through_no_check
from .clients.digikey import DigiKeyClient, DigiKeyError
from .contracts import (
    AlternativeSearchRequest, AlternativeSearchResult, AssessmentContext, BomLine,
    CandidateAssessment, Evidence, EvidenceResearchResult, IdentityResult, Issue,
    LifecycleResult, Outcome, PartIdentity, PartResult, ReplacementCandidate, RunResult,
)
from .bom.ingestion import (
    apply_identity_mismatches, confirm_manufacturer, declared_fields, ingest_bom,
    lookup_subject, prepare_identity,
)
from .lifecycle import (
    assess_lifecycle, digikey_client, lookup_lifecycle, lookup_manufacturers,
    needs_research, research_if_needed,
)
from .sources.cache import SourcesCache
from .sources.fetch import VendorFetchError, VendorFetcher
from .sources.identify import VendorIdentity, identify_page
from .sources.resolve import ProposedPart, resolve_name
from .alternatives.cache import W4Cache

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
    vendor_sources: VendorSources | None = None,
    progress: Progress | None = None,
    full_lines: bool = False,
) -> RunResult:
    """Run each BOM line sequentially so one shared model stays safe.

    BOM lines get the light lifecycle check unless ``full_lines`` is set: then
    each line also reads its change notices (one call per line, 50 per DigiKey
    window) and gets the Evidence Researcher when the lookup leaves questions.

    A line with no identity but a product link goes through the vendor path
    first (``_resolve_from_vendor_url``): the page names the product and a
    keyword search proposes a part number.

    High and Medium risk parts then get replacement candidates found and
    checked (``_alternatives_for_part``). ``alternative_finder`` replaces the
    Alternative Finder, for tests; by default W4 builds its own sources and model.
    ``vendor_sources`` does the same for the vendor path. A service that fails
    twice is not called again in this run (``ServiceGuard``).
    """
    guard = ServiceGuard()
    base_finder = alternative_finder or _default_finder(guard)
    vendor = _VendorRuntime(vendor_sources)
    report = progress or (lambda step, done, total: None)
    report("reading", 0, 0)
    ingestion = ingest_bom(source_locator)
    parts: list[PartResult] = []
    part_context = _replacement_context(context)
    lines = ingestion["value"] or []
    for number, line in enumerate(lines, 1):
        def step(name: str, number: int = number) -> None:
            report(name, number, len(lines))

        def finder(
            request: AlternativeSearchRequest, line: BomLine = line,
            step: Callable[[str], None] = step,
        ) -> Outcome[AlternativeSearchResult]:
            return _guarded_find(
                request, base_finder, guard, line,
                withholds_nexar=alternative_finder is None,
                on_call=lambda: step("candidates"),
            )

        report("identity", number, len(lines))
        identity = prepare_identity(line, [])
        if _needs_vendor_lookup(identity):
            identity = _resolve_from_vendor_url(identity, line, vendor, guard)
        subject = lookup_subject(identity)
        if subject is not None and subject["namespace"] is None:
            identity = _confirmed_manufacturer(identity, subject, line, guard)
            subject = lookup_subject(identity)
        if (
            subject is None
            or identity["value"] is None
            or identity["value"]["state"] != "resolved"
        ):
            lifecycle = _blocked_lifecycle(line)
        else:
            lifecycle, research = _guarded_lifecycle(
                subject, line, guard, full=full_lines, step=step,
            )
            mismatches = (
                research["value"]["identity_mismatches"]
                if research and research["value"] else []
            )
            if mismatches:
                identity = apply_identity_mismatches(identity, mismatches, "Evidence Researcher")
                lifecycle = _withdrawn_lifecycle(lifecycle, line)
        candidates, assessments, found = _alternatives_for_part(
            line, identity, lifecycle, part_context, finder, guard,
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
    run_id = f"run_{uuid4().hex}"
    return assemble_run(
        run_id, source_locator, ingestion, parts, run_issues=guard.run_issues(run_id),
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
    finder: AlternativeFinder, guard: "ServiceGuard",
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
    return _search_alternatives(line, selected, lifecycle, context, finder, guard)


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
    context: AssessmentContext, finder: AlternativeFinder, guard: "ServiceGuard",
) -> PartAlternatives:
    """Find, check and, when nothing passed, explain up to three candidates.

    A candidate that went through no check (an Unchecked Candidate) has neither
    passed nor failed: it is reported as found but not checked, with the reason.
    When none passed, only the others get the near-miss pass.
    """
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
        candidate_lifecycle, _ = _guarded_lifecycle(
            candidate["proposed"], line, guard, full=rank == 0,
        )
        checked = _merge_evidence(checked, candidate_lifecycle["evidence"])
        assessments[candidate["candidate_id"]] = check_candidate(
            candidate, context,
            _merge_evidence(lifecycle["evidence"], evidence, candidate_lifecycle["evidence"]),
            candidate_lifecycle,
        )

    status = found["status"]
    unchecked = [c for c in candidates if _unchecked(assessments[c["candidate_id"]])]
    if unchecked:
        issues.append(_part_issue(
            "alternatives_unchecked", line, _unchecked_message(unchecked, context),
        ))
    if candidates and not any(_candidate_passed(a) for a in assessments.values()):
        near = {
            cid: assessment for cid, assessment in assessments.items()
            if not _unchecked(assessment)
        }
        if near:
            count = len(near)
            issues.append(_part_issue(
                "alternatives_none_passed", line,
                f"None of the {count} candidate{'s' if count != 1 else ''} passed "
                "its checks; the Alternative Finder explains each near miss.",
            ))
            near_issues, near_status = _explain_near_misses(
                line, request, [c for c in candidates if c["candidate_id"] in near], near,
                finder, asked=_asked(issues),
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


def _unchecked(assessment: Outcome[CandidateAssessment]) -> bool:
    """An Unchecked Candidate: no check passed or failed, and nothing else failed.

    Unavailable or itself High risk is a failure `_candidate_passed` counts, so
    such a candidate is a near miss, not merely unchecked.
    """
    value = assessment["value"]
    if value is None or not went_through_no_check(value):
        return False
    candidate_lifecycle = value["lifecycle"]["value"]
    return value["availability_status"] != "unavailable" and (
        candidate_lifecycle is None or candidate_lifecycle["risk_level"] != "High"
    )


def _unchecked_message(
    candidates: list[ReplacementCandidate], context: AssessmentContext,
) -> str:
    count = len(candidates)
    found = (
        f"{count} candidate{'s were' if count != 1 else ' was'} found but not checked "
        f"({', '.join(c['proposed']['value'] for c in candidates)})"
    )
    requirements = context.get("requirements") or []
    if not requirements:
        return f"No requirements were given, so {found}. Add requirements to check them."
    if not any(requirement in REQUIREMENTS for requirement in requirements):
        return (
            f"None of the requirements given can be checked automatically, so {found}. "
            "Add one of the suggested requirements to check them."
        )
    return f"{found}: the sources publish no data for the requirements given."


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


# --------------------------------------------------------------------------
# Stop calling a service that failed twice in one run (#23)
# --------------------------------------------------------------------------

DIGIKEY = "DigiKey"
# The change-notice endpoint has its own small quota (50 calls per window), so
# running it dry must not stop the product lookups that still work.
DIGIKEY_NOTICES = "DigiKey change notices"
NEXAR = "Nexar"
MODEL = "the model"
# Retail pages, read for the product link on a line that resolved no other way.
# A host that blocks or throttles us is a reason to stop asking it, not a reason
# to stop the run.
VENDOR_SOURCES = "vendor sources"
_FAILURES_BEFORE_SKIP = 2

# Issue codes that mean the service itself failed: it could not be reached,
# timed out, refused the login or ran out of quota. An answer is not a failure
# ("no record", an ambiguous part, a model reply that failed validation), and
# neither is missing configuration, which makes no call there is to stop. The
# Evidence Researcher's codes stand for the model it calls; its source-tool
# failures are not counted, since they may be DigiKey or a PCN document host.
_OUTAGE_CODES = {
    "digikey_authentication_failed": DIGIKEY,
    "digikey_connection_failed": DIGIKEY,
    "digikey_rate_limited": DIGIKEY,
    "digikey_unavailable": DIGIKEY,
    "digikey_pcn_login_expired": DIGIKEY_NOTICES,
    "nexar_authentication_failed": NEXAR,
    "nexar_quota_exceeded": NEXAR,
    "nexar_rate_limited": NEXAR,
    "nexar_unavailable": NEXAR,
    "model_timeout": MODEL,
    "model_unavailable": MODEL,
    "evidence_researcher_timeout": MODEL,
    "evidence_researcher_transport_failed": MODEL,
    # Retail pages. A listing we cannot read, a host that refuses us or one that
    # is throttling us all mean "stop asking this site this run".
    "vendor_fetch_failed": VENDOR_SOURCES,
    "vendor_host_blocked": VENDOR_SOURCES,
    "vendor_rate_limited": VENDOR_SOURCES,
}


class ServiceGuard:
    """Failure counts for one run; a service that failed twice is not called again.

    Services report failures as issue codes rather than exceptions, so each
    guarded call (a W3 lookup, one research run, one Alternative Finder pass)
    is read after it returns and counts at most one failure per service. W4
    may call a source several times inside one pass; that pass is one call.
    ``coordinate_bom`` makes a new guard for every run, so nothing carries
    over between runs or between the UI server's jobs.
    """

    def __init__(self) -> None:
        self._failures: dict[str, int] = {}
        self._last: dict[str, Issue] = {}

    def record(self, outcome: Outcome[Any], *, lookup: bool = False,
               service: str | None = None) -> None:
        """Count the service failures among one call's issues.

        ``lookup`` marks a W3 DigiKey lookup: unless it failed, the product
        details answered, so a DigiKey failure in it came from the change notices.

        ``service`` names the service these issues belong to when the code alone
        cannot. Retail hosts share three codes but fail one at a time, so the
        vendor path passes "vendor sources (<host>)": a host that refuses us
        stops being asked without stopping every other host.
        """
        found: dict[str, Issue] = {}
        for issue in outcome["issues"]:
            if service is not None:
                if issue["code"] in _OUTAGE_CODES:
                    found.setdefault(service, issue)
                continue
            named = _OUTAGE_CODES.get(issue["code"])
            if named == DIGIKEY and lookup and outcome["status"] != "failed":
                named = DIGIKEY_NOTICES
            if named:
                found.setdefault(named, issue)
        for service_name, issue in found.items():
            self._failures[service_name] = self._failures.get(service_name, 0) + 1
            self._last[service_name] = issue

    def down(self, *services: str) -> list[str]:
        """The given services that are no longer called in this run."""
        return [
            service for service in services
            if self._failures.get(service, 0) >= _FAILURES_BEFORE_SKIP
        ]

    def stopped_services(self) -> list[str]:
        """Every service that failed twice, the shared ones first.

        Retail hosts are counted one at a time, so they are found by name rather
        than enumerated: the run does not know which hosts a BOM will name.
        """
        named = self.down(DIGIKEY, DIGIKEY_NOTICES, NEXAR, MODEL, VENDOR_SOURCES)
        return [*named, *sorted(
            service for service in self._failures
            if service.startswith(VENDOR_SOURCES) and service not in named
        )]

    def skipped(self, service: str, line: BomLine) -> Issue:
        """The issue a line gets for a call it did not make."""
        return {
            "kind": "operational",
            "code": "service_unavailable",
            "message": f"{_sentence(service)} was not called for this line: it failed "
                       f"twice earlier in this run ({self._reason(service)}), so it "
                       "is skipped for the rest of the run.",
            "scope": f"line:{line['line_id']}",
            "source_location": line["source_location"],
        }

    def run_issues(self, run_id: str) -> list[Issue]:
        """One issue per stopped service; any of them makes the run partial."""
        return [{
            "kind": "operational",
            "code": "service_stopped",
            "message": f"{_sentence(service)} failed twice in this run "
                       f"({self._reason(service)}); it was not called again, so "
                       "the lines that needed it are incomplete.",
            "scope": f"run:{run_id}",
        } for service in self.stopped_services()]

    def _reason(self, service: str) -> str:
        last = self._last[service]
        return f"last error {last['code']}: {last['message'].rstrip('.')}"


def _sentence(service: str) -> str:
    return service[:1].upper() + service[1:]


def _confirmed_manufacturer(
    identity: Outcome[IdentityResult], subject: PartIdentity, line: BomLine,
    guard: ServiceGuard,
) -> Outcome[IdentityResult]:
    """W2's manufacturer confirmation, or the unresolved line when DigiKey is down."""
    if guard.down(DIGIKEY):
        skipped: Outcome[IdentityResult] = deepcopy(identity)
        skipped["issues"].append(guard.skipped(DIGIKEY, line))
        return skipped
    found = lookup_manufacturers(subject)
    guard.record(found, lookup=True)
    return confirm_manufacturer(identity, found)


# --------------------------------------------------------------------------
# A product link instead of a part number
# --------------------------------------------------------------------------


class VendorSources(NamedTuple):
    """What a vendor lookup needs: a page reader and the catalogue client.

    The client is W3's, so a proposed identity and the lifecycle lookup that
    follows it share one login and one quota.
    """

    fetcher: VendorFetcher
    client: DigiKeyClient


@lru_cache(maxsize=1)
def _default_vendor_sources() -> VendorSources:
    """One page fetcher and its cache per process, so a link is read once."""
    return VendorSources(VendorFetcher(SourcesCache()), digikey_client())


class _VendorRuntime:
    """Builds the vendor sources on first need, and remembers failing to.

    Most runs have no product links at all, and building the sources eagerly
    would create a cache file and log in for nothing. A missing credential is
    remembered rather than retried on every later line.
    """

    def __init__(self, sources: VendorSources | None = None) -> None:
        self._sources = sources
        self._failure: DigiKeyError | None = None

    def sources(self) -> VendorSources | None:
        if self._sources is None and self._failure is None:
            try:
                self._sources = _default_vendor_sources()
            except DigiKeyError as exc:
                self._failure = exc
        return self._sources

    @property
    def failure(self) -> DigiKeyError | None:
        return self._failure


def _needs_vendor_lookup(identity: Outcome[IdentityResult]) -> bool:
    """Whether to try the line's product link.

    Only when nothing else can settle the line. An identity that already
    resolved, or one ``lookup_subject`` can look up, has no need of a page --
    and reading one anyway spends a request and can trip a host that will never
    cooperate, which is exactly what DigiKey's own product pages do.
    """
    if lookup_subject(identity) is not None:
        return False
    value = identity.get("value")
    if not isinstance(value, dict):
        return True
    return value.get("state") != "resolved"


def _product_url(line: BomLine) -> str | None:
    """The line's product or source link, when a column role identified one.

    A cell with no host is not a link. Treating one as a link would spend a
    request and, worse, count a bad cell against the vendor service as though
    the site had failed.
    """
    value = declared_fields(line).get("part_url")
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    return text if urlsplit(text).hostname else None


def _resolve_from_vendor_url(
    identity: Outcome[IdentityResult], line: BomLine, vendor: _VendorRuntime,
    guard: ServiceGuard,
) -> Outcome[IdentityResult]:
    """Propose a part number from the line's retail product link.

    Three honest endings. A name match proposes a part at low confidence and
    resolves the line, tagged so it reads as a proposal rather than a confirmed
    identity. A page that names nothing, or a name no catalogue entry fits,
    leaves the line unresolved and records what the page said -- "we know what
    it is and there is no part number" is a result. A page or a search that
    failed is recorded against the service guard and the line is left alone.

    The page supplies a name and only a name. The marketplace's own identifier
    is evidence, never an MPN, so an ASIN cannot arrive at the lifecycle lookup
    dressed as a part number.
    """
    url = _product_url(line)
    if url is None:
        return identity
    host = urlsplit(url).hostname or ""
    service = f"{VENDOR_SOURCES} ({host})" if host else VENDOR_SOURCES
    if guard.down(service):
        skipped: Outcome[IdentityResult] = deepcopy(identity)
        skipped["issues"].append(guard.skipped(service, line))
        return skipped

    sources = vendor.sources()
    result: Outcome[IdentityResult] = deepcopy(identity)
    if sources is None:
        error = vendor.failure
        code = error.code if error is not None else "vendor_fetch_failed"
        issue = _vendor_search_issue(code, str(error), line)
        result["issues"].append(issue)
        _record_against_guard(guard, issue)
        return result

    try:
        page = sources.fetcher.fetch(url)
    except VendorFetchError as exc:
        issue = _vendor_fetch_issue(exc, line)
        result["issues"].append(issue)
        _record_against_guard(guard, issue, service=service)
        return result

    found = identify_page(page)
    page_record = _vendor_page_evidence(found, page)
    result["evidence"] = [*result.get("evidence", []), page_record]

    if not found.product_name:
        return _leave_unresolved(
            result, line, page_record, url, None,
            "the page published no product name",
        )

    try:
        finding = resolve_name(found.product_name, sources.client)
    except DigiKeyError as exc:
        issue = _vendor_search_issue(exc.code, str(exc), line)
        result["issues"].append(issue)
        _record_against_guard(guard, issue)
        return result

    if not finding.matched:
        return _leave_unresolved(result, line, page_record, url, found.product_name, finding.reason)

    return _propose_part(result, line, finding.part, page_record, url)


def _propose_part(
    result: Outcome[IdentityResult], line: BomLine, part: ProposedPart,
    page_record: Evidence, url: str,
) -> Outcome[IdentityResult]:
    """Resolve the line on the proposed part, keeping every reason to doubt it."""
    result["evidence"] = [*result.get("evidence", []), part.evidence]
    proposed = dict(part.identity)
    proposed["confidence"] = part.confidence

    value = result.get("value")
    if not isinstance(value, dict):
        value = {
            "line_id": line.get("line_id", ""), "observed": [], "candidates": [],
            "selected": None, "state": "unresolved", "explanation": "", "evidence_ids": [],
        }
    value["state"] = "resolved"
    value["selected"] = proposed
    value["candidates"] = [
        *[c for c in value.get("candidates", []) if not _same_identity(c, proposed)],
        dict(proposed),
    ]
    value["evidence_ids"] = [
        *[eid for eid in value.get("evidence_ids", []) if eid != part.evidence["evidence_id"]],
        page_record["evidence_id"], part.evidence["evidence_id"],
    ]
    value["explanation"] = "\n".join(filter(None, [
        value.get("explanation") or "",
        (f'Identity proposed from the product link: {url} names this part '
         f'"{part.listing_name}", and DigiKey matches that to {part.mpn} '
         f'({part.manufacturer}). {part.evidence["limitations"][0]} Confidence '
         f'{part.confidence:.2f}, so treat it as a proposal to verify, not a '
         f'confirmed identity.'),
    ]))
    result["value"] = value
    result["issues"].append({
        "kind": "uncertainty",
        "code": "vendor_name_match",
        "message": (
            f'The identity of this line is proposed, not confirmed: the product link '
            f'({url}) names "{part.listing_name}", and DigiKey matches that name to '
            f'{part.mpn} ({part.manufacturer}) at confidence {part.confidence:.2f}. '
            f'The lifecycle result below describes the proposed part, so verify the '
            f'match before relying on it.'
        ),
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
        "evidence_ids": [part.evidence["evidence_id"]],
    })
    return result


def _leave_unresolved(
    result: Outcome[IdentityResult], line: BomLine, page_record: Evidence,
    url: str, product_name: str | None, reason: str,
) -> Outcome[IdentityResult]:
    """Keep the line unresolved, having recorded what the page did say."""
    message = (
        f'The product link ({url}) names "{product_name}", but no manufacturer part '
        f'number could be established for it: {reason}.'
        if product_name else
        f"The product link ({url}) gave no product name, so no part number could be looked up."
    )
    value = result.get("value")
    if isinstance(value, dict):
        value["explanation"] = "\n".join(filter(None, [value.get("explanation") or "", message]))
        value["evidence_ids"] = [
            *value.get("evidence_ids", []), page_record["evidence_id"],
        ]
    result["issues"].append({
        "kind": "uncertainty",
        "code": "vendor_page_no_mpn",
        "message": message,
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
        "evidence_ids": [page_record["evidence_id"]],
    })
    return result


def _same_identity(left: object, right: PartIdentity) -> bool:
    return (
        isinstance(left, dict)
        and left.get("value") == right["value"]
        and left.get("namespace") == right["namespace"]
    )


def _vendor_page_evidence(found: VendorIdentity, page: Any) -> Evidence:
    """The page itself as a record: what it said, and where it was read from.

    The subject is kind "other" and carries the marketplace's own identifier,
    which is what makes the proposed match checkable by a person later. It is
    deliberately not a part number.
    """
    return {
        "evidence_id": f"ev_{uuid4().hex}",
        "subject": {
            "kind": "other",
            "value": found.vendor_identifier or found.host or page.url,
            "namespace": found.site,
        },
        "claim": (
            f"The vendor page names the product {found.product_name!r}."
            if found.product_name else "The vendor page named no product."
        ),
        "source_locator": page.final_url,
        "publisher": found.site or found.host or None,
        "retrieved_at": page.retrieved_at,
        "published_on": None,
        "effective_on": None,
        "limitations": [
            "A retail listing is not a manufacturer's record: its name is written "
            "for shoppers and is matched to a catalogue, not confirmed by it.",
            (f"The name was read from the page's {found.source_field}."
             if found.source_field else
             "The page published no product name in its metadata."),
        ],
    }


def _vendor_fetch_issue(exc: VendorFetchError, line: BomLine) -> Issue:
    return {
        "kind": "operational",
        "code": exc.code,
        "message": f"The product link was not read: {exc.message}",
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
    }


def _vendor_search_issue(code: str, message: str, line: BomLine) -> Issue:
    return {
        "kind": "operational",
        "code": code,
        "message": f"The name from the product link could not be searched for: {message}",
        "scope": f"line:{line['line_id']}",
        "source_location": line["source_location"],
    }


def _record_against_guard(guard: ServiceGuard, issue: Issue,
                          *, service: str | None = None) -> None:
    """Count one issue against whichever service it came from, if any."""
    guard.record(Outcome(status="failed", value=None, issues=[issue], evidence=[]),
                 service=service)


def _guarded_lifecycle(
    subject: PartIdentity, line: BomLine, guard: ServiceGuard, *, full: bool,
    step: Callable[[str], None] = lambda name: None,
) -> tuple[Outcome[LifecycleResult], Outcome[EvidenceResearchResult] | None]:
    """W3's lookup, research and assessment, each left out once its service is down.

    A full check reads change notices and may research; a light check does
    neither. Without DigiKey nothing is looked up (research is then None);
    with the change notices down a full check becomes a light one; research
    needs the model and DigiKey, which its source tool calls.
    """
    step("lifecycle")
    if guard.down(DIGIKEY):
        return Outcome(
            status="not_attempted", value=None,
            issues=[guard.skipped(DIGIKEY, line)], evidence=[],
        ), None
    notices_down = full and bool(guard.down(DIGIKEY_NOTICES))
    lookup = lookup_lifecycle(subject, include_notices=full and not notices_down)
    guard.record(lookup, lookup=True)
    step("research")
    down = guard.down(MODEL, DIGIKEY) if needs_research(lookup) else []
    research: Outcome[EvidenceResearchResult]
    if down:
        # "failed", not "not_attempted": research skipped on purpose would
        # let a complete lookup read as a complete assessment.
        research = Outcome(
            status="failed", value=None,
            issues=[guard.skipped(service, line) for service in down], evidence=[],
        )
    else:
        research = research_if_needed(subject, lookup)
        guard.record(research)
    lifecycle = assess_lifecycle(subject, lookup, research)
    if notices_down:
        lifecycle["issues"].append(guard.skipped(DIGIKEY_NOTICES, line))
    return lifecycle, research


def _guarded_find(
    request: AlternativeSearchRequest, finder: AlternativeFinder, guard: ServiceGuard,
    line: BomLine, *, withholds_nexar: bool, on_call: Callable[[], None],
) -> Outcome[AlternativeSearchResult]:
    """One Alternative Finder pass, not made once a service it needs is down.

    The first pass needs DigiKey (entry, crosses, parametric) and the model;
    the near-miss pass only the model. Nexar is optional to W4, so only the
    default finder, which can leave it out, is still called without it; an
    injected finder is opaque and keeps whatever sources it was given.
    """
    near_miss = bool(request.get("candidates") and request.get("checks"))
    down = guard.down(MODEL) if near_miss else guard.down(DIGIKEY, MODEL)
    if down:
        return Outcome(
            status="not_attempted", value=None,
            issues=[guard.skipped(service, line) for service in down], evidence=[],
        )
    withheld = guard.down(NEXAR) if withholds_nexar and not near_miss else []
    on_call()
    found = finder(request)
    guard.record(found)
    found["issues"].extend(guard.skipped(service, line) for service in withheld)
    return found


def _default_finder(guard: ServiceGuard) -> AlternativeFinder:
    """W4's own finder, with Nexar withheld once it is down in this run.

    W4 builds its sources from the environment on every call; this does the
    same through ``build_sources`` so that a stopped Nexar can be left out.
    DigiKey and the model are not withheld here: without either the adapter
    does not call the finder at all (see ``coordinate_bom``).
    """
    def find(request: AlternativeSearchRequest) -> Outcome[AlternativeSearchResult]:
        cache = W4Cache()
        try:
            sources, issues = build_sources(cache)
            if guard.down(NEXAR):
                sources.nexar = None
            found = invoke_alternative_finder(request, sources=sources, cache=cache)
        finally:
            cache.close()
        found["issues"] = issues + found["issues"]
        return found
    return find


def assemble_run(
    run_id: str, input_source: str,
    ingestion: Outcome[list[BomLine]], parts: list[PartResult],
    *, run_issues: list[Issue] | None = None,
) -> RunResult:
    """Keep all lines, sources, partial results and failures together.

    ``run_issues`` are run-level problems found while coordinating (a stopped
    service); any of them makes the run partial.
    """
    safe_ingestion: Outcome[list[BomLine]] = deepcopy(ingestion)
    safe_parts: list[PartResult] = deepcopy(parts)
    carried = _evidence_ids({"ingestion": safe_ingestion, "parts": safe_parts})
    dangling = _remove_dangling_references(
        {"ingestion": safe_ingestion, "parts": safe_parts}, carried
    )
    issues = list(safe_ingestion["issues"]) + deepcopy(run_issues or [])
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
        status=_run_status(
            safe_ingestion, safe_parts, assembly_problem=bool(dangling or run_issues),
        ),
        issues=issues,
    )
