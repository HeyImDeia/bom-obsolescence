"""Workstream 2: identity rules for one original BOM line.

The rules follow general BOM conventions (do-not-populate markers, EDA
placeholders, board features, electrical values, part-number shape) rather than
strings copied from one corpus. docs/bom-ingestion-notes.md lists every rule
with examples. Normalisation helpers are ported from more/bom_pipeline.py
section 5. Only accepted column roles are used; maybe roles are only explained.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from typing import Sequence

from .reading import declared_fields, make_issue
from .column_mapping import (
    ACCEPT_AT, MAYBE_AT, PART_NUMBER_SEPARATOR, SYNONYM_INDEX, alternate_pairs, normalize_header,
)
from .distributor_numbers import catalogue_note, distributor_name, distributor_sku_pattern
from .part_names import GENERIC_MANUFACTURER, canonical_manufacturer, manufacturers_named_in, norm_text, prefix_hint
from ..contracts import (
    BomLine, ColumnRole, Evidence, IdentityResult, Issue, Outcome, PartIdentity,
)

# A manufacturer filled in by joining against another source counts as observed
# only when Student 2 has checked that source. px4_master was checked on 2026-09-16:
# the published file has "Mfg Part Num" and "Mfg Name" columns, and its rows
# for STM32F405RGT6 (STMicroelectronics) and ERJ-2RKF1001X (Panasonic - ECG)
# match the corpus rows joined from it.
VERIFIED_JOIN_SOURCES: dict[str, dict] = {
    "px4_master": {
        "source_locator": "https://github.com/pixhawk/Hardware/blob/master/A_PX4_PARTS_DATABASE.csv",
        "publisher": "PX4 / Pixhawk Hardware project",
        "retrieved_at": "2026-09-16T19:08:07+00:00",
        "limitations": [
            "The manufacturer came from an exact part-number match against another product's parts database; the BOM row itself does not state it.",
            "retrieved_at is when Student 2 checked the database layout and two sample rows (STM32F405RGT6, ERJ-2RKF1001X); when the original join ran is unknown, and this row was not re-checked.",
            "The database does not date its rows.",
        ],
    },
}


# -- text normalisation (pipeline section 5) --------------------------------------

def norm_mpn(value: object) -> str:
    """Uppercase, remove whitespace, strip end punctuation. Nothing else.

    LM358DR and LM358DRG4 are different orderable parts with different
    lifecycle status, so packaging suffixes are never removed here.
    """
    text = re.sub(r"\s+", "", norm_text(value).upper())
    return text.strip(".,;:-_")


_MULTIPLE_MANUFACTURERS = re.compile(r";|\||\bor\b", re.I)


# Digi-Key product pages carry the manufacturer part number in the path:
# /en/products/detail/<manufacturer>/<MPN>/<digikey-pn>, and the older form
# /product-detail/<locale>/<manufacturer>/<MPN>/<digikey-pn>. The locale sits
# before or after 'products/detail' depending on the age of the page, so both
# positions are optional here.
_DIGIKEY_DETAIL = re.compile(
    r"digikey\.[a-z.]+"
    r"(?:/[a-z]{2}(?:-[a-z]{2})?)?"
    r"/(?:products?(?:/detail)?|product-detail)"
    r"(?:/[a-z]{2}(?:-[a-z]{2})?)?"
    r"/([^/?#]+)/([^/?#]+)", re.I)


def identifier_from_url(url: object) -> tuple[str | None, str | None, str]:
    """Read the part number a Digi-Key product URL names.

    Returns ``(identifier, manufacturer slug, kind)``. ``kind`` is ``"mpn"``
    when the path slot is a manufacturer part number, ``"distributor"`` when it
    is a Digi-Key number (-ND suffix, or C plus digits), and ``""`` when the URL
    is not a Digi-Key product page. The identifier is returned as written, not
    normalised, so the caller reports what it observed. Only Digi-Key URLs are
    read; Mouser, LCSC and marketplace links are left alone.
    """
    text = norm_text(url)
    match = _DIGIKEY_DETAIL.search(text) if text else None
    if match is None:
        return None, None, ""
    slug, slot = norm_text(match.group(1)), norm_text(match.group(2))
    if distributor_sku_pattern(slot)[0]:
        return slot, slug, "distributor"
    if not mpn_shaped(slot):
        return None, slug, ""
    return slot, slug, "mpn"


def _same_part(a: str, b: str) -> bool:
    a, b = norm_mpn(a), norm_mpn(b)
    return a == b or re.sub(r"[^A-Z0-9]", "", a) == re.sub(r"[^A-Z0-9]", "", b)


# -- classification rules ---------------------------------------------------------

# Do-not-populate markers. Strong markers count anywhere in the cell; weak ones
# only as the whole cell or before brackets ("NA(10k)").
_DNP_STRONG = {"DNP", "DNI", "DNF", "DNM", "NOPOP", "NOSTUFF", "NOFIT", "UNFITTED", "UNPOPULATED"}
_DNP_WEAK = {"NA", "N/A", "N.A", "N.A.", "NC", "NF", "NP", "NM", "-", "--", "NONE", "OMIT", "NO FIT", "NO POP", "NO STUFF"}
_DNP_BEFORE_BRACKET = re.compile(r"^(N\.?A\.?|N/A|NF|NP|NM|NC|DNP|DNI|DNF)\s*[(\[]")
_DNP_PHRASE = re.compile(
    r"\b(DO\s*NOT\s*(POPULATE|PLACE|FIT|MOUNT|INSTALL|STUFF|ASSEMBLE)|"
    r"NOT\s*(FITTED|POPULATED|PLACED|MOUNTED|ASSEMBLED|INSTALLED))\b")

_PLACEHOLDER_WORDS = {"TBD", "TBC", "TBA", "VAL", "VALUE", "PART", "PARTNUMBER", "MPN", "PN", "~"}

_QUANTITY_WORDS = {"AR", "A/R", "ASREQ", "ASREQUIRED", "ASNEEDED", "REF", "REFERENCE", "TBD",
                   "-", "--", "N/A", "NA", "X"}
_LABEL_WORDS = {"TOTAL", "REVISION", "APPROVED", "APPROVAL", "SIGNATURE", "DRAWN", "CHECKED",
                "DATE", "DEPT", "TITLE", "PAGE"}

_MAKE = re.compile(r"^(make|manufactured|manufacture|fabricated|fabricate|in[\s-]?house|internal|"
                   r"printed|3d[\s-]?printed|machined)\b", re.I)

_FEATURE_WORDS = {
    "FIDUCIAL": "a fiducial mark", "FID": "a fiducial mark", "TESTPAD": "a test pad",
    "TESTPOINT": "a test point", "LOGO": "a logo", "NETTIE": "a net tie",
    "MOUNTINGHOLE": "a mounting hole", "VIA": "a via",
}
_FEATURE_PAIRS = [
    ({"MOUNTING", "MOUNT"}, {"HOLE", "HOLES"}, "a mounting hole"),
    ({"TEST"}, {"PAD", "POINT"}, "a test point"),
    ({"NET"}, {"TIE"}, "a net tie"),
    ({"SOLDER"}, {"JUMPER", "BRIDGE"}, "a solder jumper"),
    ({"PCB"}, {"ANT", "ANTENNA", "TRACE"}, "a PCB trace antenna"),
    ({"CE", "FCC", "ROHS", "WEEE", "UL", "ESD", "ANTISTATIC"},
     {"SIGN", "LOGO", "MARK", "MARKING", "SYMBOL"}, "a marking or logo"),
]
_JUMPER_STATES = {"OPEN", "OPENED", "CLOSED", "SOLDERED", "UNSOLDERED", "SHORTED", "BRIDGED"}
_FOOTPRINT_FEATURES = {"FIDUCIAL", "TESTPAD", "LOGO", "NETTIE", "SJ", "MOUNTINGHOLE"}

_SI = "pPnNuUµμmMkKgG"
_VALUE_TOKEN = re.compile(rf"^[~±+\-]?\d+(?:[.,]\d+)?[{_SI}]?(?:F|H|Ω|R|OHMS?|V|W|A|HZ|%)?$", re.I)
_RCODE_TOKEN = re.compile(rf"^\d{{1,3}}[{_SI}Rr]\d{{1,2}}(?:F|H|Ω)?$")   # 4k7, 1R5, 4u7, 2n2
_UNIT_TOKEN = re.compile(rf"^[{_SI}]?(?:F|H|Ω|OHMS?|V|W|A|HZ)$", re.I)
# Ratings, dielectrics and chip sizes, including footprint-style sizes such as
# 'R0603' or 'C0805' that EDA exports append to values ('12.1k/1%/R0603').
_RATING_TOKEN = re.compile(
    r"^(\d+(?:[.,]\d+)?(?:V|W|A|%|PPM)|1/\d+W|X[5-8][RSTP]|C0G|COG|NP0|NPO|Y5V|Z5U|"
    r"[A-Z]{0,2}(?:01005|0201|0402|0603|0805|1206|1210|1812|2010|2512))$", re.I)
_MPN_CHARS = re.compile(r"^[A-Z0-9][A-Z0-9\-_/.,+#:]*$")   # ':' for Micron die revisions (MT41K256M16HA-125:E)
_REFDES_TOKEN = re.compile(r"^[A-Z]{1,3}\d{1,3}[A-Z]?$")   # C12, U3, SW1
_BRACKETED = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")


def without_brackets(text: str) -> str:
    """'KSZ9031RNXCC(QFN48_1DRILL(PADPITCH-0.5MM))' -> 'KSZ9031RNXCC'. Nested groups too."""
    previous = None
    while previous != text:
        previous, text = text, _BRACKETED.sub(" ", text)
    return norm_text(text)


def _words(text: object) -> set[str]:
    tokens = [t for t in re.split(r"[^A-Z0-9]+", norm_text(text).upper()) if t]
    return set(tokens) | {re.sub(r"\d+$", "", t) for t in tokens}


def not_populated_marker(identifier: str) -> bool:
    text = norm_text(identifier).upper()
    if not text:
        return False
    if text in _DNP_STRONG or text in _DNP_WEAK or _DNP_BEFORE_BRACKET.match(text) or _DNP_PHRASE.search(text):
        return True
    return any(token in _DNP_STRONG for token in re.split(r"[\s()\[\]{},;]+", text))


def strong_not_populated_marker(text: str) -> bool:
    """For value, description and quantity cells, where '-' or 'NA' mean other things."""
    upper = norm_text(text).upper()
    return bool(upper) and (upper in _DNP_STRONG or bool(_DNP_PHRASE.search(upper)))


def populate_flag_says_not_fitted(header: str, cell: str) -> bool:
    value = norm_text(cell).lower()
    if not value:
        return False
    if re.search(r"\b(dnp|dni|dnf|do not|no stuff)\b", normalize_header(header)):
        return value in {"x", "yes", "y", "true", "1", "dnp", "dni", "dnf"}
    return value in {"no", "n", "false", "0", "dnp", "dni", "dnf", "not fitted", "nf"}


def is_placeholder(identifier: str) -> bool:
    text = norm_text(identifier).upper()
    return bool(re.search(r"[*?]", text)) or text.replace(" ", "") in _PLACEHOLDER_WORDS \
        or bool(re.fullmatch(r"X{2,}", text))


def _label_like(cell: str) -> bool:
    text = norm_text(cell)
    if not text:
        return False
    return text.endswith((":", "=")) or bool(_words(text) & _LABEL_WORDS) \
        or normalize_header(text) in SYNONYM_INDEX


def is_document_row(identifier: str, quantity: str | None, other_cells: Sequence[str]) -> bool:
    """Title-block or footer text read as a line: a wordy quantity and a label-like row."""
    if quantity is None:
        return False
    text = norm_text(quantity)
    if not text or re.search(r"\d", text) or text.upper().replace(" ", "") in _QUANTITY_WORDS:
        return False
    if not re.search(r"\d", identifier):
        return True
    return any(_label_like(cell) for cell in [identifier, *other_cells])


def board_feature(identifier: str, footprint: str | None) -> str | None:
    """Name the board feature an identifier (or, failing that, its footprint) describes."""
    words = _words(identifier)
    for word, name in _FEATURE_WORDS.items():
        if word in words:
            return name
    for first, second, name in _FEATURE_PAIRS:
        if words & first and words & second:
            return name
    if words & _JUMPER_STATES:
        return "a jumper setting"
    if footprint:
        footprint_words = _words(footprint)
        if footprint_words & _FOOTPRINT_FEATURES or (
                footprint_words & {"MOUNTING", "MOUNT"} and footprint_words & {"HOLE", "HOLES"}):
            return f'a board feature (footprint "{norm_text(footprint)}")'
    return None


def is_value_only(identifier: str) -> bool:
    """'22R', '220nF', '4k7', '100nF 50V X7R', '0R(Board_Mounted)', '12.1k/1%/R0603'."""
    tokens = [t for t in re.split(r"[\s/\\,;_]+", without_brackets(identifier)) if t]
    has_value = False
    for token in tokens:
        if _VALUE_TOKEN.match(token) or _RCODE_TOKEN.match(token):
            has_value = True
        elif not (_UNIT_TOKEN.match(token) or _RATING_TOKEN.match(token)):
            return False
    return has_value


def is_description(identifier: str) -> bool:
    """No digits at all, or a word of 3+ letters without digits among several words.

    Bracketed notes are ignored, so 'AMS1117-1.2 (INDUSTRIAL)' is not a description.
    """
    text = without_brackets(identifier)
    if not re.search(r"\d", text):
        return True
    words = text.split(" ")
    return len(words) > 1 and any(
        not re.search(r"\d", w) and len(re.sub(r"[\W\d_]", "", w)) >= 3 for w in words)


def eda_symbol_name(identifier: str, corroborated: bool) -> bool:
    """Whether a cell value is an EDA library or symbol name, not a part number.

    ``corroborated`` is True when the line names a manufacturer for the value; a
    corroborated value is kept whatever it looks like, because the BOM's own
    evidence outranks a shape rule.
    """
    base = norm_mpn(without_brackets(identifier))
    if _EDA_LIBRARY.match(base) or _EDA_CATEGORY.match(base):
        return True
    return "_" in base and not corroborated


# Part-number-shaped tokens in a line's text (the description, value and
# part-number cells) that name something else: packages ('SOD-123FL',
# '56HTSSOP', '4-SMD'), pin counts ('12-Pin', '5WAY'), dimensions
# ('5x3.2mm', '23+6mm'), capacities ('16GB', '128Mb', '256KB', '2800mAh'),
# temperatures, standards ('DIN912', 'AEC-Q100'), screw sizes ('M2.5') and EDA
# symbol names ('CONN_01X02'). A token is judged whole, so 'M24128' (an ST
# EEPROM) survives where 'M2.5' does not.
_PACKAGE_TOKEN = re.compile(
    r"^(\d+-?)?[HVWUXT]?(SOT|SOD|SOIC|SOP|SSOP|TSSOP|MSOP|SON|QFN|DFN|[TLM]?QFP|BGA|LGA|DIP|PDIP|TO|"
    r"SMA|SMB|SMC|SC|PLCC|WLCSP|DPAK|D2PAK|SO|SMD)-?\d*([-_X]\d+)*[A-Z]{0,3}$")
_NOT_A_PART_TOKEN = re.compile(
    r"^(\d+(\.\d+)?([X+]\d+(\.\d+)?)*(MM|CM|M|IN|MILS?)|\d+X\d+|\d+-?(PINS?|POS|WAYS?|P)|\d+(GB|MB|TB|KB|MAH|AH|WH)|[-+]?\d+°?C|"
    r"AEC-Q\d+|USB\d.*|RS-?\d{3}|IEEE.*|802\.\d.*|(LP)?DDR\d.*|PCIE.*|UL\d+|CAT\d.*|M\d+(\.\d+)?X\d+.*|M\d+\.\d+|"
    r"(DIN|ISO|ANSI|JIS|ASTM|GOST)-?\d+.*|"
    r"(CONN?|HDR|HEADER|PIN|JUMPER|TP)_.*)$")
_TEXT_TOKEN_SPLIT = re.compile(r"[\s,;]+")

# EDA library and symbol names, which an EDA export writes in the column a part
# number would be in ('Device', 'Designation', 'Component'). The same column also
# holds real part numbers (KSZ9031RNX, RCLAMP0524P, BAT54C(SOT23-3)), so the column
# is still read and each value is judged:
#
#  - an Eagle library name: a one- or two-letter component class, a hyphen, a
#    two-to-four-letter library name, then a digit or an underscore
#    ('R-EU_R0402_TI', 'C-EUC0603_DWS', 'L-USL0402_TI'). Kept deliberately narrower
#    than letters-hyphen-letters, because 'EEU-FR1V681' (Panasonic),
#    'ECS-TXO-3225MV-100-TR', 'FIX-MAE-5TV' and 'HL-AF-5060H271BU46FU79GC-S1-THL'
#    are real parts with the same shape and must survive;
#  - a category path ('LED/RED/0603');
#  - an underscore in the value itself when the BOM names no manufacturer to
#    corroborate it ('R_0R0R(NA)', 'NPN-TRANSISTOR_SOT23', 'SMALL_SMD_CRYSTAL_1').
#    An underscore inside brackets is a note ('MISB-SWMM-5B-LF(USB_MICRO)'), and a
#    value the BOM corroborates with a manufacturer is kept
#    ('SR105U/SR_FRS_0W5U').
_EDA_LIBRARY = re.compile(r"^[A-Z]{1,2}-[A-Z]{2,4}[_\d]")
_EDA_CATEGORY = re.compile(r"^[A-Z]{3,}/[A-Z]+/\d")


def _part_number_token(token: str) -> bool:
    upper = token.upper()
    return (mpn_shaped(token) and not is_value_only(token) and not _RATING_TOKEN.match(upper)
            and not _PACKAGE_TOKEN.match(upper) and not _NOT_A_PART_TOKEN.match(upper)
            and not (len(upper) <= 4 and _REFDES_TOKEN.match(upper))
            and not ("+" in upper and all(is_value_only(piece) for piece in upper.split("+"))))


def part_numbers_in_text(view: _View, cells: Sequence[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """(where, cell text, token) for each distinct part-number-shaped token in the
    given (label, field) cells. Notes are never read."""
    found: dict[str, tuple[str, str, str]] = {}
    for where, name in cells:
        text = norm_text(view.cell(name))
        for token in _TEXT_TOKEN_SPLIT.split(text):
            token = token.strip("()[]{}\"'.:")
            if token and _part_number_token(token):
                found.setdefault(norm_mpn(token), (where, text, token))
    return list(found.values())


# -- part numbers recovered from cells the identity does not read -----------------
# Some BOMs keep the ordering code somewhere other than a part-number column: in
# the footprint column (hackrf-jellybean-bom.ods: 'Footprint' = 'ERJ-3GEY0R00V'),
# or in a column the mapper rated only 'maybe' (odrive-v3.4-24v-bom.csv: 'LibRef'
# = 'GRM188R61C225KE15D' at 0.78). The recovery is deliberately narrow, because
# the whole column is a footprint or a symbol name in other files:
#
# - only the cells the identity does not already read: a column accepted as
#   'package', and a column the mapper rated 'maybe' as part number or package.
#   The description and value cells are read by the rule above, which accepts any
#   part number, so extending this rule to them would loosen it, not tighten it;
# - the whole cell must be the part number (no space, no '_': EDA footprint and
#   symbol names are written with underscores, 'MICRO_JST_7', 'microUSB3B_SM_v2',
#   'R-EU_R0402_TI_0R', 'MX25U1635EM1I-10G_SOP8_150mil'), and it must pass the
#   electrical-value, rating, package, dimension and designator filters;
# - a prefix rule must corroborate it: three or more characters (the two- and
#   three-letter entries cover several makers: 'LM' alone is filed for Texas
#   Instruments, 'MIC' matches the footprint 'MICRO_JST_7') and a single named
#   company, never a 'Multi-source' entry.
#
# A prefix rule is a hint, not identity proof, so the candidate stays ambiguous
# for an exact part-number lookup to confirm (docs/bom-ingestion-notes.md).
_RECOVERY_ACCEPTED = ("package",)
_RECOVERY_MAYBE = ("part_identifier", "package")
_MIN_PREFIX = 3
RECOVERY_CODES = ("value_only", "description_only", "missing_identifier", "no_identifier_column")


def _corroborating_hint(token: str) -> tuple[str, str] | None:
    """The prefix rule for a candidate, when that rule is specific enough to count."""
    hint = prefix_hint(token.upper())
    if hint is None or len(hint[0]) < _MIN_PREFIX or GENERIC_MANUFACTURER.match(hint[1]):
        return None
    return hint


def _recovery_cells(view: _View) -> list[tuple[int, str, str, str, float | None]]:
    """(index, header, field, role status, role confidence) for the cells a part number
    may be recovered from: an accepted package column, and a maybe part-number or
    package column. Notes, quantities, designators and links are never read."""
    found: list[tuple[int, str, str, str, float | None]] = []
    for index, role in enumerate(view.line.get("column_roles") or []):
        if not role:
            continue
        field, status = role.get("field"), role.get("status")
        if status == "accepted" and field in _RECOVERY_ACCEPTED:
            found.append((index, _header_at(view.line, index), field, status, None))
        elif status == "maybe" and field in _RECOVERY_MAYBE:
            found.append((index, _header_at(view.line, index), field, status, role.get("confidence")))
    return found


def _recovered_part_numbers(view: _View) -> list[tuple[int, str, str, str, float | None, str]]:
    """(index, header, cell text, token, maybe confidence, hint) for each recoverable cell
    whose whole value is a part number with a corroborating prefix rule."""
    found: dict[str, tuple[int, str, str, str, float | None, str]] = {}
    cells = view.line["raw_cells"]
    for index, header, _field, _status, confidence in _recovery_cells(view):
        text = norm_text(cells[index] or "")
        if not text or re.search(r"\s", text) or "_" in text or not _part_number_token(text):
            continue
        hint = _corroborating_hint(text)
        if hint is None:
            continue
        found.setdefault(norm_mpn(text),
                         (index, header, text, text, confidence, f'{hint[0]} is listed for {hint[1]}'))
    return list(found.values())


def _distributor_number_candidate(sku: str) -> tuple[str, str] | None:
    """(distributor, part number) that the number's own numbering states, if any.

    Only Mouser's numbering carries the manufacturer's ordering code
    ('579-TC2117-3.3VDBTR' -> 'TC2117-3.3VDBTR'); it must also look like a part
    number on its own. Digi-Key and LCSC numbers state nothing, and no other
    distributor's numbering is read: those need a catalogue cross-reference, which
    this codebase does not make (bom_scaffold/bom/distributor_numbers.py).
    """
    pattern, embedded = distributor_sku_pattern(sku)
    if pattern != "Mouser" or not embedded or re.search(r"\s", embedded):
        return None
    if not _part_number_token(embedded):
        return None
    return pattern, embedded


def split_part_numbers(text: str) -> list[str]:
    """'LM358DR / LM358DT' -> ['LM358DR', 'LM358DT'], each once; [] unless every piece is a part number.

    '10k / 1%', 'OPA2350UA/2K5' (a reel suffix) and bracketed notes are never split.
    """
    if re.search(r"[()\[\]]", text):
        return []
    pieces = [p.strip() for p in PART_NUMBER_SEPARATOR.split(text)]
    if len(pieces) < 2 or not all(p and " " not in p and mpn_shaped(p) and not is_value_only(p) for p in pieces):
        return []
    return list(dict.fromkeys(pieces))


def mpn_shaped(identifier: str) -> bool:
    """Letters and digits (or 6+ digits, dashes allowed), 4-40 characters, part-number symbols.

    Checked outside brackets: rule 9A keeps bracket text in the candidate as a
    note, so 'SWPA4018S1R5NT(1.5uH/3.35A/DCR<0.1R/CD43)' is judged on its base.
    """
    base = norm_mpn(without_brackets(identifier))
    if not 4 <= len(base) <= 40 or not _MPN_CHARS.match(base):
        return False
    digits = len(re.findall(r"\d", base))
    if re.search(r"[A-Z]", base):
        return digits > 0
    return digits >= 6 and bool(re.fullmatch(r"\d[\d-]*\d", base))   # Wurth 742792664, TE 5-146135-4


# -- one line --------------------------------------------------------------------

@dataclass
class _View:
    line: BomLine
    accepted: dict[str, int]
    maybe: list[tuple[int, ColumnRole]]

    def cell(self, name: str) -> str | None:
        index = self.accepted.get(name)
        if index is None:
            return None
        value = self.line["raw_cells"][index]
        return "" if value is None else value

    def header(self, name: str) -> str:
        index = self.accepted.get(name)
        return _header_at(self.line, index) if index is not None else ""


def _header_at(line: BomLine, index: int) -> str:
    headers = line.get("headers") or []
    return norm_text(headers[index]) if index < len(headers) else ""


@dataclass
class _Manufacturer:
    raw: str = ""
    canonical: str = ""
    observed: bool = False
    code: str = "manufacturer_not_observed"
    reason: str = "no column is accepted as manufacturer"
    source: str = ""
    join_source: str | None = None


@dataclass
class _Class:
    category: str   # "mpn", "unresolved" or "unsupported"
    code: str = ""
    reason: str = ""


_NO_PROVENANCE = object()


def _valid_role(role: object) -> bool:
    if not isinstance(role, dict) or not isinstance(role.get("field"), str):
        return False
    confidence = role.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return False
    if role.get("status") == "accepted":
        return confidence >= ACCEPT_AT
    if role.get("status") == "maybe":
        return MAYBE_AT <= confidence < ACCEPT_AT
    return False


def _line_problems(line: object) -> list[str]:
    if not isinstance(line, dict):
        return ["it is not a dictionary"]
    problems = [f"{key} must be a non-empty string"
                for key in ("line_id", "source_file", "source_location")
                if not isinstance(line.get(key), str) or not line.get(key)]
    cells = line.get("raw_cells")
    if not isinstance(cells, list) or not all(c is None or isinstance(c, str) for c in cells):
        return [*problems, "raw_cells must be a list of strings or None"]
    headers = line.get("headers")
    if headers is not None and (not isinstance(headers, list) or len(headers) != len(cells)):
        problems.append("headers must have one entry per cell")
    roles = line.get("column_roles")
    if roles is not None:
        if not isinstance(roles, list) or len(roles) != len(cells):
            problems.append("column_roles must have one entry per cell")
        else:
            problems += [f"column_roles[{i}] is not a valid ColumnRole"
                         for i, role in enumerate(roles) if role is not None and not _valid_role(role)]
    return problems


def _build_view(line: BomLine, scope: str, location: str) -> tuple[_View | None, list[Issue], str]:
    roles = line.get("column_roles")
    if roles is not None:
        accepted: dict[str, int] = {}
        maybe: list[tuple[int, ColumnRole]] = []
        for index, role in enumerate(roles):
            if role is None:
                continue
            if role["status"] == "accepted":
                accepted.setdefault(role["field"], index)
            else:
                maybe.append((index, role))
        return _View(line, accepted, maybe), [], "complete"
    headers = line.get("headers")
    if headers is None:
        return None, [make_issue("input", "no_column_information",
                                 "The BomLine has neither column_roles nor headers, so no cell can be identified.",
                                 scope, location)], "failed"
    accepted = {}
    for index, header in enumerate(headers):
        fld = SYNONYM_INDEX.get(normalize_header(header))
        if fld:
            accepted.setdefault(fld, index)
    return _View(line, accepted, []), [make_issue(
        "uncertainty", "column_roles_missing",
        "The BomLine has no column_roles, so columns were matched by header aliases only (no value checks or confidence).",
        scope, location)], "partial"


def _read_provenance(view: _View, scope: str, location: str, issues: list[Issue]) -> object:
    """_NO_PROVENANCE, a dict of tags, or None when the cell cannot be read."""
    cell = view.cell("field_provenance")
    if cell is None:
        return _NO_PROVENANCE
    if not cell.strip():
        return {}
    try:
        data = json.loads(cell)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        issues.append(make_issue(
            "uncertainty", "provenance_unreadable",
            "The field_provenance cell is not a JSON object, so observed and derived values cannot be told apart.",
            scope, location))
        return None
    return data


def _read_manufacturer(view: _View, provenance: object) -> _Manufacturer:
    cell = view.cell("manufacturer")
    if cell is None:
        return _Manufacturer()
    raw = norm_text(cell)
    if not raw:
        return _Manufacturer(reason="the manufacturer cell is empty")
    return _manufacturer_info(raw, provenance, f'manufacturer column "{view.header("manufacturer")}"')


def _manufacturer_info(raw: str, provenance: object, column_label: str) -> _Manufacturer:
    """One manufacturer cell value, checked the way the primary manufacturer cell is checked."""
    info = _Manufacturer(raw=raw, canonical=canonical_manufacturer(raw))
    if provenance is None:
        info.reason = f'manufacturer "{raw}" cannot be checked against unreadable provenance'
        return info
    if provenance is _NO_PROVENANCE:
        info.source = column_label
    else:
        tag = provenance.get("manufacturer")
        join = tag.split(":", 1)[1] if isinstance(tag, str) and tag.startswith("joined:") else None
        if tag == "observed":
            info.source = 'manufacturer observed in the original BOM (provenance "observed")'
        elif join in VERIFIED_JOIN_SOURCES:
            info.join_source = join
            info.source = f'manufacturer from the checked source "{join}" (provenance "{tag}")'
        elif join:
            info.reason = f'manufacturer "{raw}" came from the join "{join}", which has not been checked as a source'
            return info
        elif isinstance(tag, str):
            info.reason = f'manufacturer "{raw}" is tagged "{tag}" in provenance, not observed'
            return info
        else:
            info.reason = f'the provenance has no manufacturer tag, so "{raw}" is not treated as observed'
            return info
    if not_populated_marker(raw):
        info.reason = f'manufacturer cell "{raw}" marks a part that is not fitted, not a company'
    elif GENERIC_MANUFACTURER.match(raw):
        info.reason = f'manufacturer "{raw}" names no single company'
    elif _MULTIPLE_MANUFACTURERS.search(raw):
        info.code, info.reason = "multiple_manufacturers", f'manufacturer "{raw}" lists more than one company'
    elif raw.endswith((":", "=")):
        info.reason = f'manufacturer cell "{raw}" looks like a label, not a company'
    else:
        info.observed = True
    return info


def _alternate_manufacturer_cells(view: _View) -> list[tuple[str, str]]:
    """(header, cell text) for every populated alternate manufacturer cell on this line
    that may describe this line's own part.

    Only a repeated header of the primary manufacturer column qualifies (the mapper's
    duplicate-column alternate: two 'Manufacturer' columns, as in
    mch2022-badge-bom.csv). An 'Alt Manufacturer' or 'Manufacturer 2' column names the
    maker of an alternate part, never this line's manufacturer. A maker column already
    paired with an alternate part-number column is left out too: it describes that
    alternate, not this line's part.
    """
    roles = view.line.get("column_roles")
    headers = view.line.get("headers")
    if not roles or not headers:
        return []
    primary = view.accepted.get("manufacturer")
    if primary is None:
        return []
    claimed = {maker for _, maker in alternate_pairs(headers, roles) if maker is not None}
    cells = view.line["raw_cells"]
    found: list[tuple[str, str]] = []
    for index, role in enumerate(roles):
        if (role and role["status"] == "accepted" and role["field"] == "alternate_manufacturer"
                and index not in claimed
                and normalize_header(headers[index]) == normalize_header(headers[primary])):
            text = norm_text(cells[index] or "")
            if text:
                found.append((_header_at(view.line, index), text))
    return found


def _apply_alternate_manufacturer(view: _View, manufacturer: _Manufacturer,
                                  provenance: object, notes: list[str]) -> _Manufacturer:
    """Row-level fallback: when the accepted manufacturer column's cell is empty on a
    row, a populated repeated-header alternate manufacturer cell on that row may supply
    the manufacturer, under the same validation and provenance rules as the primary cell.

    A non-empty primary cell is never replaced or merged. Alternates that disagree
    with it stay silent when they agree (case-insensitive canonical names) and are
    exposed for review when they do not. A fallback that fails validation keeps the
    empty-cell reason, so the line stays eligible for a lookup by part number alone.
    """
    alternates = _alternate_manufacturer_cells(view)
    if not alternates:
        return manufacturer
    primary_header = view.header("manufacturer")
    if not manufacturer.raw:
        if len({canonical_manufacturer(text).casefold() for _, text in alternates}) > 1:
            listed = ", ".join(f'"{text}" under "{header}"' for header, text in alternates)
            notes.append(f'The manufacturer column "{primary_header}" is empty on this row, and its alternate '
                         f'manufacturer columns disagree ({listed}), so no manufacturer is taken from them.')
            return manufacturer
        header, text = alternates[0]
        info = _manufacturer_info(text, provenance, f'alternate manufacturer column "{header}"')
        if info.observed:
            notes.append(f'The manufacturer column "{primary_header}" is empty on this row; the alternate '
                         f'manufacturer column "{header}" supplied "{text}".')
            return info
        notes.append(f'The manufacturer column "{primary_header}" is empty on this row; the alternate '
                     f'manufacturer column "{header}" says "{text}", but {info.reason}.')
        return manufacturer
    conflicting = [(header, text) for header, text in alternates
                   if canonical_manufacturer(text).casefold() != canonical_manufacturer(manufacturer.raw).casefold()]
    if conflicting:
        header, text = conflicting[0]
        notes.append(f'The alternate manufacturer column "{header}" says "{text}", which disagrees with the '
                     f'manufacturer column "{primary_header}" ("{manufacturer.raw}"); the primary column stays '
                     f'authoritative and the alternate is listed for review.')
    return manufacturer


def _classify(view: _View, identifier: str, identifier_field: str | None,
              manufacturer: _Manufacturer, sku: str) -> _Class:
    flag = view.cell("populate_flag")
    if flag and populate_flag_says_not_fitted(view.header("populate_flag"), flag):
        return _Class("unsupported", "not_populated",
                      f'the "{view.header("populate_flag")}" column says "{norm_text(flag)}", so the part is not fitted')
    if identifier and not_populated_marker(identifier):
        return _Class("unsupported", "not_populated", f'"{identifier}" marks a part that is not fitted (do not populate)')
    for name in ("quantity", "value", "description"):
        cell = view.cell(name)
        if cell and strong_not_populated_marker(cell):
            return _Class("unsupported", "not_populated",
                          f'the {name} cell "{norm_text(cell)}" marks a part that is not fitted')

    quantity = view.cell("quantity")
    others = [view.cell(name) or "" for name in ("manufacturer", "description", "value", "package")]
    if is_document_row(identifier, quantity, others):
        return _Class("unsupported", "document_row",
                      f'the row reads as title-block or footer text (quantity "{norm_text(quantity)}"), not a part')

    if not identifier:
        if sku:
            return _Class("unresolved", "distributor_only",
                          f'only a distributor number ("{sku}") is given, and a distributor number is not a manufacturer part number')
        if identifier_field is None:
            return _Class("unresolved", "no_identifier_column",
                          "no column is accepted as a part number or value, so there is no identifier to read")
        return _Class("unresolved", "missing_identifier", "the part-number cell is empty and no distributor number is given")

    # Some BOMs copy the distributor number into the part-number column
    # (Mutable Instruments: '81-GCM1555C1H180FA6J' in both). Without a
    # manufacturer that is a distributor-only line, not an MPN.
    if sku and norm_mpn(identifier) == norm_mpn(sku) and not manufacturer.observed:
        _, embedded = distributor_sku_pattern(sku)
        hint = f'; it contains "{embedded}", which may be the manufacturer part number but is not confirmed' if embedded else ""
        return _Class("unresolved", "distributor_only", f'the part-number cell repeats the distributor number "{sku}"{hint}')

    if is_placeholder(identifier):
        return _Class("unsupported", "placeholder_identifier", f'"{identifier}" is a placeholder, not a part number')

    procurement = norm_text(view.cell("procurement_type"))
    if procurement and _MAKE.match(procurement):
        return _Class("unsupported", "make_part",
                      f'procurement type "{procurement}" marks a part made in-house, which has no manufacturer lifecycle to look up')

    shaped = mpn_shaped(identifier)
    feature = board_feature(identifier, None if shaped else view.cell("package"))
    if feature:
        return _Class("unsupported", "board_feature", f'"{identifier}" is {feature}, not a purchased part')

    if re.fullmatch(r"[0-9]+", identifier):
        if len(identifier) >= 6 or (manufacturer.observed and len(identifier) >= 4):
            return _Class("mpn")
        return _Class("unresolved", "value_only",
                      f'"{identifier}" is a short number with no manufacturer, more likely a value than a part number')
    if is_value_only(identifier):
        return _Class("unresolved", "value_only", f'"{identifier}" is an electrical value, not a part number')
    if is_description(identifier):
        return _Class("unresolved", "description_only", f'"{identifier}" reads as a description, not a part number')
    if eda_symbol_name(identifier, manufacturer.observed):
        column = view.header(identifier_field) if identifier_field else ""
        where = f' in the "{column}" column' if column else ""
        return _Class("unresolved", "eda_symbol_name",
                      f'"{identifier}"{where} is an EDA library or symbol name, not a part number')
    if shaped:
        return _Class("mpn")
    return _Class("unresolved", "unrecognized_identifier",
                  f'"{identifier}" does not look like a part number (4-40 letters and digits with part-number symbols)')


def _cells_beyond_headers(line: BomLine) -> bool:
    headers = line.get("headers")
    if not headers:
        return False
    last = max((i for i, h in enumerate(headers) if norm_text(h)), default=-1)
    return any(norm_text(c) for c in line["raw_cells"][last + 1:])


def _distributor_identity(view: _View, sku: str, provenance: object, notes: list[str]) -> PartIdentity:
    stated = norm_text(view.cell("distributor"))
    from_header = distributor_name(view.header("distributor_pn"))
    pattern, _ = distributor_sku_pattern(sku)
    if not stated and from_header:
        notes.append(f'Distributor number "{sku}" is under the header "{view.header("distributor_pn")}", so its namespace is {from_header}.')
    elif not stated and pattern:
        notes.append(f'Distributor number "{sku}" follows the {pattern} numbering, but no distributor is stated, so its namespace is left empty.')
    if isinstance(provenance, dict):
        tag = provenance.get("distributor_pn")
        if isinstance(tag, str) and tag != "observed":
            notes.append(f'The distributor number is tagged "{tag}" in provenance.')
    return {"kind": "distributor", "value": sku, "namespace": stated or from_header or None}


def _check_distributor_part(identity: PartIdentity, mpn: str, scope: str, location: str,
                            issues: list[Issue]) -> None:
    pattern, embedded = distributor_sku_pattern(identity["value"])
    stated = distributor_name(identity["namespace"]) if identity["namespace"] else None
    if pattern != "Mouser" or embedded is None or stated not in (None, "Mouser") or _same_part(embedded, mpn):
        return
    issues.append(make_issue(
        "uncertainty", "distributor_pn_mismatch",
        f'Distributor number "{identity["value"]}" contains part number "{embedded}", which differs from "{mpn}". '
        "It may be a different part or a distributor abbreviation; the manufacturer part number is kept and the distributor number is listed separately.",
        scope, location))


def _prefix_notes(value: str, manufacturer: _Manufacturer) -> list[str]:
    hint = prefix_hint(value)
    if hint is None:
        return []
    prefix, name = hint
    strength = " (short prefix, low confidence)" if len(prefix) <= 3 else ""
    if not manufacturer.observed:
        return [f'Hint only: mpn_prefix_rules.json lists part numbers starting "{prefix}" for {name}{strength}; '
                "prefix rules are not identity proof, so the namespace stays empty."]
    if not GENERIC_MANUFACTURER.match(name) and name != manufacturer.canonical:
        return [f'mpn_prefix_rules.json lists "{prefix}" for {name}{strength}; the observed manufacturer {manufacturer.canonical} is kept.']
    return []


def _join_evidence(line_id: str, candidate: PartIdentity, manufacturer: _Manufacturer,
                   raw_identifier: str) -> Evidence:
    source = VERIFIED_JOIN_SOURCES[manufacturer.join_source]
    return {
        "evidence_id": f"{line_id}/identity/manufacturer-join/{manufacturer.join_source}",
        "subject": dict(candidate),
        "claim": f'The manufacturer "{manufacturer.raw}" of part number "{raw_identifier}" was filled in from an exact '
                 f'part-number match in the {source["publisher"]} parts database.',
        "source_locator": source["source_locator"],
        "publisher": source["publisher"],
        "retrieved_at": source["retrieved_at"],
        "published_on": None,
        "effective_on": None,
        "limitations": list(source["limitations"]),
    }


def _same_identity(subject: dict, identity: PartIdentity) -> bool:
    if subject.get("kind") != identity["kind"] or not isinstance(subject.get("value"), str):
        return False
    if identity["kind"] == "mpn":
        if norm_mpn(subject["value"]) != norm_mpn(identity["value"]):
            return False
    elif norm_text(subject["value"]).upper() != norm_text(identity["value"]).upper():
        return False
    theirs, ours = subject.get("namespace"), identity["namespace"]
    if not isinstance(theirs, str) or ours is None:
        return True
    if identity["kind"] == "mpn":
        return canonical_manufacturer(theirs) == canonical_manufacturer(ours)
    return (distributor_name(theirs) or norm_text(theirs).lower()) == (distributor_name(ours) or norm_text(ours).lower())


def _link_evidence(evidence: object, identities: list[PartIdentity], scope: str,
                   location: str) -> tuple[list[str], list[Issue]]:
    if not isinstance(evidence, list):
        return [], [make_issue("uncertainty", "evidence_malformed",
                               "Known evidence was not a list and was ignored.", scope, location)]
    linked: list[str] = []
    issues: list[Issue] = []
    for position, record in enumerate(evidence):
        subject = record.get("subject") if isinstance(record, dict) else None
        evidence_id = record.get("evidence_id") if isinstance(record, dict) else None
        if not isinstance(subject, dict) or not isinstance(evidence_id, str) or not evidence_id:
            issues.append(make_issue("uncertainty", "evidence_malformed",
                                     f"Known evidence item {position} has no evidence_id or subject and was ignored.",
                                     scope, location))
        elif evidence_id not in linked and any(_same_identity(subject, ident) for ident in identities):
            linked.append(evidence_id)
    return linked, issues


def _alternate_identity(identifier: str, manufacturer: str | None) -> PartIdentity | None:
    """An approved alternate from a part-number cell and its paired manufacturer cell, if it is an MPN."""
    text = norm_text(identifier)
    if (not text or not mpn_shaped(text) or not_populated_marker(text) or is_placeholder(text)
            or is_value_only(text)):
        return None
    maker = norm_text(manufacturer)
    namespace = canonical_manufacturer(maker) if maker and not GENERIC_MANUFACTURER.match(maker) else None
    return {"kind": "mpn", "value": norm_mpn(text), "namespace": namespace}


def _approved_alternates(line: BomLine, candidates: list[PartIdentity],
                         in_cell: list[PartIdentity]) -> list[PartIdentity]:
    """Alternates split from the part-number cell, then alternate part-number columns, each
    with its paired manufacturer; the candidate itself and repeats are left out."""
    listed = list(in_cell)
    roles = line.get("column_roles")
    if roles:
        cells = line["raw_cells"]
        for column, maker in alternate_pairs(line.get("headers") or [None] * len(cells), roles):
            alternate = _alternate_identity(cells[column] or "", cells[maker] if maker is not None else None)
            if alternate:
                listed.append(alternate)
    found: list[PartIdentity] = []
    for alternate in listed:
        if not any(_same_part(alternate["value"], c["value"]) for c in [*candidates, *found]):
            found.append(alternate)
    return found


def identify_line(line: BomLine, evidence: list[Evidence]) -> Outcome[IdentityResult]:
    line_id = line.get("line_id") if isinstance(line, dict) else None
    scope = f"prepare_identity:line {line_id}" if isinstance(line_id, str) and line_id else "prepare_identity:line (unknown)"
    problems = _line_problems(line)
    if problems:
        location = line.get("source_location") if isinstance(line, dict) else None
        return {"status": "failed", "value": None, "evidence": [], "issues": [make_issue(
            "input", "malformed_bom_line", "The BomLine cannot be read: " + "; ".join(problems) + ".",
            scope, location if isinstance(location, str) and location else None)]}

    location = line["source_location"]
    view, issues, status = _build_view(line, scope, location)
    if view is None:
        return {"status": "failed", "value": None, "issues": issues, "evidence": []}

    notes: list[str] = []
    new_evidence: list[Evidence] = []
    evidence_ids: list[str] = []
    observed: list[PartIdentity] = []
    candidates: list[PartIdentity] = []
    selected: PartIdentity | None = None

    identifier_field = next((f for f in ("part_identifier", "value") if f in view.accepted), None)
    raw_identifier = (view.cell(identifier_field) or "").strip() if identifier_field else ""
    identifier = norm_text(raw_identifier)
    if identifier_field == "value" and identifier:
        notes.append(f'No column is accepted as a manufacturer part number, so the value column "{view.header("value")}" was read as the identifier.')
    cell_text = raw_identifier
    in_cell = split_part_numbers(identifier) if identifier_field == "part_identifier" else []
    if in_cell:
        raw_identifier = identifier = in_cell[0]

    provenance = _read_provenance(view, scope, location, issues)
    manufacturer = _read_manufacturer(view, provenance)
    manufacturer = _apply_alternate_manufacturer(view, manufacturer, provenance, notes)
    sku = norm_text(view.cell("distributor_pn"))
    kind = _classify(view, identifier, identifier_field, manufacturer, sku)
    repeats_sku = bool(sku) and norm_mpn(identifier) == norm_mpn(sku)

    is_mpn = kind.category == "mpn"
    if raw_identifier and (is_mpn or not repeats_sku):
        observed.append({"kind": "mpn" if is_mpn else "other", "value": cell_text,
                         "namespace": manufacturer.raw if is_mpn and manufacturer.observed else None})
    elif raw_identifier:
        notes.append("The part-number cell repeats the distributor number, so it is listed once, as a distributor identity.")
    distributor = _distributor_identity(view, sku, provenance, notes) if sku else None
    if distributor:
        observed.append(distributor)

    # A part-number cell that is missing, empty or only a value: look for exactly
    # one part number in the line's text, kept ambiguous until a lookup confirms
    # it. The cell that reads as a description or a value is searched too, because
    # it can name the part itself ('1N5817 diode').
    from_text: tuple[str, str, str] | None = None
    from_url: tuple[str, str, str] | None = None   # (identifier, manufacturer slug, URL)
    from_cell: tuple[str, str, str] | None = None  # (column, cell text, token)
    if kind.category == "unresolved":
        url_cell = norm_text(view.cell("part_url"))
        url_identifier, url_slug, url_kind = identifier_from_url(url_cell)
        if url_kind == "mpn" and url_identifier:
            from_url = (url_identifier, url_slug or "", url_cell)
            raw_identifier = identifier = url_identifier
            kind = _Class("mpn")
        elif url_kind == "distributor" and url_identifier:
            observed.append({"kind": "distributor", "value": url_identifier, "namespace": "Digi-Key"})
            notes.append(f'The part-number cell gives no part number; the product URL names the Digi-Key number '
                         f'"{url_identifier}", which is not a manufacturer part number.')

    if kind.category == "unresolved" and (not identifier or kind.code in ("value_only", "description_only")):
        text_cells = [("the description cell", "description"), ("the value cell", "value")]
        if identifier_field and kind.code in ("value_only", "description_only"):
            text_cells.insert(0, ("the part-number cell", identifier_field))
        found = part_numbers_in_text(view, text_cells)
        if len(found) == 1:
            from_text = found[0]
            read = ("the part-number cell and the description and value cells"
                    if from_text[0] == "the part-number cell" else "the description and value cells")
            notes.append(f"{kind.reason[0].upper()}{kind.reason[1:]}, so {read} were read.")
            raw_identifier = identifier = from_text[2]
            kind = _Class("mpn")
        elif found:
            notes.append(f"The line's text names several part numbers "
                         f"({', '.join(token for _, _, token in found)}), so none is taken as the candidate.")

    # Nothing in the line's own text: a whole value in a column the identity does
    # not read may still be the ordering code, kept ambiguous for a lookup.
    if kind.category == "unresolved" and kind.code in RECOVERY_CODES:
        recovered = _recovered_part_numbers(view)
        if len(recovered) == 1:
            _index, header, text, token, confidence, hint = recovered[0]
            from_cell = (f'the "{header}" column', text, token)
            rated = f' (rated "maybe" as a part-number column at {confidence:.2f})' if confidence is not None else ""
            notes.append(f'{kind.reason[0].upper()}{kind.reason[1:]}, so the "{header}" column{rated} was read: '
                         f'"{token}" is a part number whose prefix rule {hint}, but a prefix rule is not '
                         "identity proof, so only a lookup can confirm it.")
            raw_identifier = identifier = token
            kind = _Class("mpn")
        elif recovered:
            notes.append(f'The line\'s unused columns name several part numbers '
                         f'({", ".join(token for *_, token, _c, _h in recovered)}), so none is taken as the candidate.')

    # A line whose only usable identifier is a distributor number: Mouser's
    # numbering embeds the manufacturer's part number, and that is worth reading.
    # It is still only a candidate, confirmed by an exact part-number lookup; every
    # other distributor number states nothing, and the explanation says which
    # cross-reference it would need (bom_scaffold/bom/distributor_numbers.py).
    from_distributor: tuple[str, str] | None = None   # (distributor, part number)
    if kind.category == "unresolved" and sku and (kind.code in RECOVERY_CODES
                                                  or kind.code == "distributor_only"):
        carried = _distributor_number_candidate(sku)
        if carried:
            from_distributor = carried
            raw_identifier = identifier = carried[1]
            kind = _Class("mpn")
        elif kind.code == "distributor_only":
            needed = catalogue_note(sku)
            if needed:
                notes.append(f"This line gives only a distributor number, and {needed}.")

    if kind.category == "mpn":
        value = norm_mpn(identifier)
        candidate: PartIdentity = {"kind": "mpn", "value": value,
                                   "namespace": manufacturer.canonical if manufacturer.observed else None}
        candidates.append(candidate)
        reasons: list[tuple[str, str]] = []
        if from_url:
            slug = f' (manufacturer slug "{from_url[1]}")' if from_url[1] else ""
            reasons.append(("identifier_from_url",
                            f'"{value}" was read from the product URL "{from_url[2]}"{slug}, not from a part-number column, '
                            "so only a lookup can confirm it"))
        elif from_text:
            clause = ("" if from_text[0] == "the part-number cell"
                      else ", not in a part-number column")
            reasons.append(("identifier_from_description",
                            f'"{value}" was found in {from_text[0]} "{from_text[1]}"{clause}, '
                            "so only a lookup can confirm it"))
        elif from_cell:
            reasons.append(("identifier_from_other_column",
                            f'"{value}" was read from {from_cell[0]} "{from_cell[1]}", which the identity does not use for '
                            "this line, so only a lookup can confirm it"))
        elif from_distributor:
            reasons.append(("identifier_from_distributor_number",
                            f'"{value}" is the part number the {from_distributor[0]} number "{sku}" carries in its own '
                            "numbering, not a part number the BOM states, so only a lookup can confirm it"))
        elif identifier_field == "value":
            reasons.append(("identifier_from_value_column", "the identifier comes from a value column, which mixes values and part numbers"))
        if re.search(r"\s", raw_identifier):
            reasons.append(("identifier_whitespace_removed",
                            f'"{raw_identifier}" contains spaces, and joining them into "{value}" may not give the real part number'))
        if _cells_beyond_headers(line):
            reasons.append(("cells_without_header", "the row has values under no header, so its columns may be shifted"))
        pattern, embedded = distributor_sku_pattern(sku)
        if repeats_sku and embedded and not from_url:
            reasons.append(("identifier_is_distributor_number",
                            f'the part number is the same as the distributor number "{sku}", which follows {pattern} numbering'))
        if not manufacturer.observed:
            reasons.append((manufacturer.code, manufacturer.reason))

        if value != raw_identifier:
            notes.append(f'The candidate "{value}" is the observed "{raw_identifier}" in upper case with spaces and end punctuation removed; packaging suffixes are kept.')
        if re.search(r"\([^()]*\)$", identifier):
            notes.append("The text in brackets at the end may be a package or footprint note; it is kept in the candidate.")
        if manufacturer.observed and manufacturer.canonical != manufacturer.raw:
            notes.append(f'Manufacturer "{manufacturer.raw}" is written as "{manufacturer.canonical}" in the candidate namespace.')
        notes.extend(_prefix_notes(value, manufacturer))
        if manufacturer.observed and manufacturer.join_source:
            record = _join_evidence(line["line_id"], candidate, manufacturer, raw_identifier)
            new_evidence.append(record)
            evidence_ids.append(record["evidence_id"])
        if distributor and not repeats_sku:
            _check_distributor_part(distributor, value, scope, location, issues)

        if reasons:
            state = "ambiguous"
            head = (f'Ambiguous: "{value}" looks like a manufacturer part number but is not selected because '
                    + "; ".join(reason for _, reason in reasons) + ".")
            issues.extend(make_issue("uncertainty", code, f"Identity not selected: {reason}.", scope, location)
                          for code, reason in reasons)
        else:
            state = "resolved"
            selected = candidate
            head = f'Resolved: manufacturer part number "{value}" from {candidate["namespace"]} ({manufacturer.source}).'
    else:
        state = kind.category
        head = f"{state.capitalize()} ({kind.code}): {kind.reason}."
        issues.append(make_issue("input" if state == "unresolved" else "unsupported", kind.code,
                                 kind.reason[0].upper() + kind.reason[1:] + ".", scope, location))

    linked, link_issues = _link_evidence(evidence, observed + candidates, scope, location)
    issues.extend(link_issues)
    evidence_ids += [eid for eid in linked if eid not in evidence_ids]
    if linked:
        notes.append(f"Known evidence {', '.join(linked)} refers to this line's identifiers; it is linked but does not change the identity state.")

    cell_alternates: list[PartIdentity] = [
        {"kind": "mpn", "value": norm_mpn(part), "namespace": manufacturer.canonical if manufacturer.observed else None}
        for part in in_cell[1:]]
    if cell_alternates and state != "unsupported":
        message = (f'The part-number cell "{cell_text}" lists several part numbers; "{in_cell[0]}" is the candidate '
                   f'and the rest are approved alternates ({", ".join(a["value"] for a in cell_alternates)})')
        issues.append(make_issue("uncertainty", "alternates_in_cell", message + ".", scope, location))
        notes.append(message + ".")
    alternates = _approved_alternates(line, candidates, cell_alternates) if state != "unsupported" else []
    if alternates:
        listed = ", ".join(a["value"] + (f' ({a["namespace"]})' if a["namespace"] else "") for a in alternates)
        notes.append(f"The BOM lists approved alternates: {listed}. They are recorded beside the identity, "
                     "never selected, and not looked up.")

    explanation = " ".join([head, *notes])
    if view.maybe:
        explanation += f"\nMaybe column roles ({MAYBE_AT:.2f}-{ACCEPT_AT - 0.01:.2f}), not used for this identity:"
        for index, role in view.maybe:
            explanation += (f'\n- column "{_header_at(line, index)}" may be {role["field"]} '
                            f'({role["confidence"]:.2f}, {role["method"]}: {role["reason"]}); cell "{norm_text(line["raw_cells"][index])}"')

    result: IdentityResult = {
        "line_id": line["line_id"],
        "observed": observed,
        "candidates": candidates,
        "selected": selected,
        "state": state,
        "explanation": explanation,
        "evidence_ids": evidence_ids,
    }
    if alternates:
        result["approved_alternates"] = alternates
    return {"status": status, "value": result, "issues": issues, "evidence": new_evidence}


# -- identity mismatches reported back by Students 3 and 4 ------------------------------------

def apply_mismatches(identity: Outcome[IdentityResult], mismatches: list[str],
                     reported_by: str) -> Outcome[IdentityResult]:
    """Return a new identity outcome that records mismatches; the input is never modified.

    A resolved identity loses its selection (state ambiguous, candidate kept),
    because evidence may concern a different part. Other states keep their state.
    Each mismatch becomes one uncertainty issue; repeating a mismatch adds nothing.
    """
    label = norm_text(reported_by) or "another component"
    required = ("status", "value", "issues", "evidence")
    if not isinstance(identity, dict) or any(key not in identity for key in required) \
            or not isinstance(identity["issues"], list) or not isinstance(identity["evidence"], list):
        return {"status": "failed", "value": None, "evidence": [], "issues": [make_issue(
            "input", "malformed_identity_outcome",
            f"The identity outcome given with mismatches from {label} is not an Outcome, so they could not be recorded.",
            "apply_identity_mismatches:line (unknown)")]}

    result = copy.deepcopy(identity)
    value = result["value"] if isinstance(result["value"], dict) else None
    line_id = value.get("line_id") if value else None
    scope = f"apply_identity_mismatches:line {line_id if isinstance(line_id, str) and line_id else '(unknown)'}"
    location = next((i["source_location"] for i in result["issues"]
                     if isinstance(i, dict) and isinstance(i.get("source_location"), str)), None)

    if not isinstance(mismatches, list):
        result["issues"].append(make_issue("uncertainty", "identity_mismatch_malformed",
                                           f"Identity mismatches from {label} were not a list and were ignored.",
                                           scope, location))
        return result

    recorded = {i.get("message") for i in result["issues"]
                if isinstance(i, dict) and i.get("code") == "identity_mismatch_reported"}
    new: list[str] = []
    for position, text in enumerate(mismatches):
        if not isinstance(text, str) or not norm_text(text):
            result["issues"].append(make_issue(
                "uncertainty", "identity_mismatch_malformed",
                f"Identity mismatch {position} from {label} is empty or not text and was ignored.", scope, location))
            continue
        message = f"{label} reported an identity mismatch: {norm_text(text)}"
        if message not in recorded:
            recorded.add(message)
            new.append(norm_text(text))
            result["issues"].append(make_issue("uncertainty", "identity_mismatch_reported", message, scope, location))

    if new and value is not None:
        reported = "; ".join(new)
        if value.get("state") == "resolved":
            value["state"] = "ambiguous"
            value["selected"] = None
            note = f"Selection withdrawn: {label} reported evidence that may concern a different part ({reported}). The candidate is kept for review."
        else:
            note = f"{label} reported an identity mismatch ({reported}); the state is unchanged."
        value["explanation"] = f"{value.get('explanation', '')}\n{note}".lstrip("\n")
    return result


# -- MPN-only lookup for lines whose only doubts a lookup can settle ---------------------

# Issue codes that explain why a part number was not selected.
AMBIGUITY_CODES = {
    "manufacturer_not_observed", "multiple_manufacturers", "identifier_whitespace_removed",
    "identifier_from_value_column", "cells_without_header", "identifier_is_distributor_number",
    "identity_mismatch_reported", "manufacturer_conflict", "identifier_from_description",
    "identifier_from_url", "identifier_from_other_column", "identifier_from_distributor_number",
}
# Doubts a lookup by part number alone can settle.
LOOKUP_SETTLES = {"manufacturer_not_observed", "identifier_from_description", "identifier_from_url",
                  "identifier_from_other_column", "identifier_from_distributor_number"}


def _is_outcome(identity: object) -> bool:
    return (isinstance(identity, dict) and all(k in identity for k in ("status", "value", "issues", "evidence"))
            and isinstance(identity["issues"], list) and isinstance(identity["evidence"], list))


def lookup_subject_for(identity: Outcome[IdentityResult]) -> PartIdentity | None:
    """The identity Student 3 may look up for this line, or None.

    Resolved lines give their selected MPN. Ambiguous lines give the MPN with
    namespace None only when every reason is in LOOKUP_SETTLES
    (manufacturer_not_observed, identifier_from_description, identifier_from_url).
    """
    if not _is_outcome(identity) or identity["status"] not in ("complete", "partial"):
        return None
    value = identity["value"]
    if not isinstance(value, dict):
        return None
    if value.get("state") == "resolved":
        return _lookup_identity(value.get("selected"))
    if value.get("state") != "ambiguous":
        return None
    reasons = {i.get("code") for i in identity["issues"] if isinstance(i, dict)} & AMBIGUITY_CODES
    candidates = [c for c in value.get("candidates") or [] if isinstance(c, dict) and c.get("kind") == "mpn"]
    if not reasons or not reasons <= LOOKUP_SETTLES or len(candidates) != 1:
        return None
    return {"kind": "mpn", "value": candidates[0]["value"], "namespace": None}


def _lookup_identity(selected: object) -> PartIdentity | None:
    """A selected identity reduced to the contract's three fields, or None.

    A vendor-link identity also carries a confidence (see docs/decisions.md).
    That describes the identity record, not the part, and must not travel into a
    lookup or a model request: a subject is validated and compared field for
    field there, and an extra key fails it.
    """
    if not isinstance(selected, dict):
        return None
    kind, part, namespace = selected.get("kind"), selected.get("value"), selected.get("namespace")
    if not isinstance(kind, str) or not isinstance(part, str):
        return None
    return {
        "kind": kind, "value": part,
        "namespace": namespace if isinstance(namespace, str) else None,
    }


def lookup_subjects(identity: Outcome[IdentityResult]) -> list[PartIdentity]:
    """The subjects to look up for this line, in order (at most two).

    The first is what ``lookup_subject_for`` gives. The second is the same part
    number with its bracketed notes removed, and only when that differs: rule 9A
    keeps a trailing bracket note in the candidate (``BAT54C(SOT23-3)``), so the
    exact lookup misses the part whose real ordering code is the base
    (``BAT54C``). A caller asks the first, and asks the second only when the first
    leaves the line unconfirmed (``settled_by_lookup``).

    The second subject is never a different part number: ``confirm_with_lookup``
    counts a lookup record only when its subject is the value actually asked for,
    so what resolves is always a value DigiKey itself lists, never a variant this
    code guessed. Measured live 2026-10-16: 7 of the corpus's 22 bracket-note lines
    resolve this way, including the two JST connectors whose DigiKey code drops the
    note (``S3B-PH-SM4-TB(LF)(SN)`` -> ``S3B-PH-SM4-TB``; DigiKey's record for the
    base lists the bracketed code among the product's other names, so they are the
    same product). A resolved line has one subject and no fallback.
    """
    subject = lookup_subject_for(identity)
    if subject is None:
        return []
    if subject["namespace"] is not None:
        return [subject]
    base = norm_mpn(without_brackets(subject["value"]))
    if not base or base == subject["value"]:
        return [subject]
    return [subject, {"kind": "mpn", "value": base, "namespace": None}]


def settled_by_lookup(identity: Outcome[IdentityResult]) -> bool:
    """Whether a lookup has done all it can for this line.

    True when the line resolved, and true when no ``lookup_subject_for`` remains:
    a manufacturer conflict, for instance, is not settled by another part number.
    False keeps ``lookup_subjects`` meaningful: another subject may still settle it.
    """
    if not _is_outcome(identity) or identity["status"] not in ("complete", "partial"):
        return True
    value = identity["value"]
    if not isinstance(value, dict):
        return True
    return value.get("state") == "resolved" or lookup_subject_for(identity) is None


def _lookup_records(lookup: object) -> tuple[list[dict], str | None]:
    """Evidence records from Student 3's lookup Outcome, or a reason they can't be used."""
    if not _is_outcome(lookup):
        return [], "the lookup result is not an Outcome"
    if lookup["status"] not in ("complete", "partial") or not isinstance(lookup["value"], list):
        return [], f'the lookup finished with status "{lookup["status"]}", which is an operational result, not evidence'
    records: list[dict] = []
    seen: set[str] = set()
    for record in [*lookup["value"], *lookup["evidence"]]:
        if (isinstance(record, dict) and isinstance(record.get("evidence_id"), str)
                and isinstance(record.get("subject"), dict) and record["evidence_id"] not in seen):
            seen.add(record["evidence_id"])
            records.append(record)
    return records, None


# DigiKey answers "no such product" with a service error carrying this code: the
# search ran and found nothing. Any other failure means it never ran.
NO_RECORD_CODES = frozenset({"digikey_no_record"})


def lookup_answered(lookup: object) -> bool:
    """Whether a manufacturer lookup reached the source and was answered at all.

    A "no record" answer counts: the search ran, so asking another subject is worth
    one more call. A rate limit, an outage or an authentication failure does not, so
    those are not retried (the guard already counts them).
    """
    if not _is_outcome(lookup):
        return False
    if lookup["status"] != "failed":
        return True
    return any(isinstance(issue, dict) and issue.get("code") in NO_RECORD_CODES
               for issue in lookup["issues"])


def _manufacturer_hints(mpn: str, line: BomLine | None) -> dict[str, str]:
    """Canonical manufacturer -> where it was hinted: the MPN prefix rules, and the
    manufacturer, description and value cells of the line (never notes)."""
    hints: dict[str, str] = {}
    hint = prefix_hint(mpn)
    if hint and not GENERIC_MANUFACTURER.match(hint[1]):
        hints[hint[1]] = f'the prefix rule "{hint[0]}"'
    fields = declared_fields(line) if isinstance(line, dict) else {}
    for name in ("manufacturer", "description", "value"):
        for maker in sorted(manufacturers_named_in(fields.get(name))):
            hints.setdefault(maker, f"the {name} cell")
    return hints


def confirm_with_lookup(identity: Outcome[IdentityResult], lookup: Outcome[list[Evidence]],
                        line: BomLine | None = None,
                        *, subject: PartIdentity | None = None) -> Outcome[IdentityResult]:
    """Return a new identity outcome using the manufacturer named in Student 3's lookup.

    Only lines that lookup_subject_for() gives with namespace None are changed, and
    only for the subject that was actually looked up: ``subject`` defaults to
    ``lookup_subject_for(identity)`` and is passed explicitly for the bracket-note
    fallback of ``lookup_subjects``, so the record keys on the value that was asked
    for and the line resolves to that value.

    Records count only when their subject is the exact same MPN (after norm_mpn)
    and names a manufacturer in subject.namespace. One manufacturer resolves the
    line. Several are a tie, broken when exactly one of them matches a hint (a
    manufacturer named in the line's cells, when the line is given, or an MPN
    prefix rule); otherwise one candidate is kept for each. None leaves it as is.
    """
    if not _is_outcome(identity):
        return {"status": "failed", "value": None, "evidence": [], "issues": [make_issue(
            "input", "malformed_identity_outcome",
            "The identity outcome given for manufacturer confirmation is not an Outcome.",
            "confirm_manufacturer:line (unknown)")]}
    result = copy.deepcopy(identity)
    candidate_subject = lookup_subject_for(identity)
    if candidate_subject is None or candidate_subject["namespace"] is not None:
        return result   # resolved already, or not eligible for an MPN-only lookup
    if subject is None:
        subject = candidate_subject
    # Only a subject this line actually offers may be confirmed: its own part number,
    # or the same one without bracketed notes. Anything else would resolve the line to
    # a part number it never gave.
    permitted = {other["value"] for other in lookup_subjects(identity)}
    if (not isinstance(subject, dict) or subject.get("kind") != "mpn"
            or not isinstance(subject.get("value"), str) or subject["value"] not in permitted
            or subject.get("namespace") is not None):
        return result

    value = result["value"]
    assert value is not None   # lookup_subject_for gives a subject only for an identity value
    mpn = subject["value"]
    scope = f"confirm_manufacturer:line {value.get('line_id') or '(unknown)'}"
    location = next((i["source_location"] for i in result["issues"]
                     if isinstance(i, dict) and isinstance(i.get("source_location"), str)), None)

    def note(text: str) -> None:
        value["explanation"] = f"{value.get('explanation', '')}\n{text}".lstrip("\n")

    if candidate_subject["value"] != mpn:
        note(f'The lookup asked for "{mpn}", the candidate "{candidate_subject["value"]}" '
             "with its bracketed notes removed.")

    records, problem = _lookup_records(lookup)
    if problem:
        result["issues"].append(make_issue("uncertainty", "manufacturer_not_confirmed",
                                           f"Manufacturer of {mpn} not confirmed: {problem}.", scope, location))
        note(f"Manufacturer not confirmed: {problem}.")
        return result

    same_part = [r for r in records if r["subject"].get("kind") == "mpn"
                 and isinstance(r["subject"].get("value"), str) and norm_mpn(r["subject"]["value"]) == mpn]
    named = [(r, canonical_manufacturer(r["subject"]["namespace"])) for r in same_part
             if isinstance(r["subject"].get("namespace"), str) and norm_text(r["subject"]["namespace"])
             and not GENERIC_MANUFACTURER.match(norm_text(r["subject"]["namespace"]))]
    others = len(records) - len(same_part)
    ignored = f" {others} record(s) about other part numbers were ignored." if others else ""
    if not named:
        result["issues"].append(make_issue(
            "uncertainty", "manufacturer_not_confirmed",
            f"Manufacturer of {mpn} not confirmed: no lookup record for exactly this part number names a manufacturer.{ignored}",
            scope, location))
        note(f"Manufacturer not confirmed by the lookup.{ignored}")
        return result

    names = list(dict.fromkeys(name for _, name in named))
    ids = list(dict.fromkeys(r["evidence_id"] for r, _ in named))
    value["evidence_ids"] = list(dict.fromkeys([*value.get("evidence_ids", []), *ids]))
    carried = {r.get("evidence_id") for r in result["evidence"] if isinstance(r, dict)}
    result["evidence"] += [copy.deepcopy(r) for r, _ in named if r["evidence_id"] not in carried]

    # A manufacturer the BOM states (a part number read from the description of a
    # line with a manufacturer column) is never replaced, only confirmed.
    stated = next((c["namespace"] for c in value.get("candidates") or []
                   if isinstance(c, dict) and isinstance(c.get("namespace"), str)), None)
    if stated:
        if any(name.casefold() == stated.casefold() for name in names):
            confirmed: PartIdentity = {"kind": "mpn", "value": mpn, "namespace": stated}
            value.update(state="resolved", selected=confirmed, candidates=[confirmed])
            note(f"Resolved after lookup: evidence {', '.join(ids)} confirms {mpn} from {stated}, the manufacturer the BOM states.{ignored}")
        else:
            value["candidates"] = [{"kind": "mpn", "value": mpn, "namespace": name} for name in [stated, *names]]
            result["issues"].append(make_issue(
                "uncertainty", "manufacturer_conflict",
                f"The BOM states {stated} for {mpn}, but the lookup names {', '.join(names)} (evidence {', '.join(ids)}).",
                scope, location))
            note(f"Still ambiguous: the BOM states {stated}, but the lookup names {', '.join(names)}.{ignored}")
        return result

    tie_break = ""
    if len(names) > 1:
        hints = _manufacturer_hints(mpn, line)
        matching = [name for name in names if name.casefold() in {h.casefold() for h in hints}]
        hinted = {h.casefold(): source for h, source in hints.items()}
        if len(matching) == 1:
            tie_break = (f" The lookup names several manufacturers ({', '.join(names)}); {matching[0]} is the only one "
                         f"that matches {hinted[matching[0].casefold()]}.")
            names = matching
            ids = list(dict.fromkeys(r["evidence_id"] for r, name in named if name == matching[0]))
        elif hints:
            tie_break = (f" Hints ({', '.join(f'{h} from {s}' for h, s in hints.items())}) match "
                         f"{len(matching) or 'none'} of the reported manufacturers, so they do not decide.")

    if len(names) == 1:
        candidate: PartIdentity = {"kind": "mpn", "value": mpn, "namespace": names[0]}
        value.update(state="resolved", selected=candidate, candidates=[candidate])
        # The BOM still does not state the manufacturer; say where it came from instead.
        result["issues"] = [i for i in result["issues"]
                            if not (isinstance(i, dict) and i.get("code") == "manufacturer_not_observed")]
        result["issues"].append(make_issue(
            "uncertainty", "manufacturer_from_lookup",
            f"The BOM does not state the manufacturer of {mpn}; {names[0]} comes from lookup evidence {', '.join(ids)}.{tie_break}",
            scope, location))
        note(f"Resolved after lookup: the manufacturer {names[0]} comes from evidence {', '.join(ids)}, not from the BOM.{tie_break}{ignored}")
    else:
        value["candidates"] = [{"kind": "mpn", "value": mpn, "namespace": name} for name in names]
        result["issues"].append(make_issue(
            "uncertainty", "manufacturer_conflict",
            f"The lookup names several manufacturers for {mpn}: {', '.join(names)} (evidence {', '.join(ids)}).",
            scope, location))
        note(f"Still ambiguous: the lookup names several manufacturers ({', '.join(names)}); one candidate is kept for each.{tie_break}{ignored}")
    return result
