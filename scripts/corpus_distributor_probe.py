"""Report what DigiKey's product-details call returns for the corpus's Digi-Key numbers.

    python scripts/corpus_distributor_probe.py             # list the numbers, no calls
    python scripts/corpus_distributor_probe.py --live      # one product-details call per number
    python scripts/corpus_distributor_probe.py --live --all   # every Digi-Key number (232)

Workstream 4 of the corpus identity handoff, item 2: resolve Digi-Key ``-ND`` numbers.
``bom_scaffold/bom/distributor_numbers.py`` says a Digi-Key number is Digi-Key's own
catalogue key and needs a cross-reference this codebase does not make. That is true of
the *numbering* and false of the *client*: ``DigiKeyClient.product_details()`` accepts a
Digi-Key part number as readily as an MPN and answers with ``ManufacturerProductNumber``
and ``Manufacturer``. So the cross-reference is one call on an already-authenticated
client -- the same call every resolved line already spends.

This measures what that would recover, with no pipeline change. Only a line with no part
number of its own can gain from it: of the corpus's 234 lines carrying a Digi-Key number,
10 are ``distributor_only`` (8 distinct numbers), and the other 224 already have an MPN,
so resolving their number adds nothing to the identity measures. By default the probe
asks only about the 10; ``--all`` asks about every distinct Digi-Key number and prints
which of those lines would gain an MPN they did not have.

Resolves nothing and changes nothing: no identity, no evidence, no W2/W3 contract change.
Wiring it up is a separate decision, because it needs a distributor-kind lookup subject
and a confirm path (see the handoff, item 2: whoever owns the W2->W3 handoff).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.bom.distributor_numbers import distributor_name, distributor_sku_pattern  # noqa: E402
from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity  # noqa: E402
from bom_scaffold.clients.digikey import DigiKeyError  # noqa: E402
from bom_scaffold.lifecycle.service import digikey_client  # noqa: E402
from scripts.corpus_measures import CORPUS_DIR, corpus_files  # noqa: E402


def _is_digikey(identity: dict) -> bool:
    """Whether an observed distributor identity is Digi-Key's: by its -ND numbering, or
    by the column it came from (a Digi-Key column can hold an MPN)."""
    value = identity.get("value")
    pattern, _embedded = distributor_sku_pattern(value if isinstance(value, str) else "")
    namespace = identity.get("namespace")
    return pattern == "Digi-Key" or distributor_name(namespace or "") == "Digi-Key"


def digikey_lines(folder: Path = CORPUS_DIR) -> list[tuple[str, str, str, bool]]:
    """(file name, line id, Digi-Key number, the line is distributor_only) for every line
    whose identity observed a Digi-Key distributor number. Every ingested line is read;
    nothing is looked up."""
    rows: list[tuple[str, str, str, bool]] = []
    for path in corpus_files(folder):
        for line in ingest_bom(str(path))["value"] or []:
            identity = prepare_identity(line, [])
            value = identity["value"]
            if not isinstance(value, dict):
                continue
            codes = {issue.get("code") for issue in identity["issues"] if isinstance(issue, dict)}
            for observed in value.get("observed") or []:
                if (isinstance(observed, dict) and observed.get("kind") == "distributor"
                        and _is_digikey(observed) and isinstance(observed.get("value"), str)):
                    rows.append((path.name, line["line_id"], observed["value"],
                                 "distributor_only" in codes))
    return rows


def _numbers(rows: list[tuple[str, str, str, bool]], *, include_indexed: bool):
    """Number -> (lines carrying it, any of them distributor_only), and whether it is in
    the scope asked for."""
    numbers: dict[str, list[tuple[str, str, bool]]] = {}
    for name, line_id, number, only in rows:
        numbers.setdefault(number, []).append((name, line_id, only))
    if include_indexed:
        return numbers
    return {number: lines for number, lines in numbers.items() if any(only for _n, _l, only in lines)}


def _recovered(product: dict) -> tuple[str, str, str] | None:
    """(MPN, manufacturer, status) from a product-details answer, or None if it names no part."""
    manufacturer = product.get("Manufacturer")
    maker = manufacturer.get("Name") if isinstance(manufacturer, dict) else None
    mpn = product.get("ManufacturerProductNumber")
    if not isinstance(mpn, str) or not mpn.strip() or not isinstance(maker, str) or not maker.strip():
        return None
    status = product.get("ProductStatus")
    label = status.get("Status") if isinstance(status, dict) else status
    return mpn.strip(), maker.strip(), label if isinstance(label, str) else ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    parser.add_argument("--live", action="store_true",
                        help="call DigiKey once per number (default: list them only)")
    parser.add_argument("--all", action="store_true",
                        help="probe every Digi-Key number, not only the distributor_only lines")
    arguments = parser.parse_args()
    folder = Path(arguments.folder)

    rows = digikey_lines(folder)
    numbers = _numbers(rows, include_indexed=arguments.all)
    only_lines = [row for row in rows if row[3]]
    lines_covered = sum(len(lines) for lines in numbers.values())
    print(f"date: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    print(f"corpus: {folder}")
    print(f"corpus lines carrying a Digi-Key number: {len(rows)}; of those distributor_only: {len(only_lines)}")
    print(f"in scope: {len(numbers)} distinct numbers over {lines_covered} lines "
          f"({'every Digi-Key number' if arguments.all else 'the distributor_only lines'})")
    print("Nothing here resolves a line: the product-details answer is printed unshaped.")

    if not arguments.live:
        for number, lines in sorted(numbers.items(), key=lambda item: -len(item[1])):
            marker = "distributor_only" if any(only for _n, _l, only in lines) else "already has an MPN"
            names = ", ".join(sorted({name for name, _l, _o in lines}))
            print(f"  {number:<28} x{len(lines):<3} {marker:<18} {names}")
        print(f"\nNo DigiKey call was made. Pass --live to spend one product-details call per number "
              f"({len(numbers)} calls).")
        return 0

    client = digikey_client()
    verdicts: Counter = Counter()
    errors: Counter = Counter()
    recovered: set[str] = set()
    for number, lines in sorted(numbers.items()):
        try:
            response = client.product_details(number)
        except DigiKeyError as exc:
            code = exc.code
            verdicts["no_record" if code == "digikey_no_record" else "error"] += 1
            errors[code] += 1
            print(f"\n{number}  [{code}]  x{len(lines)}")
            continue
        product = response.get("Product") if isinstance(response, dict) else None
        found = _recovered(product) if isinstance(product, dict) else None
        if found is None:
            verdicts["unreadable"] += 1
            print(f"\n{number}  [unreadable: no ManufacturerProductNumber or Manufacturer]  x{len(lines)}")
            continue
        mpn, maker, label = found
        verdicts["recovered"] += 1
        recovered.add(number)
        print(f"\n{number}  -> {mpn}  ({maker})  [{label or 'no status'}]  x{len(lines)}")
        for name, line_id, only in lines:
            if only:
                print(f"   would resolve a distributor_only line: {name} {line_id}")

    print(f"\ndistinct numbers probed: {sum(verdicts.values())}")
    print("  " + ", ".join(f"{verdict} {count}" for verdict, count in verdicts.most_common()))
    if errors:
        print("  errors: " + ", ".join(f"{code} x{count}" for code, count in sorted(errors.items())))
    lines_gained = sum(len(lines) for number, lines in numbers.items() if number in recovered)
    only_gained = sum(1 for _name, _line, number, only in rows if only and number in recovered)
    print(f"lines whose number resolved to an MPN: {lines_gained} (of which distributor_only: {only_gained})")
    print("No identity, evidence or pipeline behaviour was changed by this run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
