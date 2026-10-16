"""Structured stage records for one Alternative Finder run.

Each stage of the cascade leaves one ``StageRecord``: how many candidates came
in, how many went out, and whether the stage ran. The text trace the smoke
command prints is rendered from these records, so a script that reads the
records and a person who reads the trace see the same facts.

A status is one of four words, and the difference between them matters:

* ``ok``: the stage ran and produced something.
* ``empty``: the stage ran and its source answered with nothing.
* ``failed``: the stage could not be completed; ``error_code`` says why.
* ``skipped``: the stage did not run; ``detail["reason"]`` says why.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

OK = "ok"
EMPTY = "empty"
FAILED = "failed"
SKIPPED = "skipped"

ENTRY = "entry"
SUCCESSORS = "successors"
SUBSTITUTIONS = "substitutions"
NEXAR = "nexar"
PARAMETRIC = "parametric"
MERGE = "merge"
CAP = "cap"
EXPLAIN = "explain"
NEAR_MISS = "near_miss"

# The first pass, in the order a candidate travels through it.
FIRST_PASS_STAGES = (
    ENTRY, SUCCESSORS, SUBSTITUTIONS, NEXAR, PARAMETRIC, MERGE, CAP, EXPLAIN
)
NEAR_MISS_STAGES = (ENTRY, NEAR_MISS)

_ORDER = {stage: index for index, stage in enumerate((*FIRST_PASS_STAGES, NEAR_MISS))}


@dataclass
class StageRecord:
    """What one stage did. A count is ``None`` when the stage never counted."""

    stage: str
    status: str
    count_in: int | None = None
    count_out: int | None = None
    error_code: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


class StageLog:
    """Collects the records of one run, one per stage.

    Facts learned before a stage settles (the category, the filters offered)
    are noted first and folded into the record when it is made.
    """

    def __init__(self) -> None:
        self._records: dict[str, StageRecord] = {}
        self._pending: dict[str, dict[str, Any]] = {}

    def note(self, stage: str, **detail: Any) -> None:
        self._pending.setdefault(stage, {}).update(detail)

    def has(self, stage: str) -> bool:
        return stage in self._records

    def record(
        self,
        stage: str,
        status: str,
        *,
        count_in: int | None = None,
        count_out: int | None = None,
        error_code: str | None = None,
        **detail: Any,
    ) -> None:
        merged = {**self._pending.pop(stage, {}), **detail}
        self._records[stage] = StageRecord(
            stage, status, count_in, count_out, error_code, merged
        )

    def skip(
        self, stages: Iterable[str], reason: str, *, error_code: str | None = None
    ) -> None:
        """Mark every stage not yet recorded as skipped, for one reason."""
        for stage in stages:
            if not self.has(stage):
                self.record(stage, SKIPPED, error_code=error_code, reason=reason)

    def records(self) -> list[StageRecord]:
        return sorted(self._records.values(), key=lambda record: _ORDER[record.stage])


def render_trace(records: Sequence[StageRecord]) -> list[str]:
    """The readable trace, one or more lines per stage."""
    lines: list[str] = []
    for record in records:
        if record.stage == PARAMETRIC:
            lines.extend(_parametric_facts(record))
        if record.status == SKIPPED:
            lines.append(_skipped(record))
        else:
            lines.extend(_RENDERERS[record.stage](record))
    return lines


def _render_entry(record: StageRecord) -> list[str]:
    if record.detail.get("route") == "near_miss":
        return ["entry: candidates and checks present, near-miss pass"]
    if record.status == OK:
        return [
            "entry: first pass",
            f"entry: {record.detail.get('mpn')} ({record.detail.get('manufacturer')})",
        ]
    return ["entry: first pass", f"entry: unsupported identity{_code(record)}"]


def _render_successors(record: StageRecord) -> list[str]:
    if record.status == FAILED:
        return [f"successors: failed{_code(record)}"]
    return [f"successors: {record.count_out} verified of {record.count_in} proposed"]


def _render_source(record: StageRecord) -> list[str]:
    if record.status == FAILED:
        return [f"{record.stage}: failed{_code(record)}"]
    return [
        f"{record.stage}: {record.status}, {_candidates(record.count_out)}"
        + _code(record)
        + (" from cache" if record.detail.get("from_cache") else "")
    ]


def _parametric_facts(record: StageRecord) -> list[str]:
    """What the planning step learned, shown whether or not the search ran."""
    lines = []
    if record.detail.get("category_id") is not None:
        lines.append(
            f"parametric: leaf category {record.detail['category_id']} "
            f"({record.detail.get('category_name')})"
        )
    if record.detail.get("filters_offered") is not None:
        lines.append(
            f"parametric: {record.detail['filters_offered']} filters offered by the category"
        )
    if record.detail.get("filters_chosen") is not None:
        lines.append(f"parametric: model selected {record.detail['filters_chosen']} filters")
    return lines


def _render_merge(record: StageRecord) -> list[str]:
    return [f"merge: {record.count_in} rows -> {_candidates(record.count_out)}"]


def _render_cap(record: StageRecord) -> list[str]:
    dropped = (record.count_in or 0) - (record.count_out or 0)
    return [
        f"cap: {record.count_out} of {record.count_in} kept (cap {record.detail.get('cap')})"
        + (f", {dropped} dropped" if dropped else "")
    ]


def _render_explain(record: StageRecord) -> list[str]:
    if record.status == FAILED:
        return [f"explain: templates used{_code(record)}"]
    return ["explain: model text accepted"]


def _render_near_miss(record: StageRecord) -> list[str]:
    return [f"near-miss pass: {_candidates(record.count_out)} ranked by failed checks"]


def _skipped(record: StageRecord) -> str:
    reason = record.detail.get("reason")
    return f"{record.stage}: skipped" + (f", {reason}" if reason else "") + _code(record)


def _code(record: StageRecord) -> str:
    return f" ({record.error_code})" if record.error_code else ""


def _candidates(count: int | None) -> str:
    return f"{count} candidate" + ("" if count == 1 else "s")


_RENDERERS = {
    ENTRY: _render_entry,
    SUCCESSORS: _render_successors,
    SUBSTITUTIONS: _render_source,
    NEXAR: _render_source,
    PARAMETRIC: _render_source,
    MERGE: _render_merge,
    CAP: _render_cap,
    EXPLAIN: _render_explain,
    NEAR_MISS: _render_near_miss,
}
