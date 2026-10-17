"""The benchmark against the answer key: how good the finder's candidates are.

Benchmark support; nothing in production imports this module. ``labels.json``
(built by ``labels.py``) grades every part in each original's candidate pool. Each
benchmark row is scored at two cuts: the finder's cap (every candidate it returns,
at most 8) and the integration's cap (the 3 it checks).

- **precision**: of the candidates with a grade (drop_in, functional or wrong), the
  share that is a drop-in, and the share that is a drop-in or functional. An
  ``unknown`` grade or a candidate outside the pool (``unlabelled``) is counted
  apart and left out of the share.
- **recall** per tier: of the drop-in and functional labels of that tier, the share
  the finder returned. The pool is everything any recorded source returned, so this
  is recall against the pool, not against every part in existence.
- **hit**: a part whose cut holds at least one drop-in or functional replacement.
- **verdicts**: each checked candidate's W5 outcome against its grade, so the
  checks themselves are measured.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from .discovery import normalize_mpn
from .labels import DROP_IN, FUNCTIONAL, GRADES, TIERS, UNKNOWN, WRONG


UNLABELLED = "unlabelled"
CUTS = {"finder_cap": 8, "integration_cap": 3}
GOOD = (DROP_IN, FUNCTIONAL)


def score_row(row: Mapping[str, Any], part_labels: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """One benchmark row against its part's labels; None when the part has no labels."""
    if part_labels is None or row.get("gap") is not None:
        return None
    by_name = {normalize_mpn(label["mpn"]): label for label in part_labels["labels"]}

    def grade_of(mpn: str) -> str:
        label = by_name.get(normalize_mpn(mpn))
        return label["grade"] if label else UNLABELLED

    positives = {
        tier: {name for name, label in by_name.items() if label["tier"] == tier and label["grade"] in GOOD}
        for tier in TIERS
    }
    found = list(row.get("found") or [])
    cuts: dict[str, Any] = {}
    for cut, size in CUTS.items():
        names = {normalize_mpn(mpn) for mpn in found[:size]}
        grades = Counter(grade_of(mpn) for mpn in found[:size])
        cuts[cut] = {
            "grades": {grade: grades.get(grade, 0) for grade in (*GRADES, UNLABELLED)},
            "hit": any(grades.get(grade, 0) for grade in GOOD),
            "found_of_tier": {tier: len(positives[tier] & names) for tier in TIERS},
        }
    return {
        "positives": {tier: len(names) for tier, names in positives.items()},
        "cuts": cuts,
        "verdicts": dict(Counter(f"{c['outcome']}/{grade_of(c['mpn'])}" for c in row["candidates"])),
    }


def labelled_totals(rows: Sequence[Mapping[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    """Scored rows summed per value of ``row[key]`` (a role or a category)."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        if row.get("labelled") is not None:
            groups.setdefault(row[key], []).append(row)
    return {name: summed(group) for name, group in sorted(groups.items())}


def summed(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    scored = [row["labelled"] for row in rows if row.get("labelled") is not None]
    with_positive = [s for s in scored if any(s["positives"].values())]
    totals: dict[str, Any] = {
        "parts": len(scored),
        "with_a_replacement_in_pool": len(with_positive),
        "positives": {tier: sum(s["positives"][tier] for s in scored) for tier in TIERS},
        "verdicts": dict(sorted(sum((Counter(s["verdicts"]) for s in scored), Counter()).items())),
    }
    for cut in CUTS:
        grades = {
            grade: sum(s["cuts"][cut]["grades"][grade] for s in scored) for grade in (*GRADES, UNLABELLED)
        }
        judged = grades[DROP_IN] + grades[FUNCTIONAL] + grades[WRONG]
        found = {tier: sum(s["cuts"][cut]["found_of_tier"][tier] for s in scored) for tier in TIERS}
        totals[cut] = {
            "hits": sum(1 for s in scored if s["cuts"][cut]["hit"]),
            "grades": grades,
            "precision_drop_in": _share(grades[DROP_IN], judged),
            "precision_good": _share(grades[DROP_IN] + grades[FUNCTIONAL], judged),
            "recall": {tier: _share(found[tier], totals["positives"][tier]) for tier in TIERS},
        }
    return totals


def _share(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(part / whole, 3)


def render_labelled(results: Mapping[str, Any]) -> list[str]:
    """The report's section on the answer key."""
    labelled = results.get("labelled")
    if not labelled:
        return []
    headline = labelled["headline"]
    lines = [
        "",
        "## Against the labels",
        "",
        f"**Labelled headline:** {headline['hits']} of {headline['parts']} at-risk parts get a drop-in or "
        f"functional replacement among the {CUTS['integration_cap']} candidates the integration checks "
        f"(scenario `{headline['scenario']}`, model {headline['model']}); "
        f"{headline['with_a_replacement_in_pool']} of them have one in the pool.",
        "",
        "Precision: drop-in share / drop-in or functional share of the graded candidates. "
        "Recall: share of the pool's drop-in and functional labels returned, per tier "
        "(notice / DigiKey typed / spec rule). Pool recall, not recall against every part.",
    ]
    for scenario, by_model in labelled["totals"].items():
        lines += [
            "",
            f"### Scenario `{scenario}`",
            "",
            "| Model | Role | Parts | In pool | Hit @3 | Hit @8 | Precision @3 | Precision @8 "
            "| Recall @8 | Unknown @8 | Unlabelled @8 |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for model, roles in by_model.items():
            for role, total in roles.items():
                lines.append(
                    f"| {model} | {role} | {total['parts']} | {total['with_a_replacement_in_pool']} | "
                    f"{total['integration_cap']['hits']} | {total['finder_cap']['hits']} | "
                    f"{_pair(total['integration_cap'])} | {_pair(total['finder_cap'])} | "
                    f"{_recall(total['finder_cap'])} | {total['finder_cap']['grades'][UNKNOWN]} | "
                    f"{total['finder_cap']['grades'][UNLABELLED]} |"
                )
    lines += [
        "",
        f"### By category (scenario `{headline['scenario']}`, model {headline['model']})",
        "",
        "| Category | Parts | In pool | Hit @3 | Hit @8 | Precision @8 | Recall @8 |",
        "|---|---|---|---|---|---|---|",
    ]
    for category, total in labelled["by_category"].items():
        lines.append(
            f"| {category} | {total['parts']} | {total['with_a_replacement_in_pool']} | "
            f"{total['integration_cap']['hits']} | {total['finder_cap']['hits']} | "
            f"{_pair(total['finder_cap'])} | {_recall(total['finder_cap'])} |"
        )
    verdicts = labelled["headline_verdicts"]
    lines += [
        "",
        f"### The checks against the grades (scenario `{headline['scenario']}`, model {headline['model']})",
        "",
        "Each checked candidate as `W5 outcome / grade`.",
        "",
        ", ".join(f"{name} {count}" for name, count in verdicts.items()) or "No candidate was checked.",
    ]
    return lines


def _pair(cut: Mapping[str, Any]) -> str:
    return f"{_percent(cut['precision_drop_in'])} / {_percent(cut['precision_good'])}"


def _recall(cut: Mapping[str, Any]) -> str:
    return " / ".join(_percent(cut["recall"][tier]) for tier in TIERS)


def _percent(share: float | None) -> str:
    return "-" if share is None else f"{share * 100:.0f}%"
