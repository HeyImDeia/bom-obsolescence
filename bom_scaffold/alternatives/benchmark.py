"""The Alternative Finder benchmark: the recorded part set through the finder, offline.

Benchmark and test support; nothing in production imports this module. Every source
and the model are the replay of `recording`, so no network call is possible. Each
recorded part runs under every requirement scenario and with every model variant:

- `none`    no model; Python templates only, so no successor or parametric search.
- `qwen`    the recorded Qwen answers.
- `oracle`  the oracle (`oracle.py`): the original's own published values as filters,
            every part number in the notice text as successors.

A loss with Qwen that disappears with the oracle points at the model; a loss that
stays points at the data or at option pruning. The finder's structured stage
records give the per-stage counts, and the candidates the integration would check
(the first three) go through the replacement checks (`check_candidate`) as the last
stage. `scripts/alternatives/benchmark.py` writes the results and the report.

A request the recording does not hold is a recording gap: the row says so and is
never counted as a stage that answered with nothing.

The funnel, in order, with the candidates still standing after each step:

- `sources`          every candidate any source returned (or the verified successors)
- `merge`            after duplicates are merged and the original is removed
- `cap`              after the finder's cap (8)
- `integration_cap`  the candidates the integration checks (at most 3)
- `passed`           checked candidates whose outcome is `passed`

Each checked candidate has one of three `outcomes`, counted per row and in the totals:

- `passed`     it passed every check it went through, and went through at least one.
               When some checks had no data it is still passed, and `partly_checked`
               says so: the product, which wants every requirement met, would not
               show it (`product_passed`).
- `failed`     it failed at least one check.
- `unchecked`  it went through no check, for want of requirements or of published
               data (an Unchecked Candidate). It has neither passed nor failed, so it
               is never counted as a failure.

Availability and the candidate's own lifecycle are not checks: they never decide
the outcome. A check that could not run at all (`check_candidate` failed) leaves the
candidate unchecked, with `check_status` saying so and `check_errors` counting it.

"Lost at" names the first funnel step that reached zero, with two finer words:
`entry` when the identity was refused, and `unchecked` instead of `passed` when no
checked candidate failed a check either.

Given the answer key (`labels.json`), each row is also scored against it
(`scoring.py`): the grades of what the finder returned, precision, recall per label
tier, and the checks' outcomes against the grades.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from typing import Any

from ..assessment import check_candidate
from ..contracts import Outcome
from ..integration import _MAX_CANDIDATES, _candidate_passed, _kept_evidence, _merge_evidence
from . import stages as stage
from .cache import W4Cache
from .discovery import now_iso
from .finder import Sources, invoke_alternative_finder
from .oracle import NAME as ORACLE
from .recording import (
    SCENARIOS, FinderRecording, NotRecorded, PartChoice, finder_request,
)
from .scoring import labelled_totals, render_labelled, score_row
from .stages import StageRecord


VERSION = 4
FUNNEL = ("sources", "merge", "cap", "integration_cap", "passed")
GAP = "recording gap"
PASSED = "passed"
FAILED = "failed"
UNCHECKED = "unchecked"
OUTCOMES = (PASSED, FAILED, UNCHECKED)
HEADLINE_SCENARIO = "all"
HEADLINE_MODEL = "qwen"
ROLES = ("at_risk", "control")
_SOURCE_STAGES = (stage.SUBSTITUTIONS, stage.NEXAR, stage.PARAMETRIC)
# Candidate lifecycles are not recorded, so the checks run without one; only the
# checks decide whether a candidate passed.
_NO_LIFECYCLE: Outcome[Any] = {"status": "not_attempted", "value": None, "issues": [], "evidence": []}

ModelFor = Callable[[FinderRecording, PartChoice], Any]


def no_model(recording: FinderRecording, choice: PartChoice) -> Any:
    """Python only."""
    return None


def recorded_model(recording: FinderRecording, choice: PartChoice) -> Any:
    """The recorded Qwen answers for one part."""
    return recording.replay_model(choice.subject)


def oracle_model(recording: FinderRecording, choice: PartChoice) -> Any:
    """The oracle, built from the part's recorded ProductDetails and notices."""
    return recording.oracle(choice.subject)


