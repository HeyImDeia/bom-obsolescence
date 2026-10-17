"""Draw new parts for the benchmark's part set from DigiKey, by category and status.

Run from the repository root with -m:
    python -m scripts.alternatives.sample_parts                      # draw and print, change nothing
    python -m scripts.alternatives.sample_parts --offline --write    # saved pages only; write the draw

Each leaf category the grading rule covers is searched once per lifecycle status
(Obsolete, Not For New Designs, Last Time Buy, Discontinued at DigiKey, and Active
for the controls) at a seeded offset; see `bom_scaffold.alternatives.sampling`. The
pages are saved under tests/data/alternatives/sampling, so a second run makes no
call and draws the same parts. A missing page costs two DigiKey searches. Parts
already in parts.json are not drawn again. --offline makes no call: a page not
saved yet counts as empty and is listed.

--write saves the draw to parts_drawn.json beside parts.json, not into it: the
benchmark's part set holds recorded parts only. Record the drawn parts, then move
them into parts.json:
    python -m scripts.alternatives.record --parts tests/data/alternatives/parts_drawn.json
    python -m scripts.alternatives.record --parts tests/data/alternatives/parts_drawn.json --labels
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time

from bom_scaffold.alternatives.recording import PART_SET, load_part_set
from bom_scaffold.alternatives.sampling import QUOTA, SAMPLES, Page, draw, fetch_page, page_path
from bom_scaffold.alternatives.labels import RULES
from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--parts", type=Path, default=PART_SET, help="the part set (default: the recording's parts.json)")
    parser.add_argument("--pages", type=Path, default=SAMPLES, help="saved search pages")
    parser.add_argument("--write", action="store_true", help="save the draw to parts_drawn.json beside the part set")
    parser.add_argument("--offline", action="store_true", help="make no call; a page not saved counts as empty")
    parser.add_argument("--pause", type=float, default=0.5, help="seconds between live searches")
    args = parser.parse_args(argv)

    existing = load_part_set(args.parts)
    missing = [
        (category, status) for category in RULES for status in QUOTA
        if not page_path(category, status, args.pages).exists()
    ]
    digikey = None
    if missing and args.offline:
        print(f"{len(missing)} pages not saved, counted as empty: "
              + ", ".join(f"{category} {status}" for category, status in missing))
    elif missing:
        print(f"{len(missing)} pages not saved yet: {2 * len(missing)} DigiKey searches at most.")
        try:
            digikey = DigiKeyClient.from_environment()
        except DigiKeyError as exc:
            sys.exit(f"DigiKey is not configured: {exc.code}: {exc}")

    def pages(category: int, status: str):
        live = not page_path(category, status, args.pages).exists()
        if live and args.offline:
            return Page(category, status, 0, 0, [])
        page = fetch_page(digikey, category, status, folder=args.pages)
        if live:
            time.sleep(args.pause)
        return page

    chosen, report = draw(pages, existing=existing)
    for category, entry in report.items():
        drawn = ", ".join(f"{status} {count}" for status, count in entry["drawn"].items())
        short = f", {entry['short']} short" if entry.get("short") else ""
        print(f"{category:>4} {RULES[int(category)][0][:40]:40} {drawn}; dropped {entry['dropped']}{short}")
    roles = Counter(choice.role for choice in [*existing, *chosen])
    print(f"Drawn {len(chosen)} new parts; with them the set would hold {roles['at_risk']} at-risk parts and "
          f"{roles['control']} controls.")
    if args.write:
        path = args.parts.with_name("parts_drawn.json")
        drawn = [asdict(choice) for choice in chosen]
        path.write_text(json.dumps(drawn, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Written: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
