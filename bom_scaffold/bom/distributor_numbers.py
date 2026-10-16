"""What a distributor's own number does and does not say about the part number.

Workstream 4 of the corpus identity handoff. A distributor number is not a
manufacturer part number, and turning one into the other needs that distributor's
catalogue: an API, its terms of use and someone to own the integration. This
module keeps that boundary explicit, so the one case that can be read off the
number itself is available without any code ever guessing a part number.

* Mouser writes its numbers as ``<supplier prefix>-<manufacturer part number>``, so
  the part after the first group is the manufacturer's own ordering code:
  ``579-TC2117-3.3VDBTR`` carries ``TC2117-3.3VDBTR``. RS Components stock numbers
  (``123-4567``) share the shape, so the remainder must contain a letter or be a
  long number before the number counts as Mouser. The result is still only a
  candidate: the number is Mouser's, not the manufacturer's, and an exact
  part-number lookup has to confirm it.
* Digi-Key numbers (``445-7438-1-ND``) and LCSC codes (``C25744``) encode nothing:
  the ``-ND`` suffix and the ``C`` code are the distributor's own catalogue keys.
  Reading them needs the distributor's catalogue, which this codebase does not
  call: ``catalogue_note`` says so instead of returning a number.
* Every other number is read as no numbering at all.

Nothing here opens a socket, and nothing here returns a resolved identity.
"""
from __future__ import annotations

import re

from .part_names import norm_text

DISTRIBUTOR_NAMES = [
    (r"mouser", "Mouser"),
    (r"digi\s*-?\s*key", "Digi-Key"),
    (r"\blcsc\b|jlcpcb", "LCSC"),
    (r"farnell|element\s*14", "Farnell"),
    (r"newark", "Newark"),
    (r"\brs\b|rs components", "RS Components"),
    (r"\barrow\b", "Arrow Electronics"),
    (r"avnet", "Avnet"),
    (r"\btme\b", "TME"),
    (r"future electronics", "Future Electronics"),
]


def distributor_name(value: object) -> str | None:
    """Name a known distributor mentioned in a header or cell, if any."""
    text = norm_text(value)
    return next((name for pattern, name in DISTRIBUTOR_NAMES if re.search(pattern, text, re.I)), None)


def distributor_sku_pattern(sku: str) -> tuple[str | None, str | None]:
    """Return (distributor whose numbering the SKU follows, embedded part number).

    Digi-Key is checked first: '445-7438-1-ND' also starts with digits and a
    dash, and the pipeline mislabelled such SKUs as Mouser.
    """
    text = norm_text(sku)
    if re.search(r"-ND$", text, re.I):
        return "Digi-Key", None
    if re.fullmatch(r"C\d{4,}", text):
        return "LCSC", None
    match = re.fullmatch(r"(\d{2,4})-(.{3,})", text)
    # RS Components stock numbers ('123-4567') share the shape, so the embedded
    # part must contain a letter or be a long number (Wurth '710-742792664').
    if match and (re.search(r"[A-Za-z]", match.group(2)) or re.fullmatch(r"\d{6,}", match.group(2))):
        return "Mouser", match.group(2)
    return None, None


# What each distributor's numbering needs before it can name a part. These are the
# cross-references that are not built: each one needs the distributor's API, a
# decision on its terms of use, and an owner (docs/bom-ingestion-notes.md).
CATALOGUE_NOTES = {
    "Digi-Key": ("a Digi-Key number is Digi-Key's own catalogue key (the '-ND' suffix), so only a "
                 "Digi-Key catalogue cross-reference can turn it into a part number"),
    "LCSC": ("an LCSC code ('C' plus digits) is LCSC's own catalogue key, so only an LCSC "
             "catalogue cross-reference can turn it into a part number"),
}


def catalogue_note(sku: str) -> str | None:
    """Why this number cannot name a part by itself, or None when its numbering states one."""
    pattern, embedded = distributor_sku_pattern(sku)
    if pattern == "Mouser" and embedded:
        return None
    if pattern in CATALOGUE_NOTES:
        return CATALOGUE_NOTES[pattern]
    text = norm_text(sku)
    if text:
        return (f'"{text}" follows no numbering this codebase can read, so it names no part '
                "number on its own")
    return None
