"""Workstream 5: reporting alongside replacement checks.

Plain Python rendering only. No summarising-away: every part, every
candidate assessment (including failed/not_attempted ones) and every issue
carried in the RunResult must show up in the rendered text. See
docs/replacement-checks-reporting-contract.md for the agreed shape.
"""
import html as _html

from .contracts import Evidence, Issue, Outcome, PartResult, RunResult

SUPPORTED_FORMATS = ("html", "markdown")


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


def _identity_label(identity: object) -> str:
    if isinstance(identity, dict) and "value" in identity:
        return str(identity["value"])
    return str(identity)


def _describe_issue(issue: Issue) -> str:
    location = f" [{issue['source_location']}]" if issue.get("source_location") else ""
    return f"{issue['kind']}/{issue['code']} at {issue['scope']}{location}: {issue['message']}"


def _render_part_markdown(part: PartResult, index: int) -> list[str]:
    lines: list[str] = []
    src = part["line"]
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
    if any(issue.get("code") == "manufacturer_from_lookup" for issue in identity["issues"]):
        lines.append("- Identity source: manufacturer taken from DigiKey, not from your BOM")
    for issue in identity["issues"]:
        lines.append(f"  - {_describe_issue(issue)}")

    lifecycle = part["lifecycle"]
    if lifecycle["status"] == "complete" and lifecycle["value"]:
        lc = lifecycle["value"]
        lines.append(f"- Original part lifecycle: {lc['state']} — {lc['lifecycle_label'] or 'no label'} — {lc['risk_summary']}")
    else:
        lines.append(f"- Original part lifecycle: {lifecycle['status']}")
    for issue in lifecycle["issues"]:
        lines.append(f"  - {_describe_issue(issue)}")

    context = part["context"]
    lines.append(f"- Requirements ({context['scope']}): {', '.join(context['requirements']) or 'none declared'}")

    part_index = _index_evidence(part["evidence"])

    candidates_outcome = part["candidates"]
    candidate_by_id = {c["candidate_id"]: c for c in (candidates_outcome["value"] or [])}
    all_ids = sorted(set(candidate_by_id) | set(part["assessments"]))
    if not all_ids:
        lines.append(f"- Candidates: {candidates_outcome['status']}, none proposed.")
        for issue in candidates_outcome["issues"]:
            lines.append(f"  - {_describe_issue(issue)}")

    for candidate_id in all_ids:
        candidate = candidate_by_id.get(candidate_id)
        outcome = part["assessments"].get(candidate_id)
        lines.append(f"### Candidate {candidate_id}" + (f" — {_identity_label(candidate['proposed'])}" if candidate else ""))
        if candidate:
            lines.append(f"- Reason: {candidate['reason']}")
        if outcome is None:
            lines.append("- No assessment outcome was recorded for this candidate.")
            continue
        lines.append(f"- Assessment status: {outcome['status']}")
        for issue in outcome["issues"]:
            lines.append(f"  - {_describe_issue(issue)}")
        assessment = outcome["value"]
        if assessment is None:
            continue
        lines.append(f"- Technical: {assessment['technical_status']} · Availability: {assessment['availability_status']}")
        cand_evidence = _index_evidence(part["evidence"], candidate["specifications"] if candidate else [], outcome["evidence"])
        for label, entries in (
            ("Passed", assessment["checks_passed"]),
            ("Failed", assessment["checks_failed"]),
            ("Unknown", assessment["checks_unknown"]),
        ):
            if entries:
                lines.append(f"  - {label}: " + "; ".join(entries))
        if assessment["missing_information"]:
            lines.append(f"  - Missing information: {', '.join(assessment['missing_information'])}")
        if assessment["limitations"]:
            lines.append(f"  - Limitations: {', '.join(assessment['limitations'])}")
        lines.append(f"  - {assessment['explanation']}")
        lifecycle_outcome = assessment["lifecycle"]
        if lifecycle_outcome["status"] == "complete" and lifecycle_outcome["value"]:
            lc = lifecycle_outcome["value"]
            lines.append(f"  - Candidate lifecycle: {lc['state']} — {lc['lifecycle_label'] or 'no label'} — {lc['risk_summary']}")
        else:
            lines.append(f"  - Candidate lifecycle: {lifecycle_outcome['status']}")
        if assessment["evidence_ids"]:
            refs = [_describe_evidence(cand_evidence.get(eid) or part_index.get(eid), eid) for eid in assessment["evidence_ids"]]
            lines.append(f"  - Sources: {'; '.join(refs)}")

    return lines


def _render_markdown(run: RunResult) -> str:
    lines = [f"# Report for run {run['run_id']}", f"Input: {run['input_source']} — status: {run['status']}", ""]
    if run["issues"]:
        lines.append("## Run-level issues")
        for issue in run["issues"]:
            lines.append(f"- {_describe_issue(issue)}")
        lines.append("")
    if not run["parts"]:
        lines.append("_No parts were carried into this run._")
    for index, part in enumerate(run["parts"], start=1):
        lines.extend(_render_part_markdown(part, index))
        lines.append("")
    return "\n".join(lines)


def _render_html(run: RunResult) -> str:
    body = _render_markdown(run)
    escaped_lines = []
    for line in body.split("\n"):
        if line.startswith("## "):
            escaped_lines.append(f"<h2>{_html.escape(line[3:])}</h2>")
        elif line.startswith("### "):
            escaped_lines.append(f"<h3>{_html.escape(line[4:])}</h3>")
        elif line.startswith("# "):
            escaped_lines.append(f"<h1>{_html.escape(line[2:])}</h1>")
        elif line.strip().startswith("- "):
            escaped_lines.append(f"<p>{_html.escape(line)}</p>")
        elif line.strip():
            escaped_lines.append(f"<p>{_html.escape(line)}</p>")
    return "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>BOM report</title></head><body>" + "\n".join(escaped_lines) + "</body></html>"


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
