"""Run Student 2's steps on one BOM file and save the outputs.

    python scripts/run_student2.py tests/data/sample_bom_corpus.csv output

Writes three files into the output folder, named after the BOM file:
  <name>_student2_output.json          Output 1 (ingest_bom) and Output 2 (prepare_identity
                                       for every line), exactly as the code returns them; indented.
  <name>_student2_output_compact.json  The same data, one BomLine / identity outcome per line.
  <name>_identity_summary.csv          One row per line: line_id, source_location, state,
                                       selected_mpn, manufacturer, issue_codes.
The files contain no timestamps, so the same input always gives the same files.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity  # noqa: E402

SUMMARY_COLUMNS = ["line_id", "source_location", "state", "selected_mpn", "manufacturer", "issue_codes"]


def _compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _one_item_per_line(input_file: str, ingestion: dict, identities: list) -> str:
    """Valid JSON with every BomLine and every identity outcome on its own line."""
    lines = ingestion["value"]
    value = "null" if lines is None else "[\n" + ",\n".join(_compact(line) for line in lines) + "\n]"
    return (
        f'{{"input_file":{_compact(input_file)},\n'
        f'"output_1_ingest_bom":{{"status":{_compact(ingestion["status"])},"value":{value},'
        f'"issues":{_compact(ingestion["issues"])},"evidence":{_compact(ingestion["evidence"])}}},\n'
        '"output_2_prepare_identity":[\n' + ",\n".join(_compact(o) for o in identities) + "\n]}\n"
    )


def run(bom_path: Path, output_dir: Path) -> tuple[str, list[Path], Counter]:
    ingestion = ingest_bom(str(bom_path))
    identities = [prepare_identity(line, []) for line in ingestion["value"] or []]

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{bom_path.stem}_student2_output.json"
    compact_path = output_dir / f"{bom_path.stem}_student2_output_compact.json"
    csv_path = output_dir / f"{bom_path.stem}_identity_summary.csv"

    with json_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump({"input_file": bom_path.name,
                   "output_1_ingest_bom": ingestion,
                   "output_2_prepare_identity": identities},
                  handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    with compact_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(_one_item_per_line(bom_path.name, ingestion, identities))

    lines = {line["line_id"]: line for line in ingestion["value"] or []}
    states: Counter = Counter()
    # utf-8-sig so Excel shows symbols such as µ and Ω correctly.
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(SUMMARY_COLUMNS)
        for outcome in identities:
            value = outcome["value"]
            if value is None:
                states[outcome["status"]] += 1
                continue
            selected = value["selected"] or {}
            states[value["state"]] += 1
            writer.writerow([
                value["line_id"],
                lines[value["line_id"]]["source_location"],
                value["state"],
                selected.get("value", ""),
                selected.get("namespace") or "",
                ";".join(issue["code"] for issue in outcome["issues"]),
            ])
    return ingestion["status"], [json_path, compact_path, csv_path], states


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bom_file", type=Path, help="BOM file (.csv, .tsv, .xlsx, .xlsm)")
    parser.add_argument("output_dir", type=Path, help="folder for the output files (created if missing)")
    args = parser.parse_args()

    ingestion_status, paths, states = run(args.bom_file, args.output_dir)
    print(f"ingest_bom status: {ingestion_status}")
    print(f"identity states: {dict(states)}")
    for path in paths:
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