VARIANTS: dict[str, ModelFor] = {"none": no_model, "qwen": recorded_model, ORACLE: oracle_model}


def run_benchmark(
    recording: FinderRecording,
    parts: Sequence[PartChoice],
    *,
    variants: Mapping[str, ModelFor] = VARIANTS,
    labels: Mapping[str, Any] | None = None,
    now: Callable[[], str] = now_iso,
) -> dict[str, Any]:
    """Every recorded part under every scenario and model variant.

    Gives the rows, source health, totals per scenario, model and role, and the
    headline (the Qwen variant when it ran, otherwise the first one). With
    ``labels`` (the answer key), every row is also scored against it.
    """
    recorded = [part for part in parts if recording.has_part(part.subject)]
    rows = [
        run_part(
            recording, part, scenario, requirements,
            model=model_for(recording, part), model_name=name,
        )
        for name, model_for in variants.items()
        for part in recorded
        for scenario, requirements in SCENARIOS.items()
    ]
    models = list(variants)
    headline_model = HEADLINE_MODEL if HEADLINE_MODEL in models else models[0]
    if labels is not None:
        for row in rows:
            row["labelled"] = score_row(row, labels["parts"].get(row["part"]))
    return {
        "version": VERSION,
        "generated_at": now(),
        "models": models,
        "parts": len(parts),
        "not_recorded": [part.subject["value"] for part in parts if part not in recorded],
        "rows": rows,
        "health": [_health(recording, part) for part in recorded],
        "totals": _totals(rows, models),
        "headline": _headline(rows, headline_model),
        "labelled": _labelled(rows, models, headline_model) if labels is not None else None,
    }


def _labelled(rows: Sequence[Mapping[str, Any]], models: Sequence[str], headline_model: str) -> dict[str, Any]:
    """Scores against the answer key: per scenario, model and role, per category for
    the headline scenario and model, and the headline itself (at-risk parts)."""
    def of(scenario: str, model: str) -> list[Mapping[str, Any]]:
        return [row for row in rows if row["scenario"] == scenario and row["model"] == model]

    headline_rows = of(HEADLINE_SCENARIO, headline_model)
    at_risk = labelled_totals(headline_rows, "role").get("at_risk")
    return {
        "totals": {
            scenario: {model: labelled_totals(of(scenario, model), "role") for model in models}
            for scenario in SCENARIOS
        },
        "by_category": labelled_totals(
            [row for row in headline_rows if row["role"] == "at_risk"], "category"
        ),
        "headline": {
            "scenario": HEADLINE_SCENARIO,
            "model": headline_model,
            "parts": at_risk["parts"] if at_risk else 0,
            "with_a_replacement_in_pool": at_risk["with_a_replacement_in_pool"] if at_risk else 0,
            "hits": at_risk["integration_cap"]["hits"] if at_risk else 0,
        },
        "headline_verdicts": at_risk["verdicts"] if at_risk else {},
    }


def run_part(
    recording: FinderRecording,
    choice: PartChoice,
    scenario: str,
    requirements: Sequence[str],
    *,
    model: Any,
    model_name: str = "qwen",
) -> dict[str, Any]:
    """One part under one scenario, as the integration would search and check it."""
    lifecycle_source, lifecycle = recording.lifecycle(choice.subject)
    request = finder_request(choice.subject, lifecycle, requirements)
    records: list[StageRecord] = []
    gap = None
    outcome = None
    cache = W4Cache(":memory:")
    try:
        outcome = invoke_alternative_finder(
            request,
            sources=Sources(
                cache=cache,
                digikey=recording.replay_digikey(choice.subject),  # type: ignore[arg-type]
                nexar=recording.replay_nexar(choice.subject),  # type: ignore[arg-type]
            ),
            model=model,
            cache=cache,
            stages=records,
        )
    except NotRecorded as exc:
        gap = str(exc)
    finally:
        cache.close()

    checked = _check(request, lifecycle, outcome) if outcome is not None else []
    funnel = _funnel(records, checked) if gap is None else {name: None for name in FUNNEL}
    outcomes = _outcome_counts(checked) if gap is None else {name: None for name in OUTCOMES}
    return {
        "part": choice.subject["value"],
        "manufacturer": choice.subject.get("namespace"),
        "model": model_name,
        "role": choice.role,
        "category": choice.category,
        "scenario": scenario,
        "requirements": list(requirements),
        "lifecycle": {
            "source": lifecycle_source,
            "status": lifecycle.get("status"),
            "risk_level": (lifecycle.get("value") or {}).get("risk_level"),
        },
        "status": outcome["status"] if outcome is not None else None,
        "stages": [asdict(record) for record in records],
        "funnel": funnel,
        "outcomes": outcomes,
        "lost_at": GAP if gap is not None else _lost_at(records, funnel, checked),
        "gap": gap,
        # Every candidate the finder returned, in its order (at most its cap).
        "found": [c["proposed"]["value"] for c in (outcome["value"] or {}).get("candidates") or []]
        if outcome is not None else [],
        "candidates": checked,
    }


