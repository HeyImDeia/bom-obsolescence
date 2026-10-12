"""The benchmark's sample: the notices and parts of a short run, and what such a run costs.

Benchmark and test support; nothing in production imports this module, and no model is involved.

`tests/data/lifecycle/pcn/benchmark_sample.json`:

    {"version": 1,
     "notices": [{"id": "<notice id of labels.json>", "reason": "why it is in"}],
     "parts":   [{"part": "<recorded part number>", "reason": "why it is in"}]}
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping

from .benchmark import notice_groups, sampled_groups
from .notice_labels import NoticeLabel
from .notice_recording import NoticeFixtures
from .pcn_classifier import MAX_NOTICES


SAMPLE_FILE = "benchmark_sample.json"
VERSION = 1


@dataclass(frozen=True)
class BenchmarkSample:
    notices: tuple[str, ...]
    parts: tuple[str, ...]
    reasons: Mapping[str, str]  # notice id or part -> why it is in the sample


def parse_sample(data: Any) -> BenchmarkSample:
    """The sample from loaded JSON; a `ValueError` names the entry that is wrong."""
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError(f"version: must be {VERSION}")
    found: dict[str, list[str]] = {}
    reasons: dict[str, str] = {}
    for name, key in (("notices", "id"), ("parts", "part")):
        rows = data.get(name)
        if not isinstance(rows, list):
            raise ValueError(f"{name}: must be a list")
        for position, row in enumerate(rows):
            where = f"{name}[{position}]"
            if not isinstance(row, dict) or set(row) != {key, "reason"}:
                raise ValueError(f"{where}: must be an object with exactly {key} and reason")
            if not all(isinstance(row[field], str) and row[field].strip() for field in (key, "reason")):
                raise ValueError(f"{where}: {key} and reason must be non-empty strings")
            if row[key] in found.get(name, []):
                raise ValueError(f"{where}: {row[key]!r} is listed twice")
            found.setdefault(name, []).append(row[key])
            reasons[row[key]] = row["reason"]
    return BenchmarkSample(tuple(found.get("notices", [])), tuple(found.get("parts", [])), reasons)


def load_sample(path: Path) -> BenchmarkSample:
    return parse_sample(json.loads(Path(path).read_text(encoding="utf-8")))


def sample_problems(sample: BenchmarkSample, labels: Mapping[str, NoticeLabel],
                    fixtures: NoticeFixtures) -> list[str]:
    """Why the sample cannot be run on this recorded set; empty when it can."""
    recorded = {subject["value"] for subject in fixtures.subjects()}
    problems = [f"notice {notice!r} has no label" for notice in sample.notices if notice not in labels]
    problems += [f"notice {notice!r} is an extraction miss; no model is scored on it" for notice in sample.notices
                 if notice in labels and not labels[notice].excerpt_sufficient]
    return problems + [f"part {part!r} is not recorded" for part in sample.parts if part not in recorded]


# Seconds, for the estimate only. Measured on the T4 where a source is named; the L4 has not been timed.
ASSUMED_SECONDS = {
    "nimble_notice": 4.0,       # proposal: 1.9 to 4.0 s for the two calls of a notice; the upper end
    "nimble_extra_call": 2.0,   # a notice with over 25 candidate sentences: one more quote call
    "qwen_call": 3.0,           # not measured: fixed cost of one classification call ...
    "qwen_per_notice": 4.0,     # ... plus this per notice in it (about 80 output tokens each)
    "qwen_repair_share": 0.25,  # not measured: a quarter of the classification calls are sent again
    "qwen_part": 40.0,          # benchmark.md: September live runs, 25 to 40 s per part; the upper end
}


def estimate(sample: BenchmarkSample, labels: Mapping[str, NoticeLabel], fixtures: NoticeFixtures, *,
             runs: int = 2, seconds: Mapping[str, float] = ASSUMED_SECONDS) -> dict[str, float]:
    """Model time of a sampled run in seconds by step, with `total_minutes`; the warm-up is not in it."""
    mine = {notice: labels[notice] for notice in sample.notices if notice in labels}
    groups = sampled_groups(notice_groups(fixtures, mine, "2026-01-01T00:00:00+00:00"), sample.notices, sample.parts)
    asked = [notice for _, group in groups for _, notice in group]
    calls = sum(-(-len(group) // MAX_NOTICES) for _, group in groups)
    long = sum(len(notice.sentences or []) > 25 for notice in asked)
    listed: dict[str, set[str]] = {}
    for listing in fixtures.listed_notices():
        if listing.file:
            listed.setdefault(listing.part, set()).add(listing.file)
    read = sum(min(MAX_NOTICES, len(listed.get(part, ()))) for part in sample.parts)  # notices the adapter classifies
    steps = {
        "nimble_notices": len(asked) * seconds["nimble_notice"] + long * seconds["nimble_extra_call"],
        "qwen_notices": (calls * seconds["qwen_call"] + len(asked) * seconds["qwen_per_notice"])
        * (1 + seconds["qwen_repair_share"]),
        "nimble_parts": read * seconds["nimble_notice"],
        "qwen_parts": len(sample.parts) * seconds["qwen_part"],
    }
    result = {name: round(value * runs, 1) for name, value in steps.items()}
    result["total_minutes"] = round(sum(result.values()) / 60, 1)
    return {**result, "qwen_calls_per_run": float(calls), "notices": float(len(asked))}
