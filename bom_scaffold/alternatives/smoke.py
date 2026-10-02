"""Run the Alternative Finder against one part and print a readable trace.

    python -m bom_scaffold.alternatives.smoke --mpn CC2400-RTB1 --manufacturer "Texas Instruments"

Nothing reaches the network unless ``--live`` is given (or ``W4_LIVE_CALLS`` is
already set), and the model is optional: with ``--no-model``, or with the
endpoint down, every candidate still arrives with a Python template reason and
an operational issue saying why.

One part per call. This command does not read a BOM.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from .finder import build_sources, invoke_alternative_finder
from ..contracts import AlternativeSearchRequest
from ..clients.model_client import ModelClientError, OpenAICompatibleClient
from .cache import W4Cache, default_cache_path


def build_request(
    mpn: str, manufacturer: str, requirements: list[str], questions: list[str]
) -> AlternativeSearchRequest:
    """The request W1 would assemble, for one already-resolved identity."""
    original = {"kind": "mpn", "value": mpn, "namespace": manufacturer}
    return {
        "original": original,
        "lifecycle": {
            "status": "not_attempted",
            "value": None,
            "issues": [],
            "evidence": [],
        },
        "context": {
            "scope": "W4 smoke run",
            "requirements": requirements,
            "source_notes": "Requirements typed on the command line.",
        },
        "known_specifications": [],
        "questions": questions,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bom_scaffold.alternatives.smoke",
        description="Run W4's Alternative Finder for one part and show the trace.",
    )
    parser.add_argument("--mpn", required=True, help="exact manufacturer part number")
    parser.add_argument("--manufacturer", required=True, help="the part's manufacturer")
    parser.add_argument(
        "--requirement",
        action="append",
        default=[],
        dest="requirements",
        help="an application requirement; repeatable",
    )
    parser.add_argument(
        "--question",
        action="append",
        default=[],
        dest="questions",
        help="a question to carry into the result; repeatable",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="allow network calls (sets W4_LIVE_CALLS for this run)",
    )
    parser.add_argument(
        "--sandbox",
        dest="sandbox",
        action="store_true",
        default=None,
        help="force the DigiKey sandbox host",
    )
    parser.add_argument(
        "--production",
        dest="sandbox",
        action="store_false",
        help="force the DigiKey production host",
    )
    parser.add_argument(
        "--no-model",
        action="store_true",
        help="skip the model; every reason comes from a Python template",
    )
    parser.add_argument(
        "--cache",
        default=None,
        help="cache database to use (default: W4_CACHE_PATH or w4_cache.sqlite3)",
    )
    args = parser.parse_args(argv)

    if args.live:
        os.environ["W4_LIVE_CALLS"] = "true"
    if args.sandbox is not None:
        os.environ["DIGIKEY_SANDBOX"] = "true" if args.sandbox else "false"

    cache_path = args.cache or str(default_cache_path())
    trace: list[str] = []
    with W4Cache(cache_path) as cache:
        sources, source_issues = build_sources(cache)
        model, model_note = _model(args.no_model)

        print(f"cache:    {cache_path}")
        print(f"digikey:  {sources.digikey.base_url if sources.digikey else 'not configured'}")
        print(f"nexar:    {'configured' if sources.nexar else 'not configured'}")
        print(f"model:    {model_note}")
        print(f"live:     {os.getenv('W4_LIVE_CALLS', 'off')}")
        for issue in source_issues:
            print(f"  source issue: {issue['code']}: {issue['message']}")

        request = build_request(
            args.mpn, args.manufacturer, args.requirements, args.questions
        )
        outcome = invoke_alternative_finder(
            request, sources=sources, model=model, cache=cache, trace=trace
        )

    _report(outcome, trace)
    return 0 if outcome["status"] in {"complete", "partial"} else 1


def _model(disabled: bool) -> tuple[Any | None, str]:
    if disabled:
        return None, "disabled by --no-model"
    try:
        client = OpenAICompatibleClient.from_environment()
    except ModelClientError as exc:
        return None, f"not configured ({exc.code})"
    return client, f"{client.model} at {client.base_url}"


def _report(outcome: dict, trace: list[str]) -> None:
    print("\nstages")
    for line in trace:
        print(f"  {line}")

    print(f"\nstatus: {outcome['status']}")
    value = outcome["value"]
    if value is None:
        print("  no result value")
    else:
        candidates = value["candidates"]
        print(f"candidates: {len(candidates)}")
        for index, candidate in enumerate(candidates, start=1):
            proposed = candidate["proposed"]
            print(
                f"\n  {index}. {proposed['value']}"
                f"  ({proposed.get('namespace') or 'manufacturer unknown'})"
                f"  [{candidate['candidate_id']}]"
            )
            print(f"     {candidate['reason']}")
            gaps = value["missing_information"].get(candidate["candidate_id"]) or []
            if gaps:
                print(f"     missing: {', '.join(gaps)}")
            print(f"     evidence: {len(candidate['evidence_ids'])} records")
        if value["unresolved_questions"]:
            print("\nunresolved questions")
            for question in value["unresolved_questions"]:
                print(f"  - {question}")

    print(f"\nevidence records: {len(outcome['evidence'])}")
    print(f"issues: {len(outcome['issues'])}")
    for issue in outcome["issues"]:
        print(f"  [{issue['kind']}] {issue['code']} ({issue['scope']})")
        print(f"      {issue['message']}")


if __name__ == "__main__":
    sys.exit(main())
