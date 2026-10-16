"""Workstream 5: reporting alongside replacement checks.

Plain Python rendering only. No summarising-away: every part, every
candidate assessment (including failed/not_attempted ones) and every issue
carried in the RunResult must show up in the rendered text. See
docs/replacement-checks-reporting-contract.md for the agreed shape.
"""
import html as _html
import re

from .assessment import NOT_CHECKED, REQUIREMENTS, went_through_no_check
from .contracts import (
    Evidence, Issue, LifecycleResult, Outcome, PartResult, PcnClassification, RunResult,
)

SUPPORTED_FORMATS = ("html", "markdown")
# Report order, most concerning first. Unknown sits above Medium: nothing rules
# out a problem. A part with no lifecycle result ranks just below Unknown.
_RISK_PRIORITY = {"Low": 0, "Medium": 1, "Unknown": 2, "High": 3}
_RISK_LEGEND = (
    "Parts are sorted by risk level (High, Unknown, not assessed, Medium, Low). "
    "Python sets each level from the evidence listed under it. Evidence marked "
    "AI-sourced was found or classified by the Evidence Researcher (a language model)."
)
_PCN_WORDS = {
    "end_of_life": "end of life",
    "design_or_part_change": "design or part change",
    "unclear": "unclear",
}
# Issue codes the adapter (integration.py) sets for the alternatives stage (#20),
# and W3's marker for a light lifecycle check.
_UNKNOWN_RISK_FLAG = "alternatives_flagged_unknown_risk"
_NEAR_MISS = "alternatives_near_miss"
_PCN_SKIPPED = "digikey_pcn_skipped"
_UNCLEAR_REASONS = {
    "eol_signal": "Python found an end-of-life word the model did not confirm",
    "quote_unverified": "the model's quote could not be found in the notice",
    "model_unclear": "the model could not decide",
}


def _index_evidence(*groups: list[Evidence]) -> dict[str, Evidence]:
    index: dict[str, Evidence] = {}
    for group in groups:
        for record in group:
            index[record["evidence_id"]] = record
    return index


def _describe_evidence(record: Evidence | None, evidence_id: str) -> str:
    if record is None:
        return f"{evidence_id} (unresolved)"
    publisher = record["publisher"] or "unknown publisher"
    dated = record["published_on"] or record["retrieved_at"]
    return f"{publisher}, {record['source_locator']} ({dated})"


def _describe_risk_evidence(record: Evidence | None, evidence_id: str) -> str:
    """Keep the risk claim next to a link so readers can audit the decision."""
    if record is None:
        return f"{evidence_id} (unresolved)"
    publisher = record["publisher"] or "unknown publisher"
    dated = record["published_on"] or record["retrieved_at"]
    text = (
        f"[{evidence_id}]({record['source_locator']}) — {record['claim']} "
        f"({publisher}, {dated})"
    )
    if record["limitations"]:
        text += " Limitations: " + "; ".join(record["limitations"])
    return text


def _describe_classification(notice: PcnClassification) -> str:
    """The model's category for a change notice, with the quote Python verified."""
    text = f"AI classification: {_PCN_WORDS.get(notice['category'], notice['category'])} — "
    text += f'quote: "{notice["quote"]}"' if notice["quote"] else "no verified quote"
    reason = notice.get("reason")
    if reason:
        text += f" ({_UNCLEAR_REASONS.get(reason, reason)})"
    return text


def _render_risk_markdown(lc: LifecycleResult, evidence: dict[str, Evidence]) -> list[str]:
    """The risk level, why Python gave it, and each record that set it."""
    lines = [
        f"- Risk level: {lc['risk_level']} — {lc['risk_summary']}",
        f"  - Why this level: {lc['explanation']}",
    ]
    if not lc["evidence_ids"]:
        return lines
    ai_ids = set(lc.get("ai_evidence_ids", []))
    notices = {n["evidence_id"]: n for n in lc.get("pcn_classifications", [])}
    lines.append("  - Evidence that set it:")
    for evidence_id in lc["evidence_ids"]:
        text = _describe_risk_evidence(evidence.get(evidence_id), evidence_id)
        if evidence_id in ai_ids:
            text += " — AI-sourced: found by the Evidence Researcher"
        lines.append("    - " + text)
        if evidence_id in notices:
            lines.append("      - " + _describe_classification(notices[evidence_id]))
    return lines


