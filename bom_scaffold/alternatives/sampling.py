"""Draw the benchmark's part set from DigiKey by category and lifecycle status.

Benchmark support; nothing in production imports this module. For every leaf
category the grading rule covers (``labels.RULES``) and every lifecycle status,
one keyword search at a seeded offset returns a page of products; the draw takes
parts from that page in order. The pages are saved, so the draw is repeated
offline from them and only a missing page costs a call (two: a count, then the page).

A part is kept only when it publishes its package and every key parameter of its
category but at most one, so the answer key can grade candidates for it. One may be
missing because some never apply to a part: a fixed regulator publishes no maximum
output voltage, a low-side gate driver no bootstrap voltage, and DigiKey gives the
"Specialized" interface category no operating temperature at all. The grading rule
asks nothing of a key parameter the original leaves blank. Near duplicates (the same
part in another packaging or grade) are skipped: two parts whose part numbers share
their first eight characters count as one.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha1
from pathlib import Path
from typing import Any

from .discovery import normalize_mpn
from .labels import PACKAGE_CASE, RULES, parameters
from .recording import DATA, PartChoice, _SAVED_FIELDS, _kept, read_json, write_json


SAMPLES = DATA / "sampling"
PAGE = 50
# DigiKey answers HTTP 400 past the first 300 results (offset + limit > 300, found
# live 2026-10-17), so the draw comes from the first 300 of each search, in
# DigiKey's own order: a bias towards what DigiKey lists first.
REACH = 300
MAX_MISSING_KEYS = 1
SAME_PART_PREFIX = 8

# DigiKey's FilterOptions.Status ids, as KeywordResponse publishes them.
STATUSES: dict[str, int] = {
    "Obsolete": 1,
    "Discontinued at DigiKey": 2,
    "Last Time Buy": 4,
    "Not For New Designs": 7,
    "Active": 0,
}

# Parts drawn per category, by status, in this order. A status that runs short is
# made up from Obsolete, the largest. Active parts are the controls.
QUOTA: dict[str, int] = {
    "Obsolete": 5,
    "Not For New Designs": 2,
    "Last Time Buy": 1,
    "Discontinued at DigiKey": 2,
    "Active": 2,
}

# The coarse category name the part set uses, per leaf category.
CATEGORY_NAMES: dict[int, str] = {
    52: "passive", 60: "passive", 289: "discrete", 685: "mcu", 687: "op_amp",
    695: "programmable_logic", 699: "regulator", 706: "logic", 710: "interface",
    712: "logic", 713: "power_management", 729: "driver", 730: "driver",
    739: "regulator", 745: "driver", 753: "interface", 754: "interface",
    865: "rf", 879: "rf",
}


@dataclass(frozen=True)
class Page:
    category: int
    status: str
    count: int
    offset: int
    products: list[dict[str, Any]]


def page_path(category: int, status: str, folder: Path = SAMPLES) -> Path:
    slug = status.casefold().replace(" ", "_")
    return folder / f"{category}-{slug}.json.gz"


def offset_for(category: int, status: str, count: int) -> int:
    """A fixed, spread-out offset per category and status within DigiKey's reach,
    so the draw is not always its first page."""
    room = max(0, min(count, REACH) - PAGE)
    if room == 0:
        return 0
    seed = int(sha1(f"{category}:{status}".encode("utf-8")).hexdigest(), 16)
    return seed % (room + 1)


def fetch_page(digikey: Any, category: int, status: str, *, folder: Path = SAMPLES) -> Page:
    """The saved page, or two live calls (the count, then the page) saved for next time."""
    path = page_path(category, status, folder)
    if path.exists():
        saved = read_json(path)
        return Page(category, status, saved["count"], saved["offset"], saved["products"])
    status_id = [STATUSES[status]]
    probe = digikey.keyword_search("", limit=1, category_id=category, status_ids=status_id)
    count = int(probe.get("ProductsCount") or 0)
    offset = offset_for(category, status, count)
    products: list[dict[str, Any]] = []
    if count:
        answer = digikey.keyword_search("", limit=PAGE, offset=offset, category_id=category, status_ids=status_id)
        products = _kept(answer, _SAVED_FIELDS["keyword_search"]).get("Products") or []
    write_json(path, {"category": category, "status": status, "count": count, "offset": offset,
                      "products": products})
    return Page(category, status, count, offset, products)


def usable(product: Mapping[str, Any], category: int) -> bool:
    """Publishes a package, a manufacturer and every key parameter of its category
    but at most one."""
    values = parameters(product)
    keys = RULES[category][1]
    return (
        sum(key.parameter_id not in values for key in keys) <= MAX_MISSING_KEYS
        and PACKAGE_CASE in values
        and bool((product.get("Manufacturer") or {}).get("Name"))
    )


def draw(
    pages: Callable[[int, str], Page],
    *,
    existing: Sequence[PartChoice] = (),
    categories: Sequence[int] = tuple(RULES),
    quota: Mapping[str, int] = QUOTA,
) -> tuple[list[PartChoice], dict[str, Any]]:
    """The new parts, and per category what was drawn and what was dropped."""
    taken = {normalize_mpn(choice.subject["value"]) for choice in existing}
    prefixes = {name[:SAME_PART_PREFIX] for name in taken}
    unusable: set[str] = set()
    chosen: list[PartChoice] = []
    report: dict[str, Any] = {}

    def take(page: Page, wanted: int, *, role: str, why: str) -> tuple[int, int]:
        got = dropped = 0
        for product in page.products:
            if got >= wanted:
                break
            mpn = product.get("ManufacturerProductNumber") or ""
            name = normalize_mpn(mpn)
            status = (product.get("ProductStatus") or {}).get("Status")
            if not mpn or name in taken or name[:SAME_PART_PREFIX] in prefixes or status != page.status:
                continue
            if not usable(product, page.category):
                # A page read twice (to make up a short status) drops a part once.
                dropped += name not in unusable
                unusable.add(name)
                continue
            taken.add(name)
            prefixes.add(name[:SAME_PART_PREFIX])
            chosen.append(PartChoice(
                subject={"kind": "mpn", "value": mpn, "namespace": product["Manufacturer"]["Name"]},
                category=CATEGORY_NAMES[page.category],
                role=role,
                expect=page.status,
                why=f"{why} DigiKey category {page.category} ({RULES[page.category][0]}), status "
                    f"{page.status}, page at offset {page.offset} of {page.count}.",
            ))
            got += 1
        return got, dropped

    for category in categories:
        entry: dict[str, Any] = {"drawn": {}, "dropped": 0}
        short = 0
        for status, wanted in quota.items():
            role = "control" if status == "Active" else "at_risk"
            why = "Drawn as a healthy control." if role == "control" else "Drawn at random as an at-risk part."
            page = pages(category, status)
            got, dropped = take(page, wanted, role=role, why=why)
            if role == "at_risk":
                short += wanted - got
            entry["drawn"][status] = got
            entry["dropped"] += dropped
        if short:
            got, dropped = take(pages(category, "Obsolete"), short, role="at_risk",
                                why="Drawn at random as an at-risk part, making up a short status.")
            entry["drawn"]["Obsolete"] += got
            entry["dropped"] += dropped
            if short > got:
                entry["short"] = short - got
        report[str(category)] = entry
    return chosen, report
