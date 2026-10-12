"""Opt-in benchmark: Nimble against Qwen as the Evidence Researcher, on the recorded notices.

Run from the repository root with -m. Never part of the offline unit suite.

    python -m scripts.lifecycle.nimble_benchmark --dry-run
        Fake models, no endpoint. Writes nimble-benchmark-dry-run-results.json and
        nimble-benchmark-dry-run-report.md to a new temporary folder (or to --out).

    python -m scripts.lifecycle.nimble_benchmark
        The real run. Needs Nimble on Ollama at --nimble-url and Qwen on vLLM at --qwen-url
        (both loopback forwards). Writes docs/lifecycle/nimble-benchmark-results.json and
        docs/lifecycle/nimble-benchmark-report.md, and refuses to replace an existing
        results file unless --overwrite is given.

DigiKey is never called: lookups, change-notice lists and notice texts are replayed from
--fixtures. Requests go to one model at a time: a reference pass that answers from the
labels, then one warm-up call and every Nimble request, then every Qwen request. The
results file is rewritten every --save-every seconds, at the end, and when the run stops on
an error or Ctrl-C, so a run that is broken off keeps what it measured; a killed process
loses at most that interval. Writing is outside every measured time. --models nimble (or qwen) runs one model only; give it its
own --name, because one run writes one results file.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

from bom_scaffold.clients.model_client import (
    DECISION_BASE_URL, DECISION_MODEL, DECISION_TIMEOUT_SECONDS, DEFAULT_BASE_URL, DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS, DecisionModelClient, OpenAICompatibleClient,
)
from bom_scaffold.lifecycle.benchmark import FakeNimble, FakeQwen, report_text, run_benchmark, warm_up
from bom_scaffold.lifecycle.benchmark_sample import estimate, load_sample, sample_problems
from bom_scaffold.lifecycle.notice_labels import load_labels
from bom_scaffold.lifecycle.notice_recording import NoticeFixtures


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/data/lifecycle/pcn"
RESULTS_FOLDER = ROOT / "docs/lifecycle"
NAME = "nimble-benchmark"


def body_field(text: str) -> tuple[str, Any]:
    key, separator, value = text.partition("=")
    if not separator or not key:
        raise argparse.ArgumentTypeError("write KEY=JSON, for example options={\"num_ctx\":8192}")
    try:
        return key, json.loads(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"the value of {key} is not JSON") from exc


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="fake models; no endpoint is contacted")
    parser.add_argument("--runs", type=int, default=3, help="runs per model (default 3)")
    parser.add_argument("--models", default="nimble,qwen", help="which models to run, comma separated (default both)")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES, help="the recorded set with its labels.json")
    parser.add_argument("--out", type=Path, help="folder for the results and the report "
                        "(default docs/lifecycle; a new temporary folder for a dry run)")
    parser.add_argument("--name", help=f"file name stem (default {NAME}, or {NAME}-dry-run)")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing results file")
    parser.add_argument("--save-every", type=float, default=30.0, metavar="SECONDS",
                        help="rewrite the results file at most this often during the run (default 30)")
    parser.add_argument("--only", action="append", metavar="MPN", help="only this part and its notices (repeatable)")
    parser.add_argument("--sample", type=Path, metavar="FILE",
                        help="a sample file (tests/data/lifecycle/pcn/benchmark_sample.json): only its notices at "
                             "notice level, each asked once, and only its parts at part level")
    parser.add_argument("--budget-minutes", type=float, metavar="N",
                        help="start nothing new once N minutes have passed; what is left is saved as 'time budget'. "
                             "The models then take turns inside each run instead of one after the other")
    parser.add_argument("--gate", action="store_true",
                        help="part level: skip research for a clean Active part, as research_if_needed does")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today(),
                        help="the date assess_lifecycle reasons from (default today)")
    parser.add_argument("--nimble-url", default=DECISION_BASE_URL)
    parser.add_argument("--nimble-model", default=DECISION_MODEL)
    parser.add_argument("--nimble-timeout", type=float, default=DECISION_TIMEOUT_SECONDS,
                        help="seconds per call (default 60)")
    parser.add_argument("--nimble-keep-alive", default="30m", help="how long Ollama keeps the model loaded")
    parser.add_argument("--nimble-body", action="append", type=body_field, default=[], metavar="KEY=JSON",
                        help="a further field of every Nimble request, for Ollama options (repeatable)")
    parser.add_argument("--warm-up-timeout", type=float, default=600.0,
                        help="seconds for the one warm-up call (default 600; 0 for no warm-up)")
    parser.add_argument("--qwen-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--qwen-model", default=DEFAULT_MODEL)
    parser.add_argument("--qwen-timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS,
                        help="seconds per call (default 120, the most the client allows)")
    args = parser.parse_args(argv)
    args.models = [name.strip() for name in args.models.split(",") if name.strip()]
    if args.runs < 1 or not args.models or set(args.models) - {"nimble", "qwen"}:
        parser.error("--runs must be at least 1 and --models a list of nimble and qwen")
    if args.sample and args.only:
        parser.error("--sample names its own parts; do not give --only with it")
    if args.budget_minutes is not None and args.budget_minutes <= 0:
        parser.error("--budget-minutes must be more than 0")
    return args


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    name = args.name or (f"{NAME}-dry-run" if args.dry_run else NAME)
    folder = args.out or (Path(tempfile.mkdtemp(prefix=f"{NAME}-dry-run-")) if args.dry_run else RESULTS_FOLDER)
    results_path, report_path = folder / f"{name}-results.json", folder / f"{name}-report.md"
    if results_path.exists() and not args.overwrite:
        print(f"{results_path} exists. Give --overwrite, or another --name or --out.", file=sys.stderr)
        return 2
    folder.mkdir(parents=True, exist_ok=True)
    fixtures, labels = NoticeFixtures(args.fixtures), load_labels(args.fixtures)
    sample = load_sample(args.sample) if args.sample else None
    if sample:
        problems = sample_problems(sample, labels, fixtures)
        if problems:
            print(f"{args.sample}: " + "; ".join(problems), file=sys.stderr)
            return 2
        cost = estimate(sample, labels, fixtures, runs=args.runs)
        print(f"Sample: {len(sample.notices)} notices, {len(sample.parts)} parts; estimated model time for "
              f"{args.runs} runs of both models: {cost['total_minutes']} minutes (assumed timings, not measured).",
              flush=True)
    extra = dict(args.nimble_body)
    meta: dict[str, Any] = {"dry_run": args.dry_run, "models": args.models,
                            "started_at": datetime.now(timezone.utc).isoformat(),
                            "sample": str(args.sample) if args.sample else None,
                            "budget_minutes": args.budget_minutes}
    nimble: Any = None
    qwen: Any = None
    first_call: Any = None
    if "nimble" in args.models:
        if args.dry_run:
            nimble = FakeNimble()
        else:
            nimble = DecisionModelClient(args.nimble_url, args.nimble_model, args.nimble_timeout,
                                         args.nimble_keep_alive, extra)
            loader = DecisionModelClient(args.nimble_url, args.nimble_model, args.warm_up_timeout or 1.0,
                                         args.nimble_keep_alive, extra)
            meta["nimble"] = {"url": args.nimble_url, "model": args.nimble_model, "timeout": args.nimble_timeout,
                              "keep_alive": args.nimble_keep_alive, "body": extra,
                              "warm_up_timeout": args.warm_up_timeout}
        if args.warm_up_timeout:
            first_call = (lambda: warm_up(nimble)) if args.dry_run else (lambda: warm_up(loader))
    if "qwen" in args.models:
        if args.dry_run:
            qwen = FakeQwen()
        else:
            qwen = OpenAICompatibleClient(args.qwen_url, args.qwen_model, timeout_seconds=args.qwen_timeout)
            meta["qwen"] = {"url": args.qwen_url, "model": args.qwen_model, "timeout": args.qwen_timeout}

    seen = [0, 0]
    latest: dict[str, Any] = {}
    written = [time.monotonic()]

    def write(results: dict[str, Any]) -> None:
        results_path.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
        written[0] = time.monotonic()

    def checkpoint(results: dict[str, Any]) -> None:
        latest["results"] = results
        if time.monotonic() - written[0] >= args.save_every:
            write(results)
        counts = [len(results["notice_answers"]), len(results["part_results"])]
        if counts != seen:
            last = results["notice_answers" if counts[0] != seen[0] else "part_results"][-1]
            seen[:] = counts
            print(f"{counts[0]:4} notice answers {counts[1]:4} part results   "
                  f"{last.get('model') or last.get('runner')} run {last['run']} "
                  f"{last.get('notice') or last.get('part')} {last.get('error') or ''}", flush=True)

    try:
        results = run_benchmark(
            fixtures, labels, nimble=nimble, qwen=qwen, runs=args.runs,
            qwen_model=None if args.dry_run else args.qwen_model, now=meta["started_at"], today=args.today,
            warm_up=first_call, gate=args.gate, parts=list(sample.parts) if sample else args.only, meta=meta,
            checkpoint=checkpoint, notices=list(sample.notices) if sample else None,
            budget_seconds=None if args.budget_minutes is None else args.budget_minutes * 60)
    except BaseException:
        if "results" in latest:  # Broken off: keep what was measured.
            write(latest["results"])
            print(f"Stopped. Results so far: {results_path}", file=sys.stderr)
        raise
    results["meta"]["finished_at"] = datetime.now(timezone.utc).isoformat()
    write(results)
    if sample:  # The report is about the sample: the other labelled notices were never meant to be asked.
        labels = {notice: labels[notice] for notice in sample.notices}
    report_path.write_text(report_text(results, labels), encoding="utf-8")
    failed = sum(1 for row in results["notice_answers"] + results["part_results"] if row.get("error"))
    print(f"Results: {results_path}\nReport:  {report_path}\nRows with an error: {failed}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