def _identity_label(identity: object) -> str:
    if isinstance(identity, dict) and "value" in identity:
        return str(identity["value"])
    return str(identity)


def _describe_issue(issue: Issue) -> str:
    location = f" [{issue['source_location']}]" if issue.get("source_location") else ""
    return f"{issue['kind']}/{issue['code']} at {issue['scope']}{location}: {issue['message']}"


def _risk_level(part: PartResult) -> str | None:
    """The part's risk level, or None when no lifecycle result was reached."""
    lifecycle = part["lifecycle"]
    value = lifecycle["value"]
    if lifecycle["status"] in {"complete", "partial"} and value:
        return value["risk_level"]
    return None


def _risk_priority(part: PartResult) -> tuple[int, int]:
    """Put confirmed danger first and unresolved risk ahead of reassurance."""
    level = _risk_level(part)
    if level is None:
        return _RISK_PRIORITY["Unknown"], 0
    return _RISK_PRIORITY.get(level, _RISK_PRIORITY["Unknown"]), 1


def _check_depth(lifecycle: Outcome[LifecycleResult]) -> str:
    """Which lifecycle check a candidate got: full (change notices read) or light."""
    if any(issue["code"] == _PCN_SKIPPED for issue in lifecycle["issues"]):
        return "light check: change notices not checked"
    return "full check"


