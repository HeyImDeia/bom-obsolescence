"""Opt-in drift experiment: does Ollama's prompt cache move Nimble's answers from run to run?

Run from the repository root with -m. Never part of the offline unit suite.

    python -m scripts.lifecycle.nimble_drift --dry-run
        A fake model whose answers depend on the request before, unless the cache is "off".
        Writes nimble-drift-dry-run-results.json to a new temporary folder (or to --out).

    python -m scripts.lifecycle.nimble_drift
        The real run. Needs Nimble on Ollama at --nimble-url (a loopback forward). Writes
        runs/lifecycle/nimble-drift-results.json and prints the report.

The same category question is asked about ten labelled real notices (end of life, design
change, routine, a passing mention of discontinuance, the reinstatement). Per setting there
are four passes: fixed order, shuffled, fixed again, shuffled differently. A setting is a
set of further request fields (see --setting). The report gives, per setting and notice,
whether the category flipped and the largest difference in any category's probability,
then names the stable setting and the --nimble-body arguments for the benchmark.

Which request field switches the prompt cache off is not documented for /v1/systemone
(Ollama's API page, read 2026-10-12, has none). The default settings try the two likely
spellings, llama.cpp's `cache_prompt`, at the top level and inside `options`. A field the
server ignores gives the same spread as the default: that is the sign it does nothing.
The response's `usage` is saved with every answer in case it reports cached tokens.

About 120 requests of 1 to 2 seconds: 2 to 4 minutes of model time after the warm-up.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import sys
import tempfile
import time
from typing import Any, Callable, Sequence

from bom_scaffold.clients.model_client import (
    DECISION_BASE_URL, DECISION_MODEL, DECISION_TIMEOUT_SECONDS, DecisionModelClient, ModelClientError, _post_json,
)
from bom_scaffold.lifecycle.benchmark import WARM_UP_QUESTIONS, WARM_UP_STATE, notice_groups
from bom_scaffold.lifecycle.notice_labels import load_labels
from bom_scaffold.lifecycle.notice_recording import NoticeFixtures
from bom_scaffold.lifecycle.pcn_classifier import CATEGORIES, NIMBLE_CATEGORY_QUESTION, NIMBLE_CRITERIA


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/data/lifecycle/pcn"
RESULTS_FOLDER = ROOT / "runs/lifecycle"
NAME = "nimble-drift"
# Three end-of-life notices, two design changes (the 2025 one was the close call on the T4),
# three routine ones, a passing mention of discontinuance, and the reinstatement.
NOTICES = ("PCN20171214001", "PD16004", "xcn11010", "PCN20260326003.1", "PCN20250212004.1",
           "PCN20210114000.1", "DSNO-17TVWI575-Final", "AMS-23-14285", "JAON-13YWCO205", "PCN20151204003A")
ORDERS = ("fixed", "shuffled", "fixed", "shuffled")
# name -> further request fields. "default" is what the benchmark sends when given no --nimble-body.
SETTINGS: dict[str, dict[str, Any]] = {
    "default": {},
    "cache_prompt_top": {"cache_prompt": False},
    "cache_prompt_options": {"options": {"cache_prompt": False}},
}
QUESTION = {"category": {"type": "choice", "instructions": NIMBLE_CATEGORY_QUESTION, "criteria": dict(NIMBLE_CRITERIA)}}
Ask = Callable[[Any, dict[str, Any], dict[str, Any]], dict[str, Any]]  # (state, questions, body) -> the response


# ------------------------------------------------------------------ the spread (pure)

def spread(answers: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per setting: how far the answers about one notice lie apart over its passes.

    `answers` are rows with `setting`, `notice`, `order`, `choice` and `probabilities`; rows
    with an `error` are counted and left out. For each notice: the choices seen (more than one
    is a flip) and the largest difference in one category's probability between any two
    passes, also for the fixed-order passes alone. For the setting: the number of notices
    that flipped and the largest of those differences.
    """
    report: dict[str, dict[str, Any]] = {}
    for row in answers:
        setting = report.setdefault(row["setting"], {"notices": {}, "errors": 0})
        if row.get("error"):
            setting["errors"] += 1
            continue
        setting["notices"].setdefault(row["notice"], []).append(row)
    for setting in report.values():
        for notice, rows in setting["notices"].items():
            setting["notices"][notice] = {
                "answers": len(rows), "choices": sorted({row["choice"] for row in rows}),
                "largest_difference": _largest_difference(rows),
                "largest_difference_fixed_order": _largest_difference([r for r in rows if r["order"] == "fixed"]),
            }
        measured = setting["notices"].values()
        setting["flips"] = sum(1 for notice in measured if len(notice["choices"]) > 1)
        setting["largest_difference"] = max((notice["largest_difference"] for notice in measured), default=0.0)
        setting["largest_difference_fixed_order"] = max(
            (notice["largest_difference_fixed_order"] for notice in measured), default=0.0)
    return report