def _check(
    request: Mapping[str, Any], lifecycle: Outcome[Any], outcome: Outcome[Any]
) -> list[dict[str, Any]]:
    """The first three candidates through the checks, the way `_search_alternatives` does."""
    value = outcome["value"]
    found = list(value["candidates"]) if value else []
    candidates = found[:_MAX_CANDIDATES]
    evidence = _kept_evidence(outcome["evidence"], candidates, found)
    checked = []
    for candidate in candidates:
        assessment = check_candidate(
            candidate,
            request["context"],
            _merge_evidence(lifecycle["evidence"], evidence),
            _NO_LIFECYCLE,
        )
        result: Mapping[str, Any] = assessment["value"] or {}
        checked.append({
            "mpn": candidate["proposed"]["value"],
            "manufacturer": candidate["proposed"].get("namespace"),
            "technical_status": result.get("technical_status"),
            "availability_status": result.get("availability_status"),
            "outcome": _outcome(result),
            "check_status": assessment["status"],
            "partly_checked": bool(result.get("checks_passed") and result.get("checks_unknown")),
            "product_passed": _candidate_passed(assessment),
            "checks_passed": list(result.get("checks_passed") or []),
            "checks_failed": list(result.get("checks_failed") or []),
            "checks_unknown": list(result.get("checks_unknown") or []),
        })
    return checked


def _outcome(result: Mapping[str, Any]) -> str:
    if result.get("checks_failed"):
        return FAILED
    return PASSED if result.get("checks_passed") else UNCHECKED


def _outcome_counts(checked: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        name: sum(1 for candidate in checked if candidate["outcome"] == name) for name in OUTCOMES
    }


