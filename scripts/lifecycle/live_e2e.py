"""Opt-in live end-to-end run: lookup_lifecycle -> Evidence Researcher (Qwen) -> assess_lifecycle.

Run from the repository root with -m, e.g.
    python -m scripts.lifecycle.live_e2e scripts/lifecycle/parts20.json results.json

Never part of the offline unit suite. Needs vLLM serving Qwen at --base-url and the
DigiKey credentials and user login. Every part costs one change-notice call (the
endpoint allows 50 per window), so --runs multiplies that. By default the researcher
runs on every part, as in the September runs (docs/lifecycle/benchmark.md); --gate
uses research_if_needed, which skips it for a clean Active part like the real flow.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import time
import traceback
from typing import Any

from bom_scaffold.lifecycle import (
    assess_lifecycle, configure_evidence_researcher, invoke_evidence_researcher, lookup_lifecycle,
)
from bom_scaffold.lifecycle import digikey
from bom_scaffold.lifecycle.evidence_researcher import EvidenceResearcher
from bom_scaffold.clients.model_client import OpenAICompatibleClient
# The lookup's client, so lookup and research share one change-notice call per part.
from bom_scaffold.lifecycle.service import _RESEARCH_QUESTIONS, _default_digikey_client, research_if_needed
from bom_scaffold.lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources


SPACING_SECONDS = 1.2
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_TRIES = 4
rate_limit_retries = 0


def throttle_digikey() -> None:
    """Space DigiKey calls and wait out a rate limit instead of failing the part."""
    original = digikey.DigiKeyClient._request_json
    last = [0.0]

    def throttled(self: digikey.DigiKeyClient, *args: Any, **kwargs: Any) -> Any:
        global rate_limit_retries
        for attempt in range(RATE_LIMIT_TRIES):
            time.sleep(max(0.0, SPACING_SECONDS - (time.monotonic() - last[0])))
            last[0] = time.monotonic()
            try:
                return original(self, *args, **kwargs)
            except digikey.DigiKeyError as exc:
                if exc.code != "digikey_rate_limited" or attempt == RATE_LIMIT_TRIES - 1:
                    raise
                rate_limit_retries += 1
                time.sleep(RATE_LIMIT_WAIT_SECONDS)
        raise AssertionError("unreachable")

    digikey.DigiKeyClient._request_json = throttled  # type: ignore[method-assign]


def crash(exc: Exception) -> dict[str, Any]:
    return {"status": "CRASH", "value": None, "evidence": [],
            "issues": [{"code": type(exc).__name__, "message": str(exc)[:300]}]}


def run_part(part: dict[str, Any], gate: bool, today: date) -> dict[str, Any]:
    subject = part["subject"]
    started = time.monotonic()
    record: dict[str, Any] = {"part": subject["value"], "expected": part.get("expect")}
    lookup: Any
    research: Any
    final: Any
    try:
        lookup = lookup_lifecycle(subject)
        if gate:
            research = research_if_needed(subject, lookup)
        else:
            research = invoke_evidence_researcher({
                "subject": subject, "lookup": lookup,
                "known_evidence": lookup["evidence"], "questions": list(_RESEARCH_QUESTIONS),
            })
        final = assess_lifecycle(subject, lookup, research, today=today)
    except Exception as exc:  # A live driver records the crash and moves on.
        final = lookup = research = crash(exc)
        record["traceback"] = traceback.format_exc()[-600:]
    value = final["value"] or {}
    found: dict[str, Any] = research["value"] or {}
    record.update(
        seconds=round(time.monotonic() - started, 1),
        lookup=lookup["status"], lookup_issues=[i["code"] for i in lookup["issues"]],
        research=research["status"], research_issues=[i["code"] for i in research["issues"]],
        research_conflicts=found.get("conflicts"), research_missing=found.get("missing_information"),
        research_mismatch=found.get("identity_mismatches"),
        pcn_classifications=[c["category"] for c in found.get("pcn_classifications", [])],
        evidence_count=len(final["evidence"]),
        assess=final["status"], label=value.get("lifecycle_label"), risk=value.get("risk_summary"),
        state=value.get("state"), explanation=value.get("explanation"),
        issues=[i["code"] for i in final["issues"]],
        issue_messages=[i["message"][:200] for i in final["issues"]],
    )
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parts", type=Path, help="JSON list of {subject, expect}, e.g. parts20.json")
    parser.add_argument("output", type=Path, help="results JSON, rewritten after every part")
    parser.add_argument("--runs", type=int, default=1, choices=range(1, 4))
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--gate", action="store_true", help="skip research for a clean Active part")
    args = parser.parse_args()
    parts = json.loads(args.parts.read_text(encoding="utf-8"))

    throttle_digikey()
    model = OpenAICompatibleClient(args.base_url, timeout_seconds=120)
    source = DigiKeyLifecycleSources(_default_digikey_client())
    configure_evidence_researcher(
        EvidenceResearcher(model, source, DIGIKEY_SOURCE_HOSTS, model=model.model)
    )
    today = date.today()
    results: list[dict[str, Any]] = []
    try:
        for run in range(args.runs):
            for part in parts:
                record = {"run": run, **run_part(part, args.gate, today)}
                results.append(record)
                print(f"r{run} {record['part']:22} L={record['lookup']:8} R={record['research']:13} "
                      f"A={record['assess']:8} {record['label']}/{record['state']} "
                      f"{sorted(set(record['issues']))} {record['seconds']}s", flush=True)
                args.output.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    finally:
        configure_evidence_researcher(None)
    print("DigiKey rate-limit retries:", rate_limit_retries, flush=True)


if __name__ == "__main__":
    main()