def _largest_difference(rows: Sequence[dict[str, Any]]) -> float:
    categories = {category for row in rows for category in row["probabilities"]}
    return round(max((max(row["probabilities"].get(category, 0.0) for row in rows)
                      - min(row["probabilities"].get(category, 0.0) for row in rows)
                      for category in categories), default=0.0), 4)


def stable_setting(report: dict[str, dict[str, Any]]) -> str | None:
    """The setting without errors that has the fewest flips, then the smallest spread; the first listed on a tie."""
    usable = [name for name, setting in report.items() if not setting["errors"] and setting["notices"]]
    return min(usable, key=lambda name: (report[name]["flips"], report[name]["largest_difference"]), default=None)


def body_arguments(body: dict[str, Any]) -> str:
    """The --nimble-body arguments of `nimble_benchmark` that send these request fields."""
    return " ".join(f"--nimble-body '{key}={json.dumps(value, separators=(',', ':'))}'"
                    for key, value in body.items()) or "(no --nimble-body)"


def render(report: dict[str, dict[str, Any]], settings: dict[str, dict[str, Any]]) -> str:
    lines = ["| setting | request fields | flips | largest difference | fixed order only | errors |",
             "|---|---|---|---|---|---|"]
    for name, setting in report.items():
        lines.append(f"| {name} | `{json.dumps(settings.get(name, {}))}` | {setting['flips']} | "
                     f"{setting['largest_difference']:.4f} | {setting['largest_difference_fixed_order']:.4f} | "
                     f"{setting['errors']} |")
    for name, setting in report.items():
        lines += ["", f"{name}:", "", "| notice | choices | largest difference | fixed order only |", "|---|---|---|---|"]
        lines += [f"| {notice} | {', '.join(found['choices'])} | {found['largest_difference']:.4f} | "
                  f"{found['largest_difference_fixed_order']:.4f} |" for notice, found in setting["notices"].items()]
    best = stable_setting(report)
    lines.append("")
    if best is None:
        lines.append("No setting ran without errors; nothing can be recommended.")
    else:
        same = [name for name in report if name != best and not report[name]["errors"]
                and (report[name]["flips"], report[name]["largest_difference"])
                == (report[best]["flips"], report[best]["largest_difference"])]
        lines.append(f"Stable setting: {best}. Benchmark argument: {body_arguments(settings.get(best, {}))}")
        if same:
            lines.append(f"Same spread as {', '.join(same)}: a field with the default's spread probably does nothing.")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ the run

def states(folder: Path, notice_ids: Sequence[str], now: str) -> dict[str, dict[str, str]]:
    """notice id -> the state the classifier sends for it (title and excerpt)."""
    labels = load_labels(folder)
    wanted = {notice_id: labels[notice_id] for notice_id in notice_ids}
    found = {notice_id: {"title": notice.title, "text": notice.excerpt or ""}
             for _, group in notice_groups(NoticeFixtures(folder), wanted, now) for notice_id, notice in group}
    return {notice_id: found[notice_id] for notice_id in notice_ids}


def run(ask: Ask, notice_states: dict[str, dict[str, str]], settings: dict[str, dict[str, Any]], *, seed: int = 39,
        orders: Sequence[str] = ORDERS, timer: Callable[[], float] = time.perf_counter,
        progress: Callable[[dict[str, Any]], Any] | None = None) -> list[dict[str, Any]]:
    """Every pass of every setting; one row per request, a failed request as a row with `error`."""
    answers = []
    for name, body in settings.items():
        shuffler = random.Random(seed)  # The same orders under every setting.
        for number, order in enumerate(orders, start=1):
            ids = list(notice_states)
            if order == "shuffled":
                shuffler.shuffle(ids)
            for position, notice_id in enumerate(ids):
                row: dict[str, Any] = {"setting": name, "pass": number, "order": order, "position": position,
                                       "notice": notice_id}
                started = timer()
                try:
                    response = ask(notice_states[notice_id], QUESTION, body)
                    answer = response["answers"]["category"]
                    row.update(choice=answer["choice"], probabilities=dict(answer["probabilities"]),
                               usage=response.get("usage"))
                except (ModelClientError, KeyError, TypeError) as exc:
                    row["error"] = getattr(exc, "code", type(exc).__name__)
                row["seconds"] = round(timer() - started, 3)
                answers.append(row)
                if progress:
                    progress(row)
    return answers


