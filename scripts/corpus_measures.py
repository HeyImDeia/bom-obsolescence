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

No network or model calls. Spreadsheet files need openpyxl and python-calamine
(pip install -r requirements.txt); without them those files read as unsupported.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.bom.ingestion import ingest_bom, lookup_subject, prepare_identity  # noqa: E402

CORPUS_DIR = Path(__file__).resolve().parents[1] / "tests" / "data" / "public_boms"
BOM_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"}


@dataclass
class FileMeasures:
    name: str
    lines: int
    columns_accepted: bool
    lookup_lines: int
    resolved_lines: int


def corpus_files(folder: Path = CORPUS_DIR) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in BOM_SUFFIXES)


def measure_file(path: Path) -> FileMeasures:
    lines = ingest_bom(str(path))["value"] or []
    columns_accepted = any(
        {"part_identifier", "manufacturer"} <= {r["field"] for r in line.get("column_roles") or []
                                                if r and r["status"] == "accepted"}
        for line in lines)
    identities = [prepare_identity(line, []) for line in lines]
    lookup_lines = sum(1 for identity in identities if lookup_subject(identity) is not None)
    resolved_lines = sum(1 for identity in identities
                         if identity["value"] and identity["value"]["state"] == "resolved")
    return FileMeasures(path.name, len(lines), columns_accepted, lookup_lines, resolved_lines)


def measure_corpus(folder: Path = CORPUS_DIR) -> list[FileMeasures]:
    return [measure_file(path) for path in corpus_files(folder)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    folder = Path(parser.parse_args().folder)
    results = measure_corpus(folder)
    width = max((len(r.name) for r in results), default=4)
    print(f"{'file':<{width}}  lines  columns  lookup  resolved")
    for r in results:
        print(f"{r.name:<{width}}  {r.lines:>5}  {'yes' if r.columns_accepted else 'no':>7}  "
              f"{r.lookup_lines:>6}  {r.resolved_lines:>8}")
    files = sum(1 for r in results if r.columns_accepted)
    lines = sum(r.lines for r in results)
    lookup = sum(r.lookup_lines for r in results)
    resolved = sum(r.resolved_lines for r in results)
    print(f"\nMeasure 1: {files}/{len(results)} files have accepted part-number and manufacturer columns")
    print(f"Measure 2: {lookup}/{lines} BOM Lines can be looked up")
    print(f"Measure 3: {resolved}/{lines} BOM Lines resolve from the BOM's own data")


if __name__ == "__main__":
    main()
