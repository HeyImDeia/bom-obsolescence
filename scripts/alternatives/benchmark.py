"""The Alternative Finder benchmark, offline, on the recorded part set.

Run from the repository root with -m:
    python -m scripts.alternatives.benchmark
    python -m scripts.alternatives.benchmark --only MC7805CT --name mc7805 --out /tmp/bench
    python -m scripts.alternatives.benchmark --model qwen --model oracle

No network and no model endpoint: DigiKey, Nexar and Qwen are the replay of the
recording in tests/data/alternatives (made with `scripts.alternatives.record`). Each
recorded part runs with no requirements and with every requirement the replacement
checks have a rule for, and with each model variant: none (Python only), qwen (the
recorded answers) and oracle (the original's own values as filters, every part number
in the notice text as successors). All three by default. Writes runs/alternatives/<name>-results.json (for diffing two
runs) and runs/alternatives/<name>-report.md, and refuses to replace an existing
results file without --overwrite.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from bom_scaffold.alternatives.benchmark import VARIANTS, render_report, run_benchmark
from bom_scaffold.alternatives.recording import DATA, FinderRecording, benchmark_parts, load_part_set


RESULTS_FOLDER = Path(__file__).resolve().parents[2] / "runs/alternatives"
NAME = "finder-benchmark"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recording", type=Path, default=DATA, help="the recorded set (default: tests/data/alternatives)")
    parser.add_argument("--parts", type=Path, default=None,
                        help="the part set (default: parts.json and the recorded parts of parts_drawn.json)")
    parser.add_argument("--only", action="append", default=[], metavar="MPN", help="only this part (repeatable)")
    parser.add_argument("--model", action="append", choices=list(VARIANTS), default=[],
                        help="run only this model variant (repeatable; default: all)")
    parser.add_argument("--out", type=Path, default=RESULTS_FOLDER, help="folder for the results and the report")
    parser.add_argument("--name", default=NAME, help=f"file name stem (default {NAME})")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing results file")
    parser.add_argument("--no-labels", action="store_true", help="skip the answer key (labels.json) even when present")
    args = parser.parse_args(argv)

    results_path = args.out / f"{args.name}-results.json"
    report_path = args.out / f"{args.name}-report.md"
    if results_path.exists() and not args.overwrite:
        print(f"{results_path} exists. Give --overwrite, or another --name or --out.", file=sys.stderr)
        return 2
    parts = [
        part for part in (load_part_set(args.parts) if args.parts else benchmark_parts(args.recording))
        if not args.only or part.subject["value"] in args.only
    ]
    if not parts:
        print("No part to run.", file=sys.stderr)
        return 2

    variants = {name: VARIANTS[name] for name in VARIANTS if not args.model or name in args.model}
    labels_path = args.recording / "labels.json"
    labels = None
    if labels_path.exists() and not args.no_labels:
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
    results = run_benchmark(FinderRecording(args.recording), parts, variants=variants, labels=labels)
    args.out.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    report_path.write_text(render_report(results), encoding="utf-8")

    headline = results["headline"]
    print(f"{headline['passed']} of {headline['parts']} at-risk parts have at least one candidate that passed its checks "
          f"(scenario {headline['scenario']}, model {headline['model']}).")
    if results["labelled"]:
        labelled = results["labelled"]["headline"]
        print(f"{labelled['hits']} of {labelled['parts']} at-risk parts get a drop-in or functional replacement "
              f"among the candidates checked ({labelled['with_a_replacement_in_pool']} have one in the pool).")
    if results["not_recorded"]:
        print(f"Not recorded: {len(results['not_recorded'])} parts.")
    print(f"Results: {results_path}\nReport:  {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
