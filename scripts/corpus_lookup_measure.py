"""Measure lookup-confirmed identity over the public BOM corpus, against live DigiKey.

    python scripts/corpus_lookup_measure.py            # list the part numbers, no calls
    python scripts/corpus_lookup_measure.py --live     # one DigiKey call per unique MPN

Workstream 3 of the corpus identity handoff. The three offline measures in
``scripts/corpus_measures.py`` cannot see a manufacturer that only a lookup finds,
so this script measures that separately and on purpose:

* eligible lines are the ones ``lookup_subject`` gives a part number for alone;
* a line whose candidate keeps a trailing bracket note is asked the same part
  number without the note when the first search does not confirm it
  (``lookup_subjects``), so one line can spend two searches;
* identical part numbers are asked once, through the same path the run uses
  (``lifecycle.service.lookup_manufacturers``), so one client and its OAuth token
  are reused for the whole run. The client keeps no response cache: a part number
  asked twice in one process is asked twice at DigiKey;
* every eligible line lands in one bucket: confirmed, no_record, conflict, error or
  other, and errors are reported by code;
* the run is transient. Nothing here writes to the repository, and the offline
  guard constants in ``tests/test_public_corpus.py`` never change because of it.

Without ``--live`` nothing leaves the machine. With it, this spends one DigiKey
search per unique part number.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.lifecycle.service import lookup_manufacturers  # noqa: E402
from bom_scaffold.settings import SettingsError, load_environment  # noqa: E402
from scripts.corpus_measures import (  # noqa: E402
    CORPUS_DIR, LookupMeasures, eligible_lookup_subjects, format_lookup_measures,
    measure_lookup_confirmed,
)


def environment_name() -> str:
    """Which DigiKey API the client will call, from the same settings the client reads."""
    try:
        load_environment()
    except SettingsError as exc:
        return f"unknown (settings could not be read: {exc})"
    sandbox = os.getenv("DIGIKEY_SANDBOX", "").strip().casefold() in {"1", "true", "yes"}
    return "sandbox (sandbox-api.digikey.com)" if sandbox else "production (api.digikey.com)"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    parser.add_argument("--live", action="store_true",
                        help="call DigiKey once per unique part number (default: list them only)")
    arguments = parser.parse_args()
    folder = Path(arguments.folder)

    eligible = eligible_lookup_subjects(folder)
    unique = sorted({subject["value"] for _name, _identity, subject in eligible})
    print(f"date: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    print(f"corpus: {folder}")
    print(f"environment: {environment_name()}")
    print(f"eligible BOM Lines: {len(eligible)}; unique part numbers: {len(unique)}")
    print("cache: one DigiKey client and its OAuth token are reused for the run; "
          "product searches are not cached, so each unique part number is one request "
          "(plus a bracket-note fallback for a line the first search does not confirm)")

    if not arguments.live:
        for part in unique:
            print(f"  {part}")
        print("\nNo DigiKey call was made. Pass --live to spend one search per part number.")
        return 0

    asked: Counter = Counter()

    def lookup(subject):
        asked[subject["value"]] += 1
        return lookup_manufacturers(subject)

    measures: LookupMeasures = measure_lookup_confirmed(lookup, folder)
    print()
    print(format_lookup_measures(measures))
    print(f"\nrequests made: {sum(asked.values())} for {len(asked)} unique part numbers")
    print("The offline measures and the guard constants in tests/test_public_corpus.py "
          "are unchanged by this run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
