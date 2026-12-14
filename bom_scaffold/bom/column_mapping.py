"""Workstream 2: decide which BOM column holds which field.

Ported from more/bom_pipeline.py sections 1-4 (alias table, value profilers,
one-field-one-column arbitration). Deterministic, no model calls. Each column
gets a confidence tier: accepted >= 0.80, maybe 0.60-0.79, no role below 0.60.
Changes from the pipeline are listed in docs/bom-ingestion-notes.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

from ..contracts import ColumnRole
from .part_names import known_manufacturer, prefix_hint

ACCEPT_AT = 0.80
MAYBE_AT = 0.60
SAMPLE_ROWS = 200

# -- alias table --------------------------------------------------------------
# Built from the pipeline's 46-file alias list, plus common EDA/distributor
# export headers (Altium "Comment", JLCPCB "LCSC Part #", Digi-Key/Mouser
# column names) and the provenance columns of aggregated BOMs. An alias hit is
# free, deterministic and explains itself; extend this before anything else.
SYNONYMS: dict[str, list[str]] = {
    "part_identifier": [
        "part number", "partnumber", "pn", "mpn", "mpn 1",
        "manufacturer part number", "manufacturer part number 1",
        "manufacturer part no", "manufacturer part num", "manufacturer part",
        "manufacturer pn", "mfr part number", "mfr part no", "mfr part num",
        "mfr part", "mfr pn", "mfg part number", "mfg part no", "mfg part num",
        "mfg part", "mfg pn", "part no", "part name", "designation", "device",
        "component", "part", "item", "material", "material number",
        "catalog number", "catalogue number",
        "رقم القطعة", "اسم القطعة", "الصنف", "رقم الصنف",
    ],
    "quantity": [
        "qty", "quantity", "qnty", "qty per", "qty board", "qty per assy",
        "qty per board", "qty required", "amount", "count", "الكمية", "العدد",
    ],
    "reference_designators": [
        "reference designator", "reference designators", "ref des", "refdes",
        "designator", "designators", "reference", "references", "ref", "refs",
        "parts", "index", "location", "الموقع", "المرجع",
    ],
    "manufacturer": [
        "manufacturer", "manufacturer 1", "manufacturer name", "mfr", "mfr name",
        "mfg", "mfg name", "maker", "brand", "الشركة المصنعة", "المصنع",
    ],
    "description": [
        "description", "desc", "part description", "item description",
        "component description", "specs", "specification", "details", "name",
        "الوصف",
    ],
    # Altium's "Comment" and JLCPCB's "Comment" hold a value or a part name,
    # like KiCad's "Value"; the pipeline listed it twice, so "notes" won.
    "value": ["value", "val", "rating", "comment", "القيمة"],
    "package": [
        "package", "footprint", "case", "case package", "case code",
        "smd package", "pcb footprint", "mounting", "الغلاف", "التغليف",
    ],
    "unit_of_measure": ["unit", "uom", "unit of measure", "units", "الوحدة"],
    "distributor": [
        "supplier", "supplier 1", "supplier name", "distributor",
        "distributor name", "source", "seller", "vendor", "vendor name", "المورد",
    ],
    "distributor_pn": [
        "supplier part number", "supplier part number 1", "supplier pn",
        "supplier part", "supplier sku", "distributor pn",
        "distributor part number", "sku", "ref mouser", "ref digikey", "mouser",
        "mouser part number", "mouser pn", "digikey", "digi key",
        "digikey part number", "digi key part number", "digi key pn", "lcsc",
        "lcsc part", "lcsc part number", "jlcpcb part", "jlcpcb part number",
        "farnell", "farnell part number", "newark", "newark part number",
        "rs stock no", "rs part number", "supplier and ref", "order code",
        "order number", "stock code", "vendor part number", "vendor part num",
        "vendor pn", "vendor part", "رقم المورد",
    ],
    "unit_cost": [
        "price", "unit price", "cost", "unit cost", "price each",
        "price qty 1", "السعر", "التكلفة",
    ],
    "currency": ["currency", "curr", "العملة"],
    "procurement_type": [
        "procurement type", "make buy", "make or buy", "source type",
        "part type", "sourcing",
    ],
    "lifecycle_phase": ["phase", "lifecycle", "life cycle", "status", "state", "الحالة"],
    "parent_assembly": ["parent", "parent item", "assembly", "sub assembly", "used in"],
    "level": ["level", "lvl", "bom level", "indent", "depth"],
    "notes": ["notes", "note", "comments", "remark", "remarks", "ملاحظات"],
    "line_no": ["id", "no", "line", "line no", "item no", "item number", "seq"],
    # Aggregated BOMs (such as the sample_bom_corpus.csv corpus) carry their own line
    # IDs, the file each row came from, and per-field provenance.
    "line_id": ["line id", "bom line id", "line identifier"],
    "source_file": ["source file", "original file", "origin file"],
    "field_provenance": ["field provenance", "provenance"],
    "datasheet_url": ["datasheet", "datasheet url", "datasheet link", "data sheet"],
    # A distributor purchasing BOM puts the part number in the product link
    # ('Source URL', 'Product Link'). Read as its own field, never as a part
    # number: Alternate Source URL is a second link for the same row, not a
    # second part, so it gets no alternate field.
    "part_url": ["source url", "product url", "part url", "source link", "product link"],
    "populate_flag": [
        "dnp", "dni", "dnf", "do not populate", "do not place", "no stuff",
        "populate", "populated", "fitted", "fit", "mount", "mounted",
    ],
}


def normalize_header(value: object) -> str:
    """Collapse whitespace (including embedded newlines), drop punctuation, lowercase.

    Underscores count as spaces, so "part_identifier" and "Part Identifier" match.
    Embedded newlines are real: ubertooth-zero-bom.csv quotes headers such as
    'Manufacturer\\nPart Number'.
    """
    text = "" if value is None else str(value)
    text = text.replace("\n", " ").replace("\r", " ").replace("_", " ")
    text = re.sub(r"[^\w\s؀-ۿ]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip().lower()


def _build_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical, aliases in SYNONYMS.items():
        for alias in [*aliases, canonical]:
            key = normalize_header(alias)
            if index.setdefault(key, canonical) != canonical:
                raise ValueError(f"alias {alias!r} is listed for {index[key]} and {canonical}")
    return index


SYNONYM_INDEX = _build_index()

# -- header word rules ----------------------------------------------------------
# For headers that are not exact aliases but carry clear words ('Mfr. P/N',
# 'Manuf. Part Code', 'LCSC P/N'). A maker word or a distributor word plus a
# number word names the kind of part number. Whole words only, no fuzzy
# matching; exact aliases are checked first and score slightly higher.
MAKER_WORDS = {"mfr", "mfg", "manuf", "manufacturer", "maker"}
DISTRIBUTOR_WORDS = {"supplier", "vendor", "distributor", "mouser", "digikey", "lcsc", "farnell"}
NUMBER_WORDS = {"part", "pn", "no", "number", "code"}
# A header naming another kind of information about the part ('Mfr Part
# Description', 'Supplier Part Price') is not a part-number column.
OTHER_INFORMATION_WORDS = {
    "description", "desc", "name", "price", "cost", "qty", "quantity", "url", "link",
    "datasheet", "stock", "status", "lifecycle", "note", "notes", "comment", "image",
}


def header_word_role(header: object) -> tuple[str, str] | None:
    """(field, the words that gave it) for a part-number header, or None."""
    raw = "" if header is None else str(header)
    words = normalize_header(raw).replace("digi key", "digikey").split()
    found = set(words)
    number = sorted(found & NUMBER_WORDS)
    if "p n" in " ".join(words):
        number.append("p/n")
    if "#" in raw:
        number.append("#")
    if not number or found & OTHER_INFORMATION_WORDS:
        return None
    maker, distributor = sorted(found & MAKER_WORDS), sorted(found & DISTRIBUTOR_WORDS)
    if maker and not distributor:
        return "part_identifier", f"{maker[0]} + {number[0]}"
    if distributor and not maker:
        return "distributor_pn", f"{distributor[0]} + {number[0]}"
    return None

# Values that are statistically indistinguishable. Content profiling never
# overrides a header inside one of these groups: 'Supplier' and 'Manufacturer'
# both hold short repeated words, so an override there is a coin flip.
CONFUSABLE = [
    {"manufacturer", "distributor"},
    {"part_identifier", "distributor_pn", "value", "package"},
    {"description", "notes"},
    {"quantity", "unit_cost", "line_no", "level"},
]

# Headers that content must never override. Line IDs, file names and
# provenance JSON look like part numbers or free text by value alone.
HEADER_ONLY = {
    "line_id", "line_no", "source_file", "field_provenance", "datasheet_url",
    "part_url", "populate_flag", "notes", "lifecycle_phase", "parent_assembly",
    "level", "currency", "unit_of_measure", "procurement_type",
}


def confusable(a: str, b: str) -> bool:
    return any({a, b} <= group for group in CONFUSABLE)


# -- content profilers --------------------------------------------------------
# Headers lie; values rarely do. A column of '0402, 0603, SOT-23' is a package
# column whatever its header says.

RE_REFDES = re.compile(r"^[A-Z]{1,4}\d{1,4}[A-Z]?$")
RE_PKG = re.compile(
    r"^(0(1005|201|402|603|805)|1(206|210|812)|2(010|512)|SOT-?\d+|SOD-?\d+|"
    r"SO(IC|P)-?\d*|[TML]?QFP-?\d*|QFN-?\d*|BGA-?\d*|DIP-?\d*|TO-?\d+|DFN-?\d*|"
    r"SMA|SMB|SMC)", re.I)
RE_VALUE = re.compile(
    r"^\d+(\.\d+)?\s*(([pnuµmkKMR])?[FHΩR]?)(/\d+V)?(\s*[/,]\s*\d+(\.\d+)?%)?$")
# Wider than the pipeline: real MPNs contain commas (PMEG2005CT,215) and
# brackets (BM08B-SURS-TF(LF)(SN)).
RE_MPN = re.compile(r"^(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9\-_/.,+#()\[\]]{3,39}$")
# Several part numbers in one cell ('LM358DR / LM358DT'): split on a spaced '/',
# a ';' or a comma followed by a space. Never on a comma inside a token
# (PMEG2005CT,215) or an unspaced '/', which real ordering codes contain
# (APTD1608SECK/J4-PF, 1206L035/16YR, CR0805-J/-000ELF).
PART_NUMBER_SEPARATOR = re.compile(r"\s+/\s+|\s*;\s*|,\s+")
RE_DISTPN = re.compile(r"^(\d{2,4}-[A-Za-z0-9\-/]+|C\d{4,}|[A-Z0-9]{3,}-ND)$")
RE_MONEY = re.compile(r"^[$€£﷼]?\s*\d+(\.\d{1,4})?\s*(USD|EUR|SAR|GBP)?$", re.I)


def _cell_text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _fraction(values: list[str], predicate) -> float:
    return sum(1 for v in values if predicate(v)) / len(values) if values else 0.0


def profile_column(values: Sequence[object]) -> list[tuple[str, float]]:
    """Score canonical fields from the VALUES alone. The header is never consulted."""
    vals = [_cell_text(v) for v in values]
    vals = [v for v in vals if v and v.lower() != "nan"]
    if not vals:
        return []
    scores: dict[str, float] = {}

    def refdes_like(v: str) -> bool:
        tokens = [t.strip() for t in re.split(r"[,;]", v) if t.strip()]
        return bool(tokens) and sum(1 for t in tokens if RE_REFDES.match(t)) / len(tokens) >= 0.7

    scores["reference_designators"] = _fraction(vals, refdes_like)

    def quantity_like(v: str) -> bool:
        try:
            return 0 < float(v.replace(",", "")) < 10000
        except ValueError:
            return False

    quantity = _fraction(vals, quantity_like)
    if quantity > 0.9 and len(set(vals)) < max(3, len(vals) * 0.6):
        quantity += 0.15
    scores["quantity"] = min(quantity, 1.0)

    scores["package"] = _fraction(vals, lambda v: bool(RE_PKG.match(v)))
    scores["value"] = _fraction(vals, lambda v: bool(RE_VALUE.match(v)))
    scores["distributor_pn"] = _fraction(vals, lambda v: bool(RE_DISTPN.match(v)))
    scores["unit_cost"] = _fraction(vals, lambda v: bool(RE_MONEY.match(v))) * 0.9

    def mpn_like(v: str) -> bool:
        pieces = PART_NUMBER_SEPARATOR.split(v)
        return all(bool(RE_MPN.match(p)) and " " not in p for p in pieces)

    mpn = _fraction(vals, mpn_like)
    if len(set(vals)) / len(vals) > 0.6:
        mpn += 0.1
    scores["part_identifier"] = min(mpn, 1.0)

    scores["description"] = _fraction(vals, lambda v: len(v) > 15 and v.count(" ") >= 2) * 0.85

    maker = _fraction(vals, lambda v: v.replace(" ", "").replace(".", "").isalpha() and len(v) <= 30)
    if len(set(vals)) <= max(2, len(vals) * 0.25):
        maker += 0.2
    scores["manufacturer"] = min(maker, 1.0) * 0.8

    return sorted([(k, v) for k, v in scores.items() if v > 0.35],
                  key=lambda kv: kv[1], reverse=True)


# -- content verified by our own tables ------------------------------------------
# A column whose header is not recognised is accepted when its values are
# checked against the manufacturer name table or the MPN prefix rules, not just
# shaped like a field. It scores exactly ACCEPT_AT, below every header match,
# so it only takes a field no header claims.
VERIFIED_SHARE = 0.70
VERIFIED_MIN_VALUES = 3


def verified_by_tables(header: object, values: Sequence[object]) -> tuple[str, str] | None:
    """(field, reason) when the values are known manufacturers or prefix-rule MPNs."""
    vals = [_cell_text(v) for v in values]
    vals = [v for v in vals if v and v.lower() != "nan"]
    if len(vals) < VERIFIED_MIN_VALUES:
        return None
    # A header word from a confusable field ('Supplier Co.') keeps its group's meaning.
    hinted = {SYNONYM_INDEX[w] for w in normalize_header(header).split() if w in SYNONYM_INDEX}
    checks = [
        ("manufacturer", "known manufacturer names", known_manufacturer),
        ("part_identifier", "part numbers matching the MPN prefix rules",
         lambda v: bool(RE_MPN.match(v)) and " " not in v and prefix_hint(v.upper()) is not None),
    ]
    for fld, what, check in checks:
        if any(h != fld and confusable(h, fld) for h in hinted):
            continue
        share = _fraction(vals, check)
        if share >= VERIFIED_SHARE:
            return fld, f"header not recognised; {share:.0%} of sampled values are {what}"
    return None


# -- approved alternate columns ---------------------------------------------------
# A BOM may list a second part number and manufacturer for the same line
# ('MPN 2' / 'Manufacturer 2', 'Alt MPN'). The unnumbered or '1' column stays
# the primary field; the others become alternate fields, which never change
# the Part Identity.
ALTERNATE_FIELDS = {"part_identifier": "alternate_part_identifier",
                    "manufacturer": "alternate_manufacturer"}
ALTERNATE_WORDS = {"alt", "alternate", "alternative"}


def header_number(header: object) -> int | None:
    """The group digit standing alone in a header ('MPN 2' -> 2), if exactly one."""
    digits = [w for w in normalize_header(header).split() if re.fullmatch(r"\d", w)]
    return int(digits[0]) if len(digits) == 1 else None


def _is_primary_header(header: object) -> bool:
    words = set(normalize_header(header).split())
    return header_number(header) in (None, 1) and not words & ALTERNATE_WORDS


def _numbered_alias(normalized: str) -> str | None:
    """'mpn 2', 'alt manufacturer' -> the part-number or manufacturer field of the bare header."""
    words = [w for w in normalized.split() if not re.fullmatch(r"\d", w) and w not in ALTERNATE_WORDS]
    if len(words) == len(normalized.split()):
        return None
    base = " ".join(words)
    fld = SYNONYM_INDEX.get(base) or (header_word_role(base) or (None, ""))[0]
    return fld if fld in ALTERNATE_FIELDS else None


def alternate_pairs(headers: Sequence[object], roles: Sequence[ColumnRole | None]) -> list[tuple[int, int | None]]:
    """(alternate part-number column, its manufacturer column or None) for every alternate.

    A numbered column pairs with the manufacturer column of the same number
    ('MPN 2' with 'Manufacturer 2', never 'Manufacturer 1'); an unnumbered one
    with the nearest manufacturer column before it.
    """
    def columns(*fields: str) -> list[int]:
        return [i for i, r in enumerate(roles) if r and r["status"] == "accepted" and r["field"] in fields]

    makers = columns("manufacturer", "alternate_manufacturer")
    pairs: list[tuple[int, int | None]] = []
    for column in columns("alternate_part_identifier"):
        number = header_number(headers[column])
        if number is not None:
            maker = next((m for m in makers if header_number(headers[m]) == number), None)
        else:
            maker = max((m for m in makers if m < column), default=None)
        pairs.append((column, maker))
    return pairs


# -- the mapper ---------------------------------------------------------------

@dataclass
class _Claim:
    column: int
    confidence: float
    method: str
    reason: str
    alternatives: list[str]


@dataclass
class ColumnMapping:
    roles: list[ColumnRole | None]
    notes: list[str] = field(default_factory=list)


def _is_alternate(headers: Sequence[object], loser: _Claim, winner: _Claim) -> bool:
    """A losing accepted column is an alternate when its header says so or its values back it.

    'MPN 2', 'Alt MPN', a repeated 'Manufacturer', or a header whose values agree
    with the field; a bare alias such as 'Item' beside an 'MPN' column is not, and
    neither is a column recognised by its values alone, which only takes a free field.
    """
    if loser.confidence < ACCEPT_AT:
        return False
    header = headers[loser.column]
    return (not _is_primary_header(header)
            or normalize_header(header) == normalize_header(headers[winner.column])
            or loser.method.endswith("+content"))


def _label(headers: Sequence[object], column: int) -> str:
    return f'"{_cell_text(headers[column])}" (column {column + 1})'


def map_columns(headers: Sequence[object], rows: Sequence[Sequence[object]]) -> ColumnMapping:
    """Give every column at most one role; one field gets at most one column.

    Columns are keyed by position, so two columns with the same header text
    stay separate. Tier 3 is a person reading the notes, not a model.
    """
    sample = list(rows[:SAMPLE_ROWS])
    claims: dict[str, list[_Claim]] = {}

    for column, header in enumerate(headers):
        normalized = normalize_header(header)
        values = [row[column] if column < len(row) else None for row in sample]
        synonym = SYNONYM_INDEX.get(normalized) if normalized else None
        # Header words score 0.01-0.02 below an exact alias, so an alias wins a tie for the field.
        header_method, header_reason, below_alias = "synonym", f"header is an alias for {synonym}", 0.0
        word_role = None if synonym else header_word_role(header)
        if word_role:
            synonym, words = word_role
            header_method, below_alias = "header-words", 0.02
            header_reason = f"header words ({words}) name {synonym}"
        numbered = None if synonym else _numbered_alias(normalized)
        if numbered:
            synonym, header_reason = numbered, f"header names {numbered}, numbered or marked as an alternate"
        profile = profile_column(values)
        top_field, top_score = profile[0] if profile else (None, 0.0)
        verified = None if synonym else verified_by_tables(header, values)

        if synonym and top_field == synonym:
            fld, method = synonym, f"{header_method}+content"
            confidence = min(0.99 - below_alias, 0.75 - below_alias + 0.25 * top_score)
            reason = f"{header_reason}; {top_score:.0%} of sampled values agree"
        elif (synonym and synonym not in HEADER_ONLY and top_field and top_score >= 0.75
              and not confusable(synonym, top_field)):
            # Header and values disagree and the fields are distinguishable:
            # trust the values, but far below acceptance so a person looks.
            fld, confidence, method = top_field, 0.55, "content-override"
            reason = f"header suggests {synonym}, but {top_score:.0%} of sampled values look like {top_field}"
        elif synonym:
            fld, confidence, method = synonym, 0.82 - below_alias / 2, header_method
            reason = header_reason
        elif verified:
            (fld, reason), confidence, method = verified, ACCEPT_AT, "content-verified"
        elif normalized and top_field and top_score >= 0.6:
            fld, confidence, method = top_field, min(0.78, 0.45 + 0.4 * top_score), "content"
            reason = f"header not recognised; {top_score:.0%} of sampled values look like {top_field}"
        else:
            continue

        alternatives = [f for f, _ in profile if f != fld][:3]
        claims.setdefault(fld, []).append(_Claim(column, confidence, method, reason, alternatives))

    # Arbitration: one canonical field gets exactly one column. A loser retries
    # with its next-best field instead of being discarded (without this,
    # 'Supplier Part Number', 'Price Each' and 'Notes' vanish from ubertooth).
    notes: list[str] = []
    chosen: dict[int, tuple[str, _Claim]] = {}
    taken: set[str] = set()
    pending = list(claims.items())
    while pending:
        fld, candidates = pending.pop(0)
        candidates = [c for c in candidates if c.column not in chosen]
        if not candidates or fld in taken:
            continue
        # For fields with alternates, an accepted unnumbered (or '1') column is the primary.
        candidates.sort(key=lambda c: (fld in ALTERNATE_FIELDS and c.confidence >= ACCEPT_AT
                                       and _is_primary_header(headers[c.column]), c.confidence), reverse=True)
        winner = candidates[0]
        chosen[winner.column] = (fld, winner)
        taken.add(fld)
        for loser in candidates[1:]:
            if fld in ALTERNATE_FIELDS and _is_alternate(headers, loser, winner):
                chosen[loser.column] = (ALTERNATE_FIELDS[fld], _Claim(
                    loser.column, loser.confidence, loser.method,
                    f"{loser.reason}; an approved alternate beside column {winner.column + 1}", []))
                continue
            retry = next((a for a in loser.alternatives if a not in taken), None)
            if retry:
                pending.append((retry, [_Claim(
                    loser.column, max(loser.confidence - 0.25, 0.30), "fallback",
                    f"lost {fld} to column {winner.column + 1}; retried as {retry}", [])]))
            else:
                notes.append(f"{_label(headers, loser.column)} also looked like {fld}, "
                             f"but {_label(headers, winner.column)} is the better match; no role.")

    roles: list[ColumnRole | None] = [None] * len(headers)
    for column, (fld, claim) in sorted(chosen.items()):
        if claim.confidence >= ACCEPT_AT:
            status = "accepted"
        elif claim.confidence >= MAYBE_AT:
            status = "maybe"
        else:
            notes.append(f"{_label(headers, column)} was guessed as {fld} at {claim.confidence:.2f}, "
                         f"below {MAYBE_AT:.2f}; no role ({claim.reason}).")
            continue
        roles[column] = {
            "field": fld,
            "confidence": round(claim.confidence, 2),
            "status": status,
            "method": claim.method,
            "reason": claim.reason,
        }
    return ColumnMapping(roles, notes)
