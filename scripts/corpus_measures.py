"""Print the flexible-ingestion success measures over the public BOM corpus.

    python scripts/corpus_measures.py [folder]

The folder defaults to tests/data/public_boms. For every BOM file it runs the
public ingestion functions (ingest_bom, prepare_identity, lookup_subject) and
prints the three measures from .scratch/flexible-ingestion/spec.md:

  1. whether a part-number column and a manufacturer column are both accepted
     (the total is the share of files where they are);
  2. how many BOM Lines lookup_subject gives a subject for;
  3. how many BOM Lines resolve from the BOM's own data, with no lookup at all.
     This is the number that a false "part number" (an EDA symbol name, a
     capacity) cannot inflate, so it is the one a change must not lower.

Every file also carries a *shape*: what it gives the identity to work with, read
from its accepted columns. The measures are reported per shape, so one file cannot
stand for the whole corpus and the report says which BOM shapes the code handles.
The four shapes partition the corpus. A shape says nothing about whether the part
numbers are real orderable codes -- olimex-* hold footprint names in their
part-number column -- so a shape that resolves nothing offline is a candidate-quality
finding, which only a lookup (measure 4) answers.

Measure 4, lookup-confirmed identity, is not offline: it calls a lookup once per
distinct eligible part number, so it lives in ``measure_lookup_confirmed`` (shared
with the fixture tests) and in the opt-in live script
``scripts/corpus_lookup_measure.py``. Nothing in this script calls it, and its
transient results never change the guard constants in tests/test_public_corpus.py.

No network or model calls. Spreadsheet files need openpyxl and python-calamine
(pip install -r requirements.txt); without them those files read as unsupported.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.bom.ingestion import (  # noqa: E402
    confirm_manufacturer, ingest_bom, lookup_answered, lookup_subject, lookup_subjects,
    prepare_identity, settled_by_lookup,
)
from bom_scaffold.bom.identity_rules import NO_RECORD_CODES  # noqa: E402
from bom_scaffold.contracts import Evidence, IdentityResult, Outcome, PartIdentity  # noqa: E402

CORPUS_DIR = Path(__file__).resolve().parents[1] / "tests" / "data" / "public_boms"
BOM_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"}


# -- stratification ---------------------------------------------------------------
#
# One corpus-wide ratio hides which BOM shapes the code handles, and lets a single
# file swing it. A file's *shape* is what it gives the identity to work with, read
# from the accepted column roles (and, when no column is a part-number column, from
# whether any line yields a lookup subject). The four shapes partition the corpus,
# so a file can only move its own shape's numbers.
#
# The shape says nothing about whether the part numbers are real orderable codes.
# An Eagle export puts footprint names in its part-number column (olimex-*), so a
# file can sit in "part number and manufacturer columns" and still resolve nothing.
# That is a candidate-quality question and only a lookup answers it; see measure 4.

SHAPE_PART_AND_MANUFACTURER = "part number and manufacturer columns"
SHAPE_PART_ONLY = "part-number column, no manufacturer"
SHAPE_RECOVERED = "no part-number column, candidates recovered"
SHAPE_NO_SOURCE = "no identifier source"
SHAPES = (SHAPE_PART_AND_MANUFACTURER, SHAPE_PART_ONLY, SHAPE_RECOVERED, SHAPE_NO_SOURCE)


@dataclass
class FileMeasures:
    name: str
    shape: str
    lines: int
    columns_accepted: bool
    lookup_lines: int
    eligible_lines: int
    resolved_lines: int
    states: dict[str, int]


def corpus_files(folder: Path = CORPUS_DIR) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in BOM_SUFFIXES)


def _state_of(identity) -> str:
    value = identity["value"]
    return value["state"] if value else "failed"


def file_shape(lines, lookup_lines: int) -> str:
    """Which of the four shapes a file is, from its accepted columns and its candidates."""
    accepted = {role["field"] for line in lines
                for role in line.get("column_roles") or []
                if role and role["status"] == "accepted"}
    if "part_identifier" in accepted:
        return (SHAPE_PART_AND_MANUFACTURER if "manufacturer" in accepted
                else SHAPE_PART_ONLY)
    return SHAPE_RECOVERED if lookup_lines else SHAPE_NO_SOURCE


def measure_file(path: Path) -> FileMeasures:
    lines = ingest_bom(str(path))["value"] or []
    columns_accepted = any(
        {"part_identifier", "manufacturer"} <= {r["field"] for r in line.get("column_roles") or []
                                                if r and r["status"] == "accepted"}
        for line in lines)
    identities = [prepare_identity(line, []) for line in lines]
    subjects = [lookup_subject(identity) for identity in identities]
    lookup_lines = sum(1 for subject in subjects if subject is not None)
    # Eligible = the lines measure 4 spends a lookup on: a part number with no
    # namespace, i.e. the manufacturer is the only missing fact (namespace None).
    eligible_lines = sum(1 for subject in subjects
                         if subject is not None and subject["namespace"] is None)
    states = Counter(_state_of(identity) for identity in identities)
    return FileMeasures(name=path.name, shape=file_shape(lines, lookup_lines), lines=len(lines),
                        columns_accepted=columns_accepted, lookup_lines=lookup_lines,
                        eligible_lines=eligible_lines, resolved_lines=states["resolved"],
                        states=dict(states))


def measure_corpus(folder: Path = CORPUS_DIR) -> list[FileMeasures]:
    return [measure_file(path) for path in corpus_files(folder)]


@dataclass
class ShapeSummary:
    """One shape's totals across the files that share it.

    ``resolved_lines`` resolve from the BOM's own data. ``eligible_lines`` need a
    lookup and are what measure 4 spends a call on; ``lookup_lines`` is measure 2's
    wider count, which includes the resolved lines.
    """

    shape: str
    files: int
    lines: int
    resolved_lines: int
    eligible_lines: int
    lookup_lines: int

    @property
    def resolved_share(self) -> float:
        return self.resolved_lines / self.lines if self.lines else 0.0

    @property
    def eligible_share(self) -> float:
        return self.eligible_lines / self.lines if self.lines else 0.0


def shape_summaries(results: list[FileMeasures]) -> list[ShapeSummary]:
    """Totals per shape, in a fixed order. The four shapes partition ``results``."""
    summaries: list[ShapeSummary] = []
    for shape in SHAPES:
        group = [r for r in results if r.shape == shape]
        if not group:
            continue
        summaries.append(ShapeSummary(
            shape=shape, files=len(group), lines=sum(r.lines for r in group),
            resolved_lines=sum(r.resolved_lines for r in group),
            eligible_lines=sum(r.eligible_lines for r in group),
            lookup_lines=sum(r.lookup_lines for r in group)))
    return summaries


def corpus_shapes(folder: Path = CORPUS_DIR) -> dict[str, str]:
    """File name -> shape, so a lookup measurement can be rolled up by shape too."""
    return {r.name: r.shape for r in measure_corpus(folder)}


# -- measure 4: what a lookup by part number alone confirms -------------------------
#
# Not an offline measure, so it is never part of the guard. ``lookup`` takes one
# eligible PartIdentity and answers the way Student 3's manufacturer lookup does
# (an Outcome of Evidence records). The fixture tests pass a recorded DigiKey
# response and the live script passes lookup_manufacturers; the counting here is
# the same for both, so a live run and a fixture run are comparable.
#
# DigiKey answers "no such product" with a 404, which the client raises as a
# service error: for this measure NO_RECORD_CODES (identity_rules) is a no-record,
# not a failure, and a lookup that did reach DigiKey is worth the next subject.


@dataclass
class LookupMeasures:
    """Eligible lines by what the lookup did to them. Every line falls in one bucket."""

    eligible_lines: int = 0
    unique_mpns: int = 0
    confirmed_lines: int = 0
    no_record_lines: int = 0
    conflict_lines: int = 0
    error_lines: int = 0
    other_lines: int = 0
    errors: dict[str, int] = None  # type: ignore[assignment]   # error code -> lines
    files: dict[str, dict[str, int]] = None  # type: ignore[assignment]
    queries: dict[str, str] = None  # type: ignore[assignment]      # part number -> verdict
    manufacturers: dict[str, str] = None  # type: ignore[assignment]  # confirmed part number -> name
    shapes: dict[str, str] = None  # type: ignore[assignment]        # file name -> shape

    def __post_init__(self) -> None:
        self.errors = self.errors or {}
        self.files = self.files or {}
        self.queries = self.queries or {}
        self.manufacturers = self.manufacturers or {}
        self.shapes = self.shapes or {}

    @property
    def verdicts(self) -> dict[str, int]:
        return {"confirmed": self.confirmed_lines, "no_record": self.no_record_lines,
                "conflict": self.conflict_lines, "error": self.error_lines,
                "other": self.other_lines}


def _verdict(lookup: Outcome[list[Evidence]], confirmed: Outcome[IdentityResult]) -> str:
    if lookup["status"] == "failed":
        codes = {i["code"] for i in lookup["issues"] if isinstance(i, dict)}
        return "no_record" if codes & NO_RECORD_CODES else "error"
    value = confirmed["value"]
    if value is not None and value["state"] == "resolved":
        return "confirmed"
    codes = {i["code"] for i in confirmed["issues"] if isinstance(i, dict)}
    if "manufacturer_conflict" in codes:
        return "conflict"
    if "manufacturer_not_confirmed" in codes:
        return "no_record"
    return "other"


def eligible_lookup_subjects(
    folder: Path = CORPUS_DIR,
) -> list[tuple[str, Outcome[IdentityResult], PartIdentity]]:
    """(file name, identity, subject) for every line a lookup by part number alone can settle.

    A resolved line needs no lookup, and a line with several doubts is not settled
    by a manufacturer, so only ``lookup_subject`` with no namespace qualifies.
    """
    eligible: list[tuple[str, Outcome[IdentityResult], PartIdentity]] = []
    for path in corpus_files(folder):
        for line in ingest_bom(str(path))["value"] or []:
            identity = prepare_identity(line, [])
            subject = lookup_subject(identity)
            if subject is not None and subject["namespace"] is None:
                eligible.append((path.name, identity, subject))
    return eligible


def measure_lookup_confirmed(
    lookup: Callable[[PartIdentity], Outcome[list[Evidence]]], folder: Path = CORPUS_DIR,
) -> LookupMeasures:
    """Measure 4: how many lines one lookup per distinct part number confirms.

    Eligible lines are the ones ``lookup_subject`` gives a part number for with no
    namespace. Each line is asked the subjects ``lookup_subjects`` gives, in order:
    its own part number, and -- only when that leaves it unconfirmed -- the same part
    number with its bracketed notes removed. Identical part numbers are asked once,
    and every value asked (fallbacks included) is counted once in ``queries``.
    """
    eligible = eligible_lookup_subjects(folder)

    answers: dict[str, Outcome[list[Evidence]]] = {}

    def ask(subject: PartIdentity) -> Outcome[list[Evidence]]:
        if subject["value"] not in answers:
            answers[subject["value"]] = lookup(subject)
        return answers[subject["value"]]

    measures = LookupMeasures(eligible_lines=len(eligible), shapes=corpus_shapes(folder))
    verdicts = Counter()
    error_codes: Counter = Counter()
    for name, identity, _subject in eligible:
        attempts: list[tuple[PartIdentity, Outcome[list[Evidence]], Outcome[IdentityResult]]] = []
        for subject in lookup_subjects(identity):
            # A lookup that never reached the service is not retried with a second
            # subject: the run does not, and it would count against the guard twice.
            if attempts and not lookup_answered(attempts[-1][1]):
                break
            answer = ask(subject)
            confirmed = confirm_manufacturer(identity, answer, subject=subject)
            attempts.append((subject, answer, confirmed))
            if settled_by_lookup(confirmed):
                break
        for subject, answer, confirmed in attempts:
            verdict = _verdict(answer, confirmed)
            measures.queries[subject["value"]] = verdict
            selected = confirmed["value"]["selected"] if confirmed["value"] else None
            if verdict == "confirmed" and selected and selected.get("namespace"):
                measures.manufacturers[subject["value"]] = selected["namespace"]
            if verdict == "error":
                error_codes.update(i["code"] for i in answer["issues"]
                                   if isinstance(i, dict) and i["kind"] == "operational")
        verdict = _verdict(attempts[-1][1], attempts[-1][2])
        verdicts[verdict] += 1
        measures.files.setdefault(name, Counter())[verdict] += 1

    measures.unique_mpns = len(answers)
    measures.confirmed_lines = verdicts["confirmed"]
    measures.no_record_lines = verdicts["no_record"]
    measures.conflict_lines = verdicts["conflict"]
    measures.error_lines = verdicts["error"]
    measures.other_lines = verdicts["other"]
    measures.errors = dict(error_codes)
    measures.files = {name: dict(counts) for name, counts in measures.files.items()}
    return measures


def format_lookup_measures(measures: LookupMeasures) -> str:
    """One readable block, so a live run and a fixture run print the same way."""
    lines = [
        f"Measure 4: lookup-confirmed identity: {measures.confirmed_lines} of "
        f"{measures.eligible_lines} eligible BOM Lines resolved",
        f"  unique part numbers asked: {measures.unique_mpns}",
        "  " + ", ".join(f"{verdict} {count}" for verdict, count in measures.verdicts.items()),
    ]
    if measures.errors:
        lines.append("  errors: " + ", ".join(f"{code} x{count}"
                                              for code, count in sorted(measures.errors.items())))
    for name, counts in sorted(measures.files.items()):
        lines.append(f"  {name}: " + ", ".join(f"{verdict} {count}"
                                               for verdict, count in sorted(counts.items())))
    # The same lines rolled up by BOM shape, so one file cannot stand for the corpus.
    if measures.shapes:
        by_shape: dict[str, Counter] = {}
        for name, counts in measures.files.items():
            by_shape.setdefault(measures.shapes.get(name, "unknown"), Counter()).update(counts)
        for shape in [*SHAPES, "unknown"]:
            bucket = by_shape.get(shape)
            if bucket:
                lines.append(f"  {shape}: " + ", ".join(
                    f"{verdict} {count}" for verdict, count in sorted(bucket.items())))
    # One line per part number, so a live run can be reviewed rather than trusted.
    for verdict in ("confirmed", "conflict", "no_record", "error", "other"):
        for part in sorted(part for part, seen in measures.queries.items() if seen == verdict):
            manufacturer = measures.manufacturers.get(part)
            lines.append(f"  {verdict:<10} {part}" + (f"  ({manufacturer})" if manufacturer else ""))
    return "\n".join(lines)


def _print_shape(shape: str, group: list[FileMeasures], width: int) -> None:
    lines = sum(r.lines for r in group)
    resolved = sum(r.resolved_lines for r in group)
    eligible = sum(r.eligible_lines for r in group)
    print(f"\n{shape}: {len(group)} file(s), {lines} BOM Lines, "
          f"{resolved} resolve offline, {eligible} need a lookup")
    print(f"{'file':<{width}}  lines  columns  lookup  eligible  resolved  ambiguous  unresolved  unsupported")
    for r in group:
        states = r.states
        print(f"{r.name:<{width}}  {r.lines:>5}  {'yes' if r.columns_accepted else 'no':>7}  "
              f"{r.lookup_lines:>6}  {r.eligible_lines:>8}  {r.resolved_lines:>8}  "
              f"{states.get('ambiguous', 0):>9}  {states.get('unresolved', 0):>10}  "
              f"{states.get('unsupported', 0):>11}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    folder = Path(parser.parse_args().folder)
    results = measure_corpus(folder)
    width = max((len(r.name) for r in results), default=4)

    for summary in shape_summaries(results):
        _print_shape(summary.shape, [r for r in results if r.shape == summary.shape], width)

    lines = sum(r.lines for r in results)
    lookup = sum(r.lookup_lines for r in results)
    resolved = sum(r.resolved_lines for r in results)
    states = Counter({state: sum(r.states.get(state, 0) for r in results)
                      for state in ("resolved", "ambiguous", "unresolved", "unsupported", "failed")})

    print("\nBy shape, over the whole corpus. A shape is read from the accepted columns, not from "
          "whether the part numbers are real:")
    print(f"{'shape':<42}  files  lines  resolved  eligible  resolved%  eligible%")
    for summary in shape_summaries(results):
        print(f"{summary.shape:<42}  {summary.files:>5}  {summary.lines:>5}  "
              f"{summary.resolved_lines:>8}  {summary.eligible_lines:>8}  "
              f"{summary.resolved_share:>9.1%}  {summary.eligible_share:>9.1%}")
    eligible = sum(r.eligible_lines for r in results)
    print(f"{'all files':<42}  {len(results):>5}  {lines:>5}  {resolved:>8}  {eligible:>8}  "
          f"{(resolved / lines if lines else 0):>9.1%}  {(eligible / lines if lines else 0):>9.1%}")

    print(f"\nMeasure 1: {sum(1 for r in results if r.columns_accepted)}/{len(results)} files have "
          "accepted part-number and manufacturer columns")
    print(f"Measure 2: {lookup}/{lines} BOM Lines can be looked up")
    print(f"Measure 3: {resolved}/{lines} BOM Lines resolve from the BOM's own data")
    print("States: " + ", ".join(f"{state} {count}" for state, count in states.items() if count))
    print("Measure 4: lookup-confirmed identity needs a lookup; see scripts/corpus_lookup_measure.py "
          "(network, opt-in) or tests/test_lookup_confirmed_identity.py (fixtures)")


if __name__ == "__main__":
    main()
