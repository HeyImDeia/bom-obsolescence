"""Opt-in live recording: DigiKey's answers and every listed notice's text, saved as fixtures.

Run from the repository root with -m, e.g.
    python -m scripts.lifecycle.record_notices scripts/lifecycle/parts20.json scripts/lifecycle/parts20_b.json

Never part of the offline unit suite, and no model is involved. Needs the DigiKey
credentials and user login. Each part not yet recorded costs one change-notice call
(the endpoint allows 50 per window, shared by the team). The run stops before a call
once DigiKey reports --reserve calls or fewer left, and after --max-calls calls.
Run it again to resume: recorded parts are skipped without a DigiKey call.

The fixtures (tests/data/lifecycle/pcn) are replayed with
`bom_scaffold.lifecycle.notice_recording.NoticeFixtures`.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time

from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError
from bom_scaffold.contracts import PartIdentity
from bom_scaffold.lifecycle.notice_recording import RESERVE, NoticeFixtures, record_parts


FIXTURES = Path(__file__).resolve().parents[2] / "tests/data/lifecycle/pcn"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parts", type=Path, nargs="+", help="JSON lists of {subject, ...}, e.g. parts20.json")
    parser.add_argument("--out", type=Path, default=FIXTURES, help="fixture folder (default: the notice fixtures)")
    parser.add_argument("--only", action="append", default=[], metavar="MPN", help="record only this part (repeatable)")
    parser.add_argument("--reserve", type=int, default=RESERVE,
                        help=f"stop when DigiKey reports this many change-notice calls left or fewer (default {RESERVE})")
    parser.add_argument("--max-calls", type=int, default=None, help="at most this many change-notice calls in this run")
    parser.add_argument("--retry-unreadable", action="store_true",
                        help="fetch the notices recorded as unreadable again (no DigiKey API call)")
    parser.add_argument("--pause", type=float, default=1.5, help="seconds between parts (default 1.5)")
    args = parser.parse_args()

    subjects: list[PartIdentity] = []
    for path in args.parts:
        for part in json.loads(path.read_text(encoding="utf-8")):
            subject = part["subject"]
            if subject not in subjects and (not args.only or subject["value"] in args.only):
                subjects.append(subject)
    if not subjects:
        sys.exit("No part to record.")
    try:
        import pypdf  # noqa: F401  Without it no notice can be read; checked before any DigiKey call.
    except ImportError:
        sys.exit("pypdf is not installed (pip install -r requirements.txt).")
    try:
        client = DigiKeyClient.from_environment()
    except DigiKeyError as exc:
        sys.exit(f"DigiKey is not configured: {exc.code}: {exc}")

    fixtures = NoticeFixtures(args.out)
    if args.retry_unreadable:
        fixtures.forget_unreadable()

    def report(line: str) -> None:
        print(line, flush=True)
        time.sleep(args.pause)

    run = record_parts(fixtures, subjects, client, reserve=args.reserve, max_calls=args.max_calls, report=report)

    print(f"Recorded {len(run.recorded)}, already recorded {len(run.already)}, "
          f"failed {len(run.failed)}, left {len(run.left)}.")
    for name, code in run.failed.items():
        print(f"  failed: {name}: {code}")
    if run.left:
        print("  left: " + ", ".join(run.left))
    print("DigiKey HTTP answers by kind:", json.dumps(run.quota.calls, sort_keys=True))
    for kind, headers in sorted(run.quota.headers.items()):
        print(f"Rate-limit headers, last {kind} answer: {json.dumps(headers)}")
    if run.quota.calls.get("change_notices") and run.quota.remaining is None:
        print("Header names of the last change-notice answer:", ", ".join(run.quota.header_names["change_notices"]))
    listed = fixtures.listed_notices()
    unread = Counter(notice.unreadable for notice in listed if notice.unreadable)
    print(f"Fixtures now hold {len(fixtures.subjects())} recorded parts and "
          f"{len({notice.link for notice in listed if notice.file})} notice texts; "
          f"list entries without a text: {json.dumps(unread, sort_keys=True)}")
    if run.stopped:
        print("Stopped:", run.stopped)
    return 0 if not (run.stopped or run.failed or run.left) else 3


if __name__ == "__main__":
    sys.exit(main())