def _funnel(records: Sequence[StageRecord], checked: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    by_stage = {record.stage: record for record in records}
    successors = by_stage.get(stage.SUCCESSORS)
    if successors is not None and successors.status == stage.OK:
        # A verified successor is the only candidate; the cascade stops there.
        found = merged = capped = successors.count_out or 0
    else:
        found = sum(
            by_stage[name].count_out or 0 for name in _SOURCE_STAGES if name in by_stage
        )
        merged = _count(by_stage.get(stage.MERGE))
        capped = _count(by_stage.get(stage.CAP))
    return {
        "sources": found,
        "merge": merged,
        "cap": capped,
        "integration_cap": len(checked),
        "passed": _outcome_counts(checked)[PASSED],
    }


def _count(record: StageRecord | None) -> int:
    return (record.count_out or 0) if record is not None else 0


def _lost_at(
    records: Sequence[StageRecord],
    funnel: Mapping[str, int | None],
    checked: Sequence[Mapping[str, Any]],
) -> str | None:
    entry = next((record for record in records if record.stage == stage.ENTRY), None)
    if entry is None or entry.status != stage.OK:
        return "entry"
    lost = next((name for name in FUNNEL if not funnel[name]), None)
    if lost == "passed" and not any(candidate["outcome"] == FAILED for candidate in checked):
        return UNCHECKED
    return lost


def _health(recording: FinderRecording, choice: PartChoice) -> dict[str, Any]:
    part = recording.part(choice.subject)
    return {
        "part": choice.subject["value"],
        **part["health"],
        "lifecycle_source": part["lifecycle"]["source"],
        "recorded_at": part["recorded_at"],
    }


def _with_passed(rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for row in rows if (row["funnel"]["passed"] or 0) > 0)


def _totals(
    rows: Sequence[Mapping[str, Any]], models: Sequence[str]
) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    """Per scenario, model and role: parts, parts still holding candidates after
    each funnel step and how many candidates that is, gaps and losses."""
    totals: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for scenario in SCENARIOS:
        totals[scenario] = {}
        for model in models:
            totals[scenario][model] = {}
            for role in ROLES:
                group = [
                    row for row in rows
                    if row["scenario"] == scenario and row["model"] == model and row["role"] == role
                ]
                totals[scenario][model][role] = {
                    "parts": len(group),
                    "with_candidates": sum(1 for row in group if (row["funnel"]["cap"] or 0) > 0),
                    "with_passed": _with_passed(group),
                    "parts_after": {
                        name: sum(1 for row in group if (row["funnel"][name] or 0) > 0)
                        for name in FUNNEL
                    },
                    "candidates_after": {
                        name: sum(row["funnel"][name] or 0 for row in group) for name in FUNNEL
                    },
                    "outcomes": {
                        name: sum(row["outcomes"][name] or 0 for row in group) for name in OUTCOMES
                    },
                    "partly_checked": _count_candidates(group, "partly_checked"),
                    "check_errors": sum(
                        1 for row in group for candidate in row["candidates"]
                        if candidate["check_status"] == "failed"
                    ),
                    "gaps": sum(1 for row in group if row["gap"] is not None),
                    "lost_at": dict(sorted(Counter(
                        row["lost_at"] for row in group if row["lost_at"] is not None
                    ).items())),
                }
    return totals


def _headline(rows: Sequence[Mapping[str, Any]], model_name: str) -> dict[str, Any]:
    group = [
        row for row in rows
        if row["scenario"] == HEADLINE_SCENARIO and row["model"] == model_name
        and row["role"] == "at_risk"
    ]
    return {
        "scenario": HEADLINE_SCENARIO,
        "model": model_name,
        "passed": _with_passed(group),
        # What the product would show: every requirement met, not unavailable.
        "product_passed": sum(
            1 for row in group if any(candidate["product_passed"] for candidate in row["candidates"])
        ),
        "parts": len(group),
    }


def _count_candidates(rows: Sequence[Mapping[str, Any]], flag: str) -> int:
    return sum(1 for row in rows for candidate in row["candidates"] if candidate[flag])


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------


_COLUMNS = (
    ("Successors", stage.SUCCESSORS), ("Substitutions", stage.SUBSTITUTIONS),
    ("Nexar", stage.NEXAR), ("Parametric", stage.PARAMETRIC),
)


def render_report(results: Mapping[str, Any]) -> str:
    """The Markdown report: headline, the variants compared, lost at by model, a
    funnel table per scenario and model, and source health."""
    headline = results["headline"]
    models = results["models"]
    lines = [
        "# Alternative Finder benchmark",
        "",
        f"Generated {results['generated_at']}; models: {', '.join(models)}; "
        f"{len(results['health'])} of {results['parts']} parts recorded.",
        "",
        f"**Headline:** {headline['passed']} of {headline['parts']} at-risk parts have at least "
        f"one candidate that passed its checks (scenario `{headline['scenario']}`, "
        f"model {headline['model']}). The product, which wants every requirement met, "
        f"would show one for {headline['product_passed']} of them.",
        "",
        "## Variants compared",
        "",
        "Each step: parts still holding a candidate after it (candidates in all).",
    ]
    for scenario, by_model in results["totals"].items():
        lines += [
            "",
            f"### Scenario `{scenario}`",
            "",
            "| Model | Role | Parts | Sources | Merge | Cap | Checked | Passed | Failed | Unchecked "
            "| Partly checked | Gaps | Lost at |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for model, roles in by_model.items():
            for role, total in roles.items():
                steps = " | ".join(
                    f"{total['parts_after'][name]} ({total['candidates_after'][name]})"
                    for name in FUNNEL
                )
                lost = ", ".join(f"{name} {count}" for name, count in total["lost_at"].items()) or "-"
                outcomes = total["outcomes"]
                lines.append(
                    f"| {model} | {role} | {total['parts']} | {steps} | {outcomes['failed']} | "
                    f"{outcomes['unchecked']} | {total['partly_checked']} | {total['gaps']} | {lost} |"
                )
    lines += render_labelled(results)
    lines += _lost_at_table(results["rows"], models)
    for scenario in SCENARIOS:
        for model in models:
            lines += _funnel_table(results["rows"], scenario, model)
    lines += _health_table(results["health"])
    if results["not_recorded"]:
        lines += ["", "## Not recorded", "", ", ".join(results["not_recorded"])]
    gaps = [row for row in results["rows"] if row["gap"]]
    if gaps:
        lines += ["", "## Recording gaps", ""]
        lines += [
            f"- {row['part']} ({row['scenario']}, {row['model']}): {row['gap']}" for row in gaps
        ]
    return "\n".join(lines) + "\n"


def _lost_at_table(rows: Sequence[Mapping[str, Any]], models: Sequence[str]) -> list[str]:
    """Each part and scenario with every variant's "lost at" side by side."""
    lost: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        lost.setdefault((row["part"], row["scenario"]), {})[row["model"]] = row["lost_at"] or "-"
    return [
        "",
        "## Lost at, by model",
        "",
        "| Part | Scenario | " + " | ".join(models) + " |",
        "|---|---|" + "---|" * len(models),
        *(
            f"| {part} | {scenario} | " + " | ".join(by_model.get(m, "-") for m in models) + " |"
            for (part, scenario), by_model in lost.items()
        ),
    ]


def _funnel_table(rows: Sequence[Mapping[str, Any]], scenario: str, model: str) -> list[str]:
    lines = [
        "",
        f"## Funnel: scenario `{scenario}`, model {model}",
        "",
        "| Part | Role | Risk | " + " | ".join(name for name, _ in _COLUMNS)
        + " | Merge | Cap | Checked | Passed | Failed | Unchecked | Lost at |",
        "|---|---|---|" + "---|" * (len(_COLUMNS) + 7),
    ]
    for row in rows:
        if row["scenario"] != scenario or row["model"] != model:
            continue
        by_stage = {record["stage"]: record for record in row["stages"]}
        funnel = row["funnel"]
        cells = [_stage_cell(by_stage.get(name)) for _, name in _COLUMNS]
        cells += [_value(funnel[name]) for name in ("merge", "cap", "integration_cap")]
        cells += [_value(row["outcomes"][name]) for name in OUTCOMES]
        lines.append(
            f"| {row['part']} | {row['role']} | {row['lifecycle']['risk_level'] or '-'} | "
            + " | ".join(cells) + f" | {row['lost_at'] or '-'} |"
        )
    return lines


def _stage_cell(record: Mapping[str, Any] | None) -> str:
    """A count where the stage ran; otherwise what happened, with its code or reason."""
    if record is None:
        return "-"
    detail = record["detail"]
    notes = [record["error_code"] or detail.get("reason")]
    if detail.get("filters_offered") is not None:
        notes.append(f"{detail.get('filters_chosen') or 0} of {detail['filters_offered']} filters")
    note = "; ".join(item for item in notes if item)
    if record["status"] in (stage.SKIPPED, stage.FAILED):
        return record["status"] + (f" ({note})" if note else "")
    count = f"{record['count_out'] or 0}" + ("" if record["status"] == stage.OK else f" {record['status']}")
    return count + (f" ({note})" if note else "")


def _value(count: int | None) -> str:
    return "-" if count is None else str(count)


def _health_table(health: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = [
        "",
        "## Source health",
        "",
        "| Part | DigiKey | Nexar | Model | Model answered | Lifecycle from | Recorded |",
        "|---|---|---|---|---|---|---|",
    ]
    answered = {True: "yes", False: "no", None: "not asked"}
    for entry in health:
        lines.append(
            f"| {entry['part']} | {entry['digikey']} | {entry['nexar']} | {entry['model']} | "
            f"{answered[entry['model_reachable']]} | {entry['lifecycle_source']} | "
            f"{entry['recorded_at'][:10]} |"
        )
    return lines
