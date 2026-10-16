"""Opt-in live recording of the Alternative Finder's part set, saved as fixtures.

Run from the repository root with -m:
    python -m scripts.alternatives.record
    python -m scripts.alternatives.record --only MC7805CT --force

Never part of the offline unit suite. Needs the DigiKey credentials and, for the
model answers, the Qwen endpoint (VLLM_*): without its settings the run stops before
any call unless --no-model is given, and an endpoint that does not answer is recorded as
unreachable. Without the Studio, `modal_qwen.py` beside this script serves the same
model on Modal. Nexar is asked only while the finder's NEXAR_ENABLED switch is on.

Each part costs, per requirement scenario, the finder's DigiKey calls (ProductDetails,
Substitutions, one or two KeywordSearch calls, and a ProductDetails per proposed
successor) and up to three model calls. A part with no full-check lifecycle result in
`runs/` also costs one full `lookup_lifecycle` (one change-notice call, from the
endpoint's 50 per window shared by the team) and, when it needs research, one Evidence
Researcher run. Run it again to resume: recorded parts are skipped without a call.

Each part is also run with the oracle in place of the model, so the DigiKey calls
its answers lead to are recorded. --oracle adds just those calls to parts already
recorded: recorded answers are reused, only the missing calls go to DigiKey, and
neither the model nor the lifecycle check is asked.

The fixtures (tests/data/alternatives) are replayed with
`bom_scaffold.alternatives.recording.FinderRecording`.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time
from typing import Any

from bom_scaffold.alternatives.finder import NEXAR_ENABLED
from bom_scaffold.alternatives.recording import (
    DATA, PART_SET, RUNS, FinderRecording, PartChoice, identity_key, lifecycle_for, load_part_set,
    record_part, saved_lifecycles,
)
from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError
from bom_scaffold.clients.model_client import ModelClientError, OpenAICompatibleClient
from bom_scaffold.clients.nexar import NexarClient, NexarError
from bom_scaffold.contracts import Outcome, PartIdentity
from bom_scaffold.lifecycle import assess_lifecycle, lookup_lifecycle, research_if_needed


# Above this the recording is too large to commit comfortably; trim further first.
SIZE_BUDGET_BYTES = 10 * 1024 * 1024


def full_lifecycle(subject: PartIdentity) -> Outcome[Any]:
    """The integration's full check for one part: notices read, research when needed."""
    lookup = lookup_lifecycle(subject, include_notices=True)
    return assess_lifecycle(subject, lookup, research_if_needed(subject, lookup))


def record_oracle_calls(recording: FinderRecording, choices: list[PartChoice], *, pause: float) -> None:
    recorded = [choice for choice in choices if recording.has_part(choice.subject)]
    print(f"Adding the oracle's calls to {len(recorded)} recorded parts.")
    try:
        digikey = DigiKeyClient.from_environment()
    except DigiKeyError as exc:
        sys.exit(f"DigiKey is not configured: {exc.code}: {exc}")
    for choice in recorded:
        added = recording.add_oracle_calls(choice, digikey=digikey)
        print(f"{choice.subject['value']}: {added} DigiKey calls added", flush=True)
        if added:
            time.sleep(pause)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--parts", type=Path, default=PART_SET, help="the part set (default: the recorded one)")
    parser.add_argument("--out", type=Path, default=DATA, help="fixture folder (default: tests/data/alternatives)")
    parser.add_argument("--runs", type=Path, default=RUNS, help="saved runs to take lifecycle results from")
    parser.add_argument("--only", action="append", default=[], metavar="MPN", help="record only this part (repeatable)")
    parser.add_argument("--force", action="store_true", help="record parts again that are already recorded")
    parser.add_argument("--pause", type=float, default=1.5, help="seconds between parts (default 1.5)")
    parser.add_argument("--no-model", action="store_true",
                        help="record without the model (the recording then serves the no-model and oracle variants)")
    parser.add_argument("--oracle", action="store_true",
                        help="add the oracle's DigiKey calls to parts already recorded, and stop")
    parser.add_argument("--plan", action="store_true", help="print what would be recorded and stop, with no call")
    args = parser.parse_args()

    choices = [
        choice for choice in load_part_set(args.parts)
        if not args.only or choice.subject["value"] in args.only
    ]
    if not choices:
        sys.exit("No part to record.")

    recording = FinderRecording(args.out)
    if args.oracle:
        record_oracle_calls(recording, choices, pause=args.pause)
        return 0
    saved = saved_lifecycles(args.runs)
    todo = [choice for choice in choices if args.force or not recording.has_part(choice.subject)]
    live_checks = [choice for choice in todo if identity_key(choice.subject) not in saved]
    print(f"To record: {len(todo)} of {len(choices)} parts; {len(live_checks)} need a live full "
          "lifecycle check (one change-notice call each).")
    if args.plan or not todo:
        return 0

    try:
        digikey = DigiKeyClient.from_environment()
    except DigiKeyError as exc:
        sys.exit(f"DigiKey is not configured: {exc.code}: {exc}")

    nexar: NexarClient | None = None
    nexar_health = "w4_nexar_disabled"
    if NEXAR_ENABLED:
        try:
            nexar = NexarClient.from_environment()
        except NexarError as exc:
            nexar_health = exc.code
    model: OpenAICompatibleClient | None = None
    model_health = "disabled by --no-model" if args.no_model else None
    if not args.no_model:
        try:
            model = OpenAICompatibleClient.from_environment()
        except ModelClientError as exc:
            # Without the model no filter is chosen and no answer recorded: the Qwen
            # variant would have nothing to replay. Stop before spending DigiKey calls.
            sys.exit(f"The model is not configured: {exc.code}: {exc}. Pass --no-model to record without it.")

    print(f"nexar: {'configured' if nexar else nexar_health}")
    print(f"model: {model.model if model else model_health}")

    recorded = 0
    for choice in todo:
        name = choice.subject["value"]
        source, lifecycle = lifecycle_for(choice.subject, saved, full_lifecycle)
        part = record_part(
            choice, digikey=digikey, nexar=nexar, model=model,
            lifecycle=lifecycle, lifecycle_source=source,
            nexar_health=nexar_health, model_health=model_health,
        )
        recording.save_part(part)
        recorded += 1
        calls = part["calls"]
        print(
            f"{name}: lifecycle from {source}, {len(calls['digikey'])} DigiKey and "
            f"{len(calls['nexar'])} Nexar answers, {len(part['model'])} model answers, "
            f"model reachable: {part['health']['model_reachable']}",
            flush=True,
        )
        time.sleep(args.pause)

    size = recording.size_bytes()
    print(f"Recorded {recorded}, already recorded {len(choices) - len(todo)}. Recording size: {size / 1e6:.1f} MB.")
    if size > SIZE_BUDGET_BYTES:
        print(f"Over the {SIZE_BUDGET_BYTES / 1e6:.0f} MB budget: trim the saved fields before committing.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
