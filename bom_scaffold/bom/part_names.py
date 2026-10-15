"""Workstream 2: the shared tables of manufacturer names and MPN prefix rules.

Used by the identity rules (namespaces, hints) and by the column mapper
(content-verified columns), so neither depends on the other for them.
lifecycle/manufacturers.py vendors a copy of canonical_manufacturer.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

PREFIX_RULES_PATH = Path(__file__).with_name("data") / "mpn_prefix_rules.json"

_INVISIBLE = re.compile(r"[​-‏‪-‮⁦-⁩﻿]")


def norm_text(value: object) -> str:
    """Trim, collapse inner whitespace, strip zero-width and bidi marks."""
    text = _INVISIBLE.sub("", "" if value is None else str(value))
    return re.sub(r"\s+", " ", text).strip()


# Canonical names, including well-known acquisitions, because distributor data
# lists the current owner. The explanation always names the original text.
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
GENERIC_MANUFACTURER = re.compile(
    r"^(generic|various|any|multiple|multi[\s-]?source\b.*|tbd|tbc|unknown|n/?a|none|-+|"
    r"standard|std|no[\s-]?brand|unbranded|see (description|notes))$", re.I)


def canonical_manufacturer(value: object) -> str:
    """'Murata Electronics North America' -> 'Murata'; 'Keystone Electronics' -> 'Keystone'."""
    text = norm_text(value)
    if not text:
        return ""
    for pattern, name in _MANUFACTURER_NAMES:
        if re.search(pattern, text, re.I):
            return name
    stripped = re.sub(r"\s+", " ", _COMPANY_SUFFIX.sub("", text)).strip(" ,.-/&")
    return stripped or text


@cache
def _prefix_rules() -> tuple[tuple[str, str], ...]:
    try:
        rules = json.loads(PREFIX_RULES_PATH.read_text(encoding="utf-8"))["rules"]
    except (OSError, ValueError, KeyError, TypeError):
        return ()
    pairs = []
    for prefix, label in rules.items():
        # The shipped file mixes names ("AVX" / "AVX Corp/Kyocera Corp"); canonicalise on load.
        name = label if GENERIC_MANUFACTURER.match(label) else canonical_manufacturer(label)
        pairs.append((prefix.upper(), name))
    return tuple(sorted(pairs, key=lambda pair: len(pair[0]), reverse=True))


def prefix_hint(mpn: str) -> tuple[str, str] | None:
    """Longest matching prefix rule. A hint about the maker, never identity proof."""
    return next(((p, name) for p, name in _prefix_rules() if p and mpn.startswith(p)), None)


# Further component makers, written as canonical_manufacturer returns them
# ('Bourns Inc' -> 'Bourns'). Only used to recognise a manufacturer column by
# its values; they add no renaming.
_OTHER_KNOWN_MANUFACTURERS = [
    "Abracon", "Allegro MicroSystems", "Alps Alpine", "Amphenol", "Bourns", "C&K", "Coilcraft",
    "Diodes", "Eaton", "ECS", "Epson", "Espressif", "Everlight", "Fox", "Hirose", "Infineon",
    "Intel", "ISSI", "Kingbright", "KEMET", "Keystone", "Lattice", "Linx", "Lite-On", "Littelfuse",
    "Macronix", "Micron", "Mini-Circuits", "Monolithic Power Systems", "Nordic", "Omron", "Osram",
    "Qorvo", "Raspberry Pi", "Richtek", "ROHM", "Samtec", "Seiko", "Silicon Labs", "Skyworks",
    "Sullins Connector Solutions", "Sunlord", "Taiyo Yuden", "Toshiba", "Walsin", "Winbond",
    "Wurth Elektronik", "Würth Elektronik", "Xilinx",
]


@cache
def _known_manufacturers() -> frozenset[str]:
    names = {name for _, name in _MANUFACTURER_NAMES} | set(_OTHER_KNOWN_MANUFACTURERS)
    names |= {name for _, name in _prefix_rules() if not GENERIC_MANUFACTURER.match(name)}
    return frozenset(name.casefold() for name in names)


def manufacturers_named_in(text: object) -> set[str]:
    """Canonical names of the known manufacturers a free text mentions ('MCU, STMicro' -> {'STMicroelectronics'})."""
    clean = norm_text(text)
    names = {name for pattern, name in _MANUFACTURER_NAMES if re.search(pattern, clean, re.I)}
    names |= {name for name in _OTHER_KNOWN_MANUFACTURERS
              if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", clean, re.I)}
    return names


def known_manufacturer(value: object) -> bool:
    """True when the text names a manufacturer in the name table or the prefix rules."""
    canonical = canonical_manufacturer(value)
    return bool(canonical) and canonical.casefold() in _known_manufacturers()
