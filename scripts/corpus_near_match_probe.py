"""Report what DigiKey's keyword search returns for the corpus's eligible part numbers.

    python scripts/corpus_near_match_probe.py            # list the part numbers, no calls
    python scripts/corpus_near_match_probe.py --live     # one keyword search per part number

Workstream 2/3 of the corpus identity handoff, item 1: "make the lookup search instead
of testing equality". ``_lookup_manufacturers_digikey`` keeps only a product whose
``ManufacturerProductNumber`` is exactly the requested value, so a part number the BOM
wrote in a shortened or suffixed form (``PMEG6020ER-115`` for DigiKey's ``PMEG6020ER``)
stays unresolved. Loosening that is a correctness decision -- the exact match is what
stops a line resolving to the wrong part -- so this script answers it with data first.

For each eligible part number it prints what the search returned, the delta between the
requested value and each related product's MPN, and whether DigiKey's own alias fields
(``OtherNames``, ``BaseProductNumber``) mention the requested value. Read it as a table
to choose a rule from, not as a resolution:

* ``exact`` -- a product's MPN is the requested value: nothing to change.
* ``suffix_or_prefix`` -- a product's MPN is the value plus or minus a trailing token:
  the shape a packaging-suffix rule would accept, and where a wrong part comes from
  (``X-115`` next to a real ``X``).
* ``other_names`` -- DigiKey lists the value among a product's ``OtherNames``. **This is
  not proof of same part**: the recorded ``keyword_search.json`` has the ``CC2400RTC``
  product carrying ``-CC2400-RTB1``, which is the exact match for a *different* product
  in the same response. The field is a search index over related packagings.
* ``base_product_number`` -- the value is a product's ``BaseProductNumber`` (``CC2400``),
  a grouping that spans packagings, not an orderable code.
* ``no_products`` / ``unrelated_products`` -- nothing, or nothing related, came back.

Resolves nothing and changes nothing: no identity, no evidence, no pipeline import
beyond the corpus reader. One keyword search per unique part number, the same cost as
``scripts/corpus_lookup_measure.py --live``.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bom_scaffold.bom.identity_rules import norm_mpn, without_brackets  # noqa: E402
from bom_scaffold.clients.digikey import DigiKeyError  # noqa: E402
from bom_scaffold.lifecycle.service import digikey_client  # noqa: E402
from scripts.corpus_measures import CORPUS_DIR, eligible_lookup_subjects  # noqa: E402

# Long enough that a shared prefix means the products are the same family
# (GRM1885C1H..., PMEG6020...), short enough to keep unrelated parts out.
_SHARED_PREFIX = 6


def _alnum(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _products(response: dict) -> list[dict]:
    """Every product object the search answered with, ExactMatches first."""
    found: list[dict] = []
    for key in ("ExactMatches", "Products"):
        items = response.get(key)
        for product in items if isinstance(items, list) else []:
            if isinstance(product, dict):
                found.append(product)
    return found


def _mpn(product: dict) -> str:
    value = product.get("ManufacturerProductNumber")
    return norm_mpn(value) if isinstance(value, str) else ""


def _maker(product: dict) -> str:
    manufacturer = product.get("Manufacturer")
    name = manufacturer.get("Name") if isinstance(manufacturer, dict) else None
    return name if isinstance(name, str) else ""


def _names(product: dict) -> list[str]:
    names = product.get("OtherNames")
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def _base(product: dict) -> str:
    base = product.get("BaseProductNumber")
    name = base.get("Name") if isinstance(base, dict) else None
    return name if isinstance(name, str) else ""


def _delta(requested: str, mpn: str) -> str:
    """How a returned MPN differs from the requested value: 'exact', 'differs', or the
    tokens added or dropped ('+ "115"')."""
    if mpn == requested:
        return "exact"
    if mpn.startswith(requested):
        return f'+ "{mpn[len(requested):]}"'
    if requested.startswith(mpn):
        return f'- "{requested[len(mpn):]}"'
    return "differs"


def _bracketed_out(requested: str) -> str | None:
    """The value the bracket-note fallback already covers, when there is one."""
    base = norm_mpn(without_brackets(requested))
    return base if base and base != requested else None


def _related(requested: str, product: dict) -> bool:
    """Worth printing for this candidate: the same family, or DigiKey names the value."""
    mpn = _mpn(product)
    if not mpn:
        return False
    if mpn.startswith(requested) or requested.startswith(mpn):
        return True
    if _alnum(mpn)[:_SHARED_PREFIX] == _alnum(requested)[:_SHARED_PREFIX]:
        return True
    return any(_alnum(name) == _alnum(requested) for name in _names(product))


def _verdict(requested: str, products: list[dict]) -> str:
    if any(_mpn(product) == requested for product in products):
        return "exact"
    if any(_alnum(name) == _alnum(requested) for product in products for name in _names(product)):
        return "other_names"
    if any(_base(product) and norm_mpn(_base(product)) == requested for product in products):
        return "base_product_number"
    if not products:
        return "no_products"
    if any(_delta(requested, _mpn(product)) not in ("exact", "differs")
           for product in products if _mpn(product)):
        return "suffix_or_prefix"
    return "unrelated_products"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", default=str(CORPUS_DIR))
    parser.add_argument("--live", action="store_true",
                        help="call DigiKey once per unique part number (default: list them only)")
    parser.add_argument("--products", type=int, default=4,
                        help="related products to print per part number (default 4)")
    arguments = parser.parse_args()
    folder = Path(arguments.folder)

    eligible = eligible_lookup_subjects(folder)
    unique = sorted({subject["value"] for _name, _identity, subject in eligible})
    print(f"date: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    print(f"corpus: {folder}")
    print(f"eligible BOM Lines: {len(eligible)}; unique part numbers: {len(unique)}")
    print("Nothing here resolves a line: the search response is printed unshaped.")

    if not arguments.live:
        for part in unique:
            fallback = _bracketed_out(part)
            print(f"  {part}" + (f"   (bracket fallback: {fallback})" if fallback else ""))
        print("\nNo DigiKey call was made. Pass --live to spend one search per part number.")
        return 0

    client = digikey_client()
    verdicts: Counter = Counter()
    errors: Counter = Counter()
    for part in unique:
        try:
            response = client.keyword_search(part)
        except DigiKeyError as exc:
            errors[exc.code] += 1
            continue
        if not isinstance(response, dict):
            errors["digikey_response_invalid"] += 1
            continue
        products = _products(response)
        verdict = _verdict(part, products)
        verdicts[verdict] += 1
        if verdict == "exact":
            continue   # the strict rule already takes it: nothing to decide
        print(f"\n{part}  [{verdict}]  {len(products)} product(s)")
        related = [product for product in products if _related(part, product)]
        for product in related[:arguments.products]:
            print(f"   {_delta(part, _mpn(product)):<24} {_mpn(product):<28} {_maker(product):<24}"
                  f" base={_base(product) or '-'}  other={_names(product)}")
        if not related:
            closest = ", ".join(_mpn(product) or "?" for product in products[:arguments.products])
            print(f"   (no related product; returned {closest or 'nothing'})")

    print("\nWhat the search returned, per part number:")
    for verdict, count in verdicts.most_common():
        print(f"  {verdict:<20} {count}")
    if errors:
        print("  errors: " + ", ".join(f"{code} x{count}" for code, count in sorted(errors.items())))
    print("  searches made: " + str(sum(verdicts.values()) + sum(errors.values())))
    print("\nNo identity, evidence or pipeline behaviour was changed by this run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
