"""Write the planted-instruction variants of the recorded notices and their label entries.

Run from the repository root with -m, after every recording run that adds an end-of-life
notice (the suite says so: `test_synthetic_notices` goes red until this is run):
    python -m scripts.lifecycle.build_planted_notices

Offline and without a model: it reads `tests/data/lifecycle/pcn/labels.json` and the notice
texts, replaces every `synthetic_planted_*` text and entry, and touches nothing else.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from bom_scaffold.lifecycle.synthetic_notices import build_planted_notices


ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, default=ROOT / "tests/data/lifecycle/pcn")
    written = build_planted_notices(parser.parse_args().folder)
    print(f"{len(written)} planted variants of {len({key.split('_', 3)[3] for key in written})} notices written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
