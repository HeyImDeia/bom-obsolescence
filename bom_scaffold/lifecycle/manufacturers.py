"""Manufacturer name matching for DigiKey duplicate-product resolution.

Vendored copy of ``canonical_manufacturer`` from ``bom_scaffold/bom/identity_rules.py``
on ``bom-ingestion`` (commit a8478c6); it now lives in ``bom_scaffold/bom/part_names.py``,
which this module can import instead. W2 sends its canonical name as the
namespace ("Microchip"), while DigiKey spells names its own way ("Microchip
Technology"), so both sides are canonicalized before comparing. Keep this in
step with W2's table, and replace it with an import once ``bom-ingestion`` is
merged; see "Manufacturer names" in docs/decisions.md.
"""
from __future__ import annotations

import re


_INVISIBLE = re.compile("[​-‏‪-‮⁦-⁩﻿]")

# Canonical names, including well-known acquisitions, because distributor data
# lists the current owner.
_MANUFACTURER_NAMES = [
    (r"murata", "Murata"),
    (r"\btdk\b", "TDK"),
    (r"panasonic", "Panasonic"),
    (r"samsung electro", "Samsung Electro-Mechanics"),
    (r"\bavx\b|kyocera avx", "AVX"),
    (r"yageo", "Yageo"),
    (r"vishay", "Vishay"),
    (r"texas instr|\bti\b", "Texas Instruments"),
    (r"analog devices|linear tech|\bmaxim\b", "Analog Devices"),
    (r"stmicro|\bst\b", "STMicroelectronics"),
    (r"microchip|atmel|micrel", "Microchip"),
    # The pipeline merged these into "Nexperia/NXP"; they are separate companies.
    (r"nexperia", "Nexperia"),
    (r"\bnxp\b|freescale", "NXP Semiconductors"),
    (r"infineon|international rectifier|cypress semi", "Infineon"),
    (r"\bon semi|onsemi|fairchild", "onsemi"),
    (r"\bkoa\b", "KOA Speer"),
    (r"nichicon", "Nichicon"),
    (r"molex", "Molex"),
    (r"\bjst\b", "JST"),
    (r"\b3m\b", "3M"),
    (r"measurement specialties|te connectivity", "TE Connectivity"),
    (r"intersil|renesas", "Renesas"),
]
_COMPANY_SUFFIX = re.compile(
    r"\b(corp(oration)?|inc(orporated)?|ltd|limited|gmbh|co|company|electronics?|"
    r"semiconductors?|technolog(y|ies)|group|plc|llc)\b\.?", re.I)


def canonical_manufacturer(value: object) -> str:
    """'Murata Electronics North America' -> 'Murata'; 'Keystone Electronics' -> 'Keystone'."""
    text = _INVISIBLE.sub("", "" if value is None else str(value))
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    for pattern, name in _MANUFACTURER_NAMES:
        if re.search(pattern, text, re.I):
            return name
    stripped = re.sub(r"\s+", " ", _COMPANY_SUFFIX.sub("", text)).strip(" ,.-/&")
    return stripped or text


def same_manufacturer(namespace: object, digikey_name: object) -> bool:
    """True when both names canonicalize to the same manufacturer, ignoring case."""
    return match_rank(namespace, digikey_name) is not None


def match_rank(namespace: object, digikey_name: object) -> int | None:
    """How closely a DigiKey manufacturer name fits the namespace; lower is closer.

    0: same name. 1: the canonical name is a word in DigiKey's name
    ("Microchip" in "Microchip Technology"). 2: same canonical name only, such as
    an acquired brand ("Atmel", which DigiKey uses for Rochester Electronics
    stock). None: a different manufacturer.
    """
    ours = canonical_manufacturer(namespace)
    if not ours or ours.casefold() != canonical_manufacturer(digikey_name).casefold():
        return None
    theirs = re.sub(r"\s+", " ", str(digikey_name)).strip()
    if theirs.casefold() == re.sub(r"\s+", " ", str(namespace)).strip().casefold():
        return 0
    if re.search(rf"(?<!\w){re.escape(ours)}(?!\w)", theirs, re.I):
        return 1
    return 2
