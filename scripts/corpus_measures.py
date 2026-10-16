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
    confirm_manufacturer, ingest_bom, lookup_subject, prepare_identity,
)
from bom_scaffold.contracts import Evidence, IdentityResult, Outcome, PartIdentity  # noqa: E402

CORPUS_DIR = Path(__file__).resolve().parents[1] / "tests" / "data" / "public_boms"
BOM_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"}


@dataclass
class FileMeasures:
    name: str
    lines: int
    columns_accepted: bool
    lookup_lines: int
    resolved_lines: int
    states: dict[str, int]


def corpus_files(folder: Path = CORPUS_DIR) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in BOM_SUFFIXES)


def _state_of(identity) -> str:
    value = identity["value"]
    return value["state"] if value else "failed"


def measure_file(path: Path) -> FileMeasures:
    lines = ingest_bom(str(path))["value"] or []
    columns_accepted = any(
        {"part_identifier", "manufacturer"} <= {r["field"] for r in line.get("column_roles") or []
                                                if r and r["status"] == "accepted"}
        for line in lines)
    identities = [prepare_identity(line, []) for line in lines]
    lookup_lines = sum(1 for identity in identities if lookup_subject(identity) is not None)
    states = Counter(_state_of(identity) for identity in identities)
    return FileMeasures(path.name, len(lines), columns_accepted, lookup_lines,
                        states["resolved"], dict(states))


def measure_corpus(folder: Path = CORPUS_DIR) -> list[FileMeasures]:
    return [measure_file(path) for path in corpus_files(folder)]


# -- measure 4: what a lookup by part number alone confirms -------------------------
#
# Not an offline measure, so it is never part of the guard. ``lookup`` takes one
# eligible PartIdentity and answers the way Student 3's manufacturer lookup does
# (an Outcome of Evidence records). The fixture tests pass a recorded DigiKey
# response and the live script passes lookup_manufacturers; the counting here is
# the same for both, so a live run and a fixture run are comparable.

# DigiKey answers "no such product" with a 404, which the client raises as a
# service error: for this measure that is a no-record, not a failure.
NO_RECORD_CODES = {"digikey_no_record"}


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

    def __post_init__(self) -> None:
        self.errors = self.errors or {}
        self.files = self.files or {}
        self.queries = self.queries or {}
        self.manufacturers = self.manufacturers or {}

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
    namespace, and identical part numbers are asked once.
    """
    eligible = eligible_lookup_subjects(folder)

    answers: dict[str, Outcome[list[Evidence]]] = {}
    for _name, _identity, subject in eligible:
        if subject["value"] not in answers:
            answers[subject["value"]] = lookup(subject)

    measures = LookupMeasures(eligible_lines=len(eligible), unique_mpns=len(answers))
    verdicts = Counter()
    error_codes: Counter = Counter()
    for name, identity, subject in eligible:
        answer = answers[subject["value"]]
        confirmed = confirm_manufacturer(identity, answer)
        verdict = _verdict(answer, confirmed)
        verdicts[verdict] += 1
        measures.files.setdefault(name, Counter())[verdict] += 1
        measures.queries[subject["value"]] = verdict
        selected = confirmed["value"]["selected"] if confirmed["value"] else None
        if verdict == "confirmed" and selected and selected.get("namespace"):
            measures.manufacturers[subject["value"]] = selected["namespace"]
        if verdict == "error":
            error_codes.update(i["code"] for i in answer["issues"]
                               if isinstance(i, dict) and i["kind"] == "operational")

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
    # One line per part number, so a live run can be reviewed rather than trusted.
    for verdict in ("confirmed", "conflict", "no_record", "error", "other"):
        for part in sorted(part for part, seen in measures.queries.items() if seen == verdict):
            manufacturer = measures.manufacturers.get(part)
            lines.append(f"  {verdict:<10} {part}" + (f"  ({manufacturer})" if manufacturer else ""))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    folder = Path(parser.parse_args().folder)
    results = measure_corpus(folder)
    width = max((len(r.name) for r in results), default=4)
    print(f"{'file':<{width}}  lines  columns  lookup  resolved  ambiguous  unresolved  unsupported")
    for r in results:
        states = r.states
        print(f"{r.name:<{width}}  {r.lines:>5}  {'yes' if r.columns_accepted else 'no':>7}  "
              f"{r.lookup_lines:>6}  {r.resolved_lines:>8}  {states.get('ambiguous', 0):>9}  "
              f"{states.get('unresolved', 0):>10}  {states.get('unsupported', 0):>11}")
    files = sum(1 for r in results if r.columns_accepted)
    lines = sum(r.lines for r in results)
    lookup = sum(r.lookup_lines for r in results)
    resolved = sum(r.resolved_lines for r in results)
    states = Counter({state: sum(r.states.get(state, 0) for r in results)
                      for state in ("resolved", "ambiguous", "unresolved", "unsupported", "failed")})
    print(f"\nMeasure 1: {files}/{len(results)} files have accepted part-number and manufacturer columns")
    print(f"Measure 2: {lookup}/{lines} BOM Lines can be looked up")
    print(f"Measure 3: {resolved}/{lines} BOM Lines resolve from the BOM's own data")
    print("States: " + ", ".join(f"{state} {count}" for state, count in states.items() if count))
    print("Measure 4: lookup-confirmed identity needs a lookup; see scripts/corpus_lookup_measure.py "
          "(network, opt-in) or tests/test_lookup_confirmed_identity.py (fixtures)")


if __name__ == "__main__":
    main()
