"""Build the answer key, tests/data/alternatives/labels.json, from the recording.

Run from the repository root with -m:
    python -m scripts.alternatives.labels
    python -m scripts.alternatives.labels --check

Offline: no network and no model. Every part in the recording gets its Labelled
Candidates (`bom_scaffold.alternatives.labels`): the pool of every part any source
returned, each graded by the rule and given its tier. Corrections never go into
labels.json by hand; put them in label_overrides.json beside it, each with a reason:
    [{"part": "MC7805CT", "mpn": "LM7812CT", "grade": "functional", "reason": "..."}]

A pool candidate with no recorded ProductDetails is graded unknown and listed as a
gap; `python -m scripts.alternatives.record --labels` fills those in. --check
rebuilds and fails if the committed labels.json is out of date.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from bom_scaffold.alternatives.labels import build_labels
from bom_scaffold.alternatives.recording import DATA, FinderRecording, benchmark_parts, dumps, load_part_set


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recording", type=Path, default=DATA, help="the recorded set (default: tests/data/alternatives)")
    parser.add_argument("--parts", type=Path, default=None,
                        help="the part set (default: parts.json and the recorded parts of parts_drawn.json)")
    parser.add_argument("--check", action="store_true", help="fail if labels.json differs from a fresh build")
    args = parser.parse_args(argv)

    overrides_path = args.recording / "label_overrides.json"
    overrides = json.loads(overrides_path.read_text(encoding="utf-8")) if overrides_path.exists() else []
    parts = load_part_set(args.parts) if args.parts else benchmark_parts(args.recording)
    labels = build_labels(FinderRecording(args.recording), parts, overrides)
    text = dumps(labels) + "\n"
    path = args.recording / "labels.json"
    if args.check:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            print(f"{path} is out of date: run python -m scripts.alternatives.labels", file=sys.stderr)
            return 1
        print(f"{path} is up to date.")
        return 0
    path.write_text(text, encoding="utf-8")

    summary = labels["summary"]
    print(f"{summary['parts']} parts; {summary['parts_with_a_drop_in']} with a drop-in, "
          f"{summary['parts_with_a_replacement']} with a drop-in or functional replacement.")
    for tier, grades in summary["by_tier"].items():
        print(f"  {tier:14} " + ", ".join(f"{grade} {count}" for grade, count in grades.items()))
    print(f"Conflicts: {summary['conflicts']}; gaps (no ProductDetails recorded): {summary['gaps']}.")
    print(f"Labels: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