def _render_part_markdown(part: PartResult, index: int) -> list[str]:
    lines: list[str] = []
    src = part["line"]
    part_index = _index_evidence(part["evidence"], part["lifecycle"]["evidence"])
    lines.append(f"## Part {index}: {src['source_file']} — {src['source_location']} (line {src['line_id']})")

    identity = part["identity"]
    if identity["status"] == "complete" and identity["value"]:
        sel = identity["value"]["selected"]
        lines.append(f"- Identity: {identity['value']['state']}" + (f" — selected {sel['value']} ({sel['namespace']})" if sel else ""))
    else:
        lines.append(f"- Identity: {identity['status']}")
    choices = identity["value"]["candidates"] if identity["value"] and identity["value"]["state"] == "ambiguous" else []
    if len(choices) > 1:
        lines.append("- Identity choices: " + "; ".join(
            c["value"] + (f" ({c['namespace']})" if c["namespace"] else "") for c in choices))
    # Substitutes the BOM itself approves; shown without a verdict because none was assessed.
    alternates = identity["value"].get("approved_alternates", []) if identity["value"] else []
    if alternates:
        lines.append("- Approved alternates in BOM: " + ", ".join(
            a["value"] + (f" ({a['namespace']})" if a["namespace"] else "") for a in alternates)
            + " — listed by the BOM, not assessed")
    if any(issue.get("code") == "manufacturer_from_lookup" for issue in identity["issues"]):
        lines.append("- Identity source: manufacturer taken from DigiKey, not from your BOM")
    for issue in identity["issues"]:
        lines.append(f"  - {_describe_issue(issue)}")

    lifecycle = part["lifecycle"]
    lc = lifecycle["value"] if _risk_level(part) else None
    if lc:
        qualifier = "" if lifecycle["status"] == "complete" else f" ({lifecycle['status']})"
        lines.append(f"- Original part lifecycle{qualifier}: {lc['state']} — {lc['lifecycle_label'] or 'no label'}")
        lines.extend(_render_risk_markdown(lc, part_index))
    else:
        lines.append(f"- Original part lifecycle: {lifecycle['status']}")
        lines.append(f"- Risk level: not assessed (lifecycle {lifecycle['status']})")
    for issue in lifecycle["issues"]:
        lines.append(f"  - {_describe_issue(issue)}")

    context = part["context"]
    requirements = [
        REQUIREMENTS[r] if r in REQUIREMENTS else f"{r} ({NOT_CHECKED})" for r in context["requirements"]
    ]
    lines.append(f"- Requirements ({context['scope']}): {', '.join(requirements) or 'none declared'}")

    candidates_outcome = part["candidates"]
    candidate_by_id = {c["candidate_id"]: c for c in (candidates_outcome["value"] or [])}
    # Keep the Alternative Finder's ranking: the first candidate got the full check.
    all_ids = list(candidate_by_id) + sorted(set(part["assessments"]) - set(candidate_by_id))
    candidate_scopes = {f"candidate:{candidate_id}" for candidate_id in all_ids}
    part_issues = [i for i in candidates_outcome["issues"] if i["scope"] not in candidate_scopes]
    if any(issue["code"] == _UNKNOWN_RISK_FLAG for issue in part_issues):
        lines.append("- Flag: risk level Unknown — no alternatives were searched; check this part by hand.")
    if all_ids:
        lines.append(f"- Candidates: {candidates_outcome['status']}, {len(all_ids)} proposed.")
    else:
        lines.append(f"- Candidates: {candidates_outcome['status']}, none proposed.")
    for issue in part_issues:
        lines.append(f"  - {_describe_issue(issue)}")

    for candidate_id in all_ids:
        candidate = candidate_by_id.get(candidate_id)
        outcome = part["assessments"].get(candidate_id)
        lines.append(f"### Candidate {candidate_id}" + (f" — {_identity_label(candidate['proposed'])}" if candidate else ""))
        if candidate:
            lines.append(f"- Reason: {candidate['reason']}")
        for issue in candidates_outcome["issues"]:
            if issue["scope"] != f"candidate:{candidate_id}":
                continue
            if issue["code"] == _NEAR_MISS:
                lines.append(f"- Near miss: {issue['message']}")
            else:
                lines.append(f"  - {_describe_issue(issue)}")
        if outcome is None:
            lines.append("- No assessment outcome was recorded for this candidate.")
            continue
        lines.append(f"- Assessment status: {outcome['status']}")
        for issue in outcome["issues"]:
            lines.append(f"  - {_describe_issue(issue)}")
        assessment = outcome["value"]
        if assessment is None:
            continue
        # An Unchecked Candidate went through no check: "undetermined" would read as a verdict.
        technical = (
            "not checked" if went_through_no_check(assessment) else assessment["technical_status"]
        )
        lines.append(f"- Technical: {technical} · Availability: {assessment['availability_status']}")
        cand_evidence = _index_evidence(part["evidence"], candidate["specifications"] if candidate else [], outcome["evidence"])
        for label, entries in (
            ("Passed", assessment["checks_passed"]),
            ("Failed", assessment["checks_failed"]),
            ("Unknown", assessment["checks_unknown"]),
        ):
            if entries:
                lines.append(f"  - {label}: " + "; ".join(entries))
        # Each note already says "not checked automatically" (#21); absent before #21.
        for note in assessment.get("checks_not_run", []):
            lines.append(f"  - {note}")
        if assessment["missing_information"]:
            lines.append(f"  - Missing information: {', '.join(assessment['missing_information'])}")
        if assessment["limitations"]:
            lines.append(f"  - Limitations: {', '.join(assessment['limitations'])}")
        lines.append(f"  - {assessment['explanation']}")
        lifecycle_outcome = assessment["lifecycle"]
        depth = _check_depth(lifecycle_outcome)
        if lifecycle_outcome["status"] in {"complete", "partial"} and lifecycle_outcome["value"]:
            lc = lifecycle_outcome["value"]
            lines.append(f"  - Candidate lifecycle ({depth}, {lifecycle_outcome['status']}): {lc['state']} — {lc['lifecycle_label'] or 'no label'} — {lc['risk_summary']}")
        else:
            lines.append(f"  - Candidate lifecycle ({depth}): {lifecycle_outcome['status']}")
        for issue in lifecycle_outcome["issues"]:
            lines.append(f"    - {_describe_issue(issue)}")
        if assessment["evidence_ids"]:
            refs = [_describe_evidence(cand_evidence.get(eid) or part_index.get(eid), eid) for eid in assessment["evidence_ids"]]
            lines.append(f"  - Sources: {'; '.join(refs)}")

    return lines