class FakeCachedNimble:
    """Dry-run model: an answer leans on the request before it, unless a `cache_prompt: false` field is sent."""
    def __init__(self) -> None:
        self.previous = ""

    def __call__(self, state: Any, questions: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        off = body.get("cache_prompt") is False
        lean = 0.0 if off else (sum(map(ord, self.previous)) % 9) / 100
        self.previous = state["text"]
        first, second = ("end_of_life", "routine_change") if "iscontinu" in state["text"] else (
            "routine_change", "design_or_part_change")
        top = round(0.52 - lean, 4)
        shares: dict[str, float] = {category: 0.0 for category in CATEGORIES}
        shares.update({first: top, second: round(1 - top, 4)})
        return {"answers": {"category": {"type": "choice", "choice": max(shares, key=lambda c: shares[c]),
                                         "probabilities": shares}}, "usage": {"fake": True}}


def setting_argument(text: str) -> tuple[str, dict[str, Any]]:
    name, separator, value = text.partition("=")
    try:
        body = json.loads(value) if separator else None
    except ValueError:
        body = None
    if not name or not isinstance(body, dict):
        raise argparse.ArgumentTypeError('write NAME=JSON-OBJECT, for example off={"cache_prompt":false}')
    return name, body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="a fake model; no endpoint is contacted")
    parser.add_argument("--setting", action="append", type=setting_argument, metavar="NAME=JSON",
                        help="a setting to compare: a name and its further request fields (repeatable; "
                             "replaces the built-in ones: " + ", ".join(SETTINGS) + ")")
    parser.add_argument("--passes", type=int, default=len(ORDERS), help="passes per setting, fixed and shuffled "
                        "in turn (default 4)")
    parser.add_argument("--seed", type=int, default=39, help="seed of the shuffled orders")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--out", type=Path, help="folder for the results (default runs/lifecycle; a new temporary "
                        "folder for a dry run)")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing results file")
    parser.add_argument("--nimble-url", default=DECISION_BASE_URL)
    parser.add_argument("--nimble-model", default=DECISION_MODEL)
    parser.add_argument("--nimble-timeout", type=float, default=DECISION_TIMEOUT_SECONDS)
    parser.add_argument("--nimble-keep-alive", default="30m")
    parser.add_argument("--warm-up-timeout", type=float, default=600.0, help="0 for no warm-up call")
    args = parser.parse_args(argv)
    settings = dict(args.setting) if args.setting else dict(SETTINGS)
    name = f"{NAME}-dry-run" if args.dry_run else NAME
    folder = args.out or (Path(tempfile.mkdtemp(prefix=f"{NAME}-dry-run-")) if args.dry_run else RESULTS_FOLDER)
    path = folder / f"{name}-results.json"
    if path.exists() and not args.overwrite:
        print(f"{path} exists. Give --overwrite or another --out.", file=sys.stderr)
        return 2
    folder.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    meta: dict[str, Any] = {"dry_run": args.dry_run, "started_at": started_at, "notices": list(NOTICES),
                            "settings": settings, "passes": args.passes, "seed": args.seed}
    ask: Ask
    if args.dry_run:
        ask = FakeCachedNimble()
    else:
        url = args.nimble_url.rstrip("/")
        DecisionModelClient(url, args.nimble_model, args.nimble_timeout)  # Refuses a non-loopback http address.
        headers = {"Content-Type": "application/json", "Accept": "application/json"}

        def ask(state: Any, questions: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
            return _post_json(f"{url}/v1/systemone", {**body, "model": args.nimble_model, "state": state,
                                                      "questions": questions, "keep_alive": args.nimble_keep_alive},
                              headers, args.nimble_timeout)

        meta["nimble"] = {"url": url, "model": args.nimble_model, "timeout": args.nimble_timeout,
                          "keep_alive": args.nimble_keep_alive}
        if args.warm_up_timeout:
            begun = time.perf_counter()
            DecisionModelClient(url, args.nimble_model, args.warm_up_timeout, args.nimble_keep_alive)(
                WARM_UP_STATE, WARM_UP_QUESTIONS)
            meta["warm_up_seconds"] = round(time.perf_counter() - begun, 1)
            print(f"Warm-up: {meta['warm_up_seconds']} s", flush=True)
    orders = [ORDERS[index % len(ORDERS)] for index in range(args.passes)]
    answers = run(ask, states(args.fixtures, NOTICES, started_at), settings, seed=args.seed, orders=orders,
                  progress=lambda row: print(f"{row['setting']:22} pass {row['pass']} {row['notice']:24} "
                                             f"{row.get('choice') or row.get('error')} {row['seconds']}s", flush=True))
    report = spread(answers)
    meta["finished_at"] = datetime.now(timezone.utc).isoformat()
    meta["model_seconds"] = round(sum(row["seconds"] for row in answers), 1)
    path.write_text(json.dumps({"meta": meta, "spread": report, "answers": answers}, indent=1) + "\n", encoding="utf-8")
    print("\n" + render(report, settings))
    print(f"Model time: {meta['model_seconds']} s. Results: {path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
