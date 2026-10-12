"""One report from a benchmark results file and a rerun of one model. Offline: no model, no DigiKey.

Run from the repository root with -m:

    python -m scripts.lifecycle.merge_benchmark_results docs/lifecycle/nimble-benchmark-smart-results.json \
        docs/lifecycle/nimble-benchmark-smart-qwen-rerun-results.json rerun \
        docs/lifecycle/nimble-benchmark-smart-merged-report.md --sample tests/data/lifecycle/pcn/benchmark_sample.json

The rerun's rows are added under the names `<model>-<suffix>` (here `qwen-rerun`); nothing of the
first file is replaced, so its failed rows stay in the report. Only the report is written.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from bom_scaffold.lifecycle.benchmark import report_text, with_second_run
from bom_scaffold.lifecycle.benchmark_sample import load_sample
from bom_scaffold.lifecycle.notice_labels import load_labels


FIXTURES = Path(__file__).resolve().parents[2] / "tests/data/lifecycle/pcn"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("suffix")
    parser.add_argument("report", type=Path)
    parser.add_argument("--sample", type=Path, help="score against this sample's labels only")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    args = parser.parse_args(argv)
    labels = load_labels(args.fixtures)
    if args.sample:
        labels = {notice: labels[notice] for notice in load_sample(args.sample).notices}
    merged = with_second_run(json.loads(args.results.read_text(encoding="utf-8")),
                             json.loads(args.second.read_text(encoding="utf-8")), args.suffix)
    args.report.write_text(report_text(merged, labels), encoding="utf-8")
    print(f"Report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