def _render_markdown(run: RunResult) -> str:
    lines = [
        f"# Report for run {run['run_id']}", f"Input: {run['input_source']} — status: {run['status']}",
        _RISK_LEGEND, "",
    ]
    if run["issues"]:
        lines.append("## Run-level issues")
        for issue in run["issues"]:
            lines.append(f"- {_describe_issue(issue)}")
        lines.append("")
    if not run["parts"]:
        lines.append("_No parts were carried into this run._")
    parts = sorted(run["parts"], key=_risk_priority, reverse=True)
    for index, part in enumerate(parts, start=1):
        lines.extend(_render_part_markdown(part, index))
        lines.append("")
    return "\n".join(lines)


# Risk colours: red for High, amber for Unknown and unassessed, yellow for
# Medium, green for Low. The level is also written out, so colour is never the only cue.
_HTML_STYLE = """<style>
.risk { border-left: 6px solid; padding: 2px 8px; color: #1f2328; }
.risk-high { border-color: #b42318; background: #fde8e7; }
.risk-unknown, .risk-none { border-color: #b54708; background: #fdf0e1; }
.risk-medium { border-color: #a58a00; background: #fdf7d8; }
.risk-low { border-color: #1a7f37; background: #e6f4ea; }
.ai { font-weight: bold; }
</style>"""
_RISK_LINE = re.compile(r"^- Risk level: (High|Medium|Low|Unknown|not assessed)\b")
# A Markdown link to an http(s) locator, matched after HTML escaping.
_LINK = re.compile(r"\[([^\]\s]+)\]\((https?://[^)\s\"]+)\)")


def _html_line(line: str) -> str:
    """Escape one Markdown line, then restore safe links and the AI marker."""
    text = _LINK.sub(r'<a href="\2">\1</a>', _html.escape(line))
    for marker in ("AI-sourced", "AI classification"):
        text = text.replace(marker, f'<span class="ai">{marker}</span>')
    return text


def _render_html(run: RunResult) -> str:
    body = _render_markdown(run)
    escaped_lines = []
    for line in body.split("\n"):
        risk = _RISK_LINE.match(line)
        if line.startswith("## "):
            escaped_lines.append(f"<h2>{_html.escape(line[3:])}</h2>")
        elif line.startswith("### "):
            escaped_lines.append(f"<h3>{_html.escape(line[4:])}</h3>")
        elif line.startswith("# "):
            escaped_lines.append(f"<h1>{_html.escape(line[2:])}</h1>")
        elif risk:
            level = "none" if risk.group(1) == "not assessed" else risk.group(1).lower()
            escaped_lines.append(f'<p class="risk risk-{level}">{_html_line(line)}</p>')
        elif line.strip():
            escaped_lines.append(f"<p>{_html_line(line)}</p>")
    return "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>BOM report</title>" + _HTML_STYLE + "</head><body>" + "\n".join(escaped_lines) + "</body></html>"


def render_report(run: RunResult, format_name: str) -> Outcome[str | bytes]:
    """Python builds a report in the format the team selects on Day 1."""
    if format_name not in SUPPORTED_FORMATS:
        return Outcome(
            status="unsupported", value=None,
            issues=[Issue(
                kind="unsupported", code="format-unsupported",
                message=f"format '{format_name}' is not supported; supported: {', '.join(SUPPORTED_FORMATS)}",
                scope=f"run:{run.get('run_id', 'unknown')}",
            )],
            evidence=[],
        )
    try:
        rendered = _render_html(run) if format_name == "html" else _render_markdown(run)
    except Exception as exc:
        return Outcome(
            status="failed", value=None,
            issues=[Issue(
                kind="operational", code="render-error", message=str(exc),
                scope=f"run:{run.get('run_id', 'unknown')}",
            )],
            evidence=[],
        )
    return Outcome(status="complete", value=rendered, issues=[], evidence=[])
