"""The answer key's grading rule: how good a replacement one part is for another.

Benchmark support; nothing in production imports this module. The rule reads the
DigiKey ProductDetails of the original and of a candidate and gives one grade:

- ``drop_in``: same package and mounting, and every key parameter of the
  category equal or better;
- ``functional``: every key parameter equal or better, package or mounting differ;
- ``wrong``: a key parameter is worse, or the candidate is in another category;
- ``unknown``: the candidate publishes no value for a key parameter the original
  has, the package cannot be compared, or the category has no rule.

A parameter the original itself leaves blank asks nothing of the candidate and is
skipped. Key parameters are listed per DigiKey leaf category in ``RULES``. The rule
is written apart from the W5 checks (``assessment.check_candidate``) on purpose:
the benchmark measures those checks against these grades, so the two must not
share a verdict.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import re
from typing import Any

from ..lifecycle.pcn_documents import approved_document_url
from .discovery import normalize_mpn, now_iso
from .recording import (
    _CLIENT_ERRORS, DIGIKEY_CALLS, BudgetSpent, RecordingClient, _TopUpClient, transient_errors,
)


DROP_IN = "drop_in"
FUNCTIONAL = "functional"
WRONG = "wrong"
UNKNOWN = "unknown"
GRADES = (DROP_IN, FUNCTIONAL, WRONG, UNKNOWN)

# How a candidate's value must relate to the original's.
EQUAL = "equal"          # same text, compared as a set of comma-separated items
SAME = "same"            # same number (capacitance, resistance, a fixed output voltage)
HIGHER = "higher"        # candidate's number is at least the original's
LOWER = "lower"          # candidate's number is at most the original's
COVERS = "covers"        # candidate's range holds the original's range
CONTAINS = "contains"    # candidate's items include every item of the original's
RANK = "rank"            # candidate is at least as high in the parameter's order

# Ceramic dielectrics, worst to best for a general-purpose replacement.
DIELECTRICS = ("Y5V", "Z5U", "X5R", "X6S", "X7R", "X7S", "X7T", "X8R", "C0G")

PACKAGE_CASE = 16
MOUNTING_TYPE = 69
OUTPUT_TYPE = 41
OPERATING_TEMPERATURE = 252


@dataclass(frozen=True)
class Key:
    """One key parameter: its DigiKey ParameterId, name and how it compares."""

    parameter_id: int
    name: str
    kind: str
    # The kind used instead when the original's output type is "Fixed": a fixed
    # regulator's output voltage must match, an adjustable one's range must reach.
    when_fixed: str | None = None
    order: tuple[str, ...] = ()


def _temperature() -> Key:
    return Key(OPERATING_TEMPERATURE, "Operating Temperature", COVERS)


# Key parameters per DigiKey leaf category. Package / Case and Mounting Type are
# compared apart: they decide drop_in against functional, never wrong. Parameters
# that rarely decide whether a part can serve (quiescent current, PSRR, features)
# are left out, so a candidate is not graded wrong on a detail nobody designed to.
RULES: dict[int, tuple[str, tuple[Key, ...]]] = {
    52: ("Chip Resistor - Surface Mount", (
        Key(2085, "Resistance", SAME),
        Key(3, "Tolerance", LOWER),
        Key(2, "Power (Watts)", HIGHER),
        Key(17, "Temperature Coefficient", LOWER),
        _temperature(),
    )),
    60: ("Ceramic Capacitors", (
        Key(2049, "Capacitance", SAME),
        Key(3, "Tolerance", LOWER),
        Key(14, "Voltage - Rated", HIGHER),
        Key(17, "Temperature Coefficient", RANK, order=DIELECTRICS),
        _temperature(),
    )),
    289: ("FET, MOSFET Arrays", (
        Key(570, "Technology", EQUAL),
        Key(207, "Configuration", EQUAL),
        Key(607, "Drain to Source Voltage (Vdss)", HIGHER),
        Key(608, "Current - Continuous Drain (Id) @ 25°C", HIGHER),
        Key(612, "Rds On (Max) @ Id, Vgs", LOWER),
        Key(588, "Power - Max", HIGHER),
        _temperature(),
    )),
    685: ("Microcontrollers", (
        Key(506, "Core Processor", EQUAL),
        Key(689, "Core Size", EQUAL),
        Key(143, "Speed", HIGHER),
        Key(2208, "Number of I/O", HIGHER),
        Key(155, "Program Memory Size", HIGHER),
        Key(156, "RAM Size", HIGHER),
        Key(1113, "Connectivity", CONTAINS),
        Key(1112, "Voltage - Supply (Vcc/Vdd)", COVERS),
        _temperature(),
    )),
    687: ("Instrumentation, Op Amps, Buffer Amps", (
        Key(2094, "Number of Circuits", SAME),
        Key(511, "Slew Rate", HIGHER),
        Key(658, "Gain Bandwidth Product", HIGHER),
        Key(974, "Current - Input Bias", LOWER),
        Key(975, "Voltage - Input Offset", LOWER),
        Key(2609, "Voltage - Supply Span (Min)", LOWER),
        Key(2610, "Voltage - Supply Span (Max)", HIGHER),
        _temperature(),
    )),
    695: ("CPLDs (Complex Programmable Logic Devices)", (
        Key(459, "Delay Time tpd(1) Max", LOWER),
        Key(1339, "Voltage Supply - Internal", COVERS),
        Key(152, "Number of Macrocells", HIGHER),
        Key(2208, "Number of I/O", HIGHER),
        _temperature(),
    )),
    699: ("Voltage Regulators - Linear, Low Drop Out (LDO) Regulators", (
        Key(255, "Output Configuration", EQUAL),
        Key(OUTPUT_TYPE, "Output Type", EQUAL),
        Key(1065, "Number of Regulators", SAME),
        Key(573, "Voltage - Input (Max)", HIGHER),
        Key(1779, "Voltage - Output (Min/Fixed)", LOWER, when_fixed=SAME),
        Key(1429, "Voltage - Output (Max)", HIGHER),
        Key(2065, "Voltage Dropout (Max)", LOWER),
        Key(129, "Current - Output", HIGHER),
        _temperature(),
    )),
    706: ("Flip Flops", (
        Key(110, "Function", EQUAL),
        Key(183, "Type", EQUAL),
        Key(OUTPUT_TYPE, "Output Type", EQUAL),
        Key(105, "Number of Elements", SAME),
        Key(2207, "Number of Bits per Element", SAME),
        Key(655, "Trigger Type", EQUAL),
        Key(800, "Clock Frequency", HIGHER),
        Key(1552, "Max Propagation Delay @ V, Max CL", LOWER),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    710: ("Drivers, Receivers, Transceivers", (
        Key(183, "Type", EQUAL),
        Key(578, "Protocol", EQUAL),
        Key(404, "Number of Drivers/Receivers", EQUAL),
        Key(1684, "Duplex", EQUAL),
        Key(448, "Data Rate", HIGHER),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    712: ("Shift Registers", (
        Key(247, "Logic Type", EQUAL),
        Key(OUTPUT_TYPE, "Output Type", EQUAL),
        Key(105, "Number of Elements", SAME),
        Key(2207, "Number of Bits per Element", SAME),
        Key(110, "Function", EQUAL),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    713: ("Battery Management", (
        Key(110, "Function", EQUAL),
        Key(412, "Battery Chemistry", CONTAINS),
        Key(36, "Number of Cells", SAME),
        Key(154, "Interface", EQUAL),
        _temperature(),
    )),
    729: ("Display Drivers", (
        Key(38, "Display Type", CONTAINS),
        Key(207, "Configuration", EQUAL),
        Key(382, "Digits or Characters", SAME),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    730: ("Gate Drivers", (
        Key(1930, "Driven Configuration", EQUAL),
        Key(1762, "Channel Type", EQUAL),
        Key(1931, "Number of Drivers", SAME),
        Key(1932, "Gate Type", EQUAL),
        Key(276, "Voltage - Supply", COVERS),
        Key(1934, "Current - Peak Output (Source, Sink)", HIGHER),
        Key(474, "Input Type", EQUAL),
        Key(1025, "High Side Voltage - Max (Bootstrap)", HIGHER),
        _temperature(),
    )),
    739: ("Voltage Regulators - DC DC Switching Regulators", (
        Key(110, "Function", EQUAL),
        Key(255, "Output Configuration", EQUAL),
        Key(1098, "Topology", EQUAL),
        Key(OUTPUT_TYPE, "Output Type", EQUAL),
        Key(87, "Number of Outputs", SAME),
        Key(1471, "Voltage - Input (Min)", LOWER),
        Key(573, "Voltage - Input (Max)", HIGHER),
        Key(1779, "Voltage - Output (Min/Fixed)", LOWER, when_fixed=SAME),
        Key(1429, "Voltage - Output (Max)", HIGHER),
        Key(129, "Current - Output", HIGHER),
        _temperature(),
    )),
    745: ("LED Drivers", (
        Key(183, "Type", EQUAL),
        Key(1098, "Topology", EQUAL),
        Key(87, "Number of Outputs", SAME),
        Key(1844, "Voltage - Supply (Min)", LOWER),
        Key(1845, "Voltage - Supply (Max)", HIGHER),
        Key(494, "Current - Output / Channel", HIGHER),
        Key(1365, "Dimming", CONTAINS),
        _temperature(),
    )),
    753: ("Controllers", (
        Key(578, "Protocol", EQUAL),
        Key(110, "Function", EQUAL),
        Key(154, "Interface", EQUAL),
        Key(584, "Standards", CONTAINS),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    754: ("Specialized", (
        Key(405, "Applications", EQUAL),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    865: ("RF Switches", (
        Key(130, "Circuit", EQUAL),
        Key(344, "Frequency Range", COVERS),
        Key(1165, "Isolation", HIGHER),
        Key(327, "Insertion Loss", LOWER),
        Key(60, "Impedance", SAME),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
    879: ("RF Transceiver ICs", (
        Key(183, "Type", EQUAL),
        Key(1883, "RF Family/Standard", CONTAINS),
        Key(139, "Frequency", COVERS),
        Key(825, "Data Rate (Max)", HIGHER),
        Key(306, "Power - Output", HIGHER),
        Key(54, "Sensitivity", LOWER),
        Key(276, "Voltage - Supply", COVERS),
        _temperature(),
    )),
}


@dataclass(frozen=True)
class Verdict:
    """What one parameter said: ``pass``, ``fail``, ``missing`` (candidate) or ``skipped`` (original)."""

    name: str
    original: str | None
    candidate: str | None
    result: str


@dataclass(frozen=True)
class Grade:
    grade: str
    reason: str
    verdicts: tuple[Verdict, ...] = field(default_factory=tuple)

    def deciding(self) -> list[Verdict]:
        """The parameters that decided the grade, for the label's ``basis``."""
        if self.grade == WRONG:
            return [v for v in self.verdicts if v.result == "fail"]
        if self.grade == UNKNOWN:
            return [v for v in self.verdicts if v.result == "missing"]
        if self.grade == FUNCTIONAL:
            return [v for v in self.verdicts if v.result == "fail"]
        return []


def grade(
    original: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    original_category: int | None = None,
    candidate_category: int | None = None,
) -> Grade:
    """Grade ``candidate`` as a replacement for ``original`` (two DigiKey ``Product`` objects).

    The categories default to the leaf category in each product; a candidate
    from a keyword search carries none, so the caller passes the searched one.
    """
    original_category = original_category if original_category is not None else leaf_category(original)
    candidate_category = candidate_category if candidate_category is not None else leaf_category(candidate)
    if original_category is not None and candidate_category is not None and original_category != candidate_category:
        return Grade(WRONG, f"category {candidate_category} is not the original's {original_category}")
    rule = RULES.get(original_category) if original_category is not None else None
    if rule is None:
        return Grade(UNKNOWN, f"no key parameters for category {original_category}")

    ours, theirs = parameters(original), parameters(candidate)
    fixed = (ours.get(OUTPUT_TYPE) or "").strip().casefold() == "fixed"
    electrical = tuple(
        _verdict(key, ours.get(key.parameter_id), theirs.get(key.parameter_id), fixed) for key in rule[1]
    )
    if any(v.result == "fail" for v in electrical):
        failed = ", ".join(v.name for v in electrical if v.result == "fail")
        return Grade(WRONG, f"worse on {failed}", electrical)
    if any(v.result == "missing" for v in electrical):
        missing = ", ".join(v.name for v in electrical if v.result == "missing")
        return Grade(UNKNOWN, f"no published value for {missing}", electrical)

    package = (
        _package_verdict("Package / Case", ours.get(PACKAGE_CASE), theirs.get(PACKAGE_CASE)),
        _package_verdict("Mounting Type", ours.get(MOUNTING_TYPE), theirs.get(MOUNTING_TYPE)),
    )
    verdicts = electrical + package
    if any(v.result == "fail" for v in package):
        differs = ", ".join(v.name for v in package if v.result == "fail")
        return Grade(FUNCTIONAL, f"{differs} differ", verdicts)
    if package[0].result != "pass":
        return Grade(UNKNOWN, "package cannot be compared", verdicts)
    return Grade(DROP_IN, "same package, every key parameter equal or better", verdicts)


def leaf_category(product: Mapping[str, Any]) -> int | None:
    category = product.get("Category")
    while isinstance(category, Mapping) and category.get("ChildCategories"):
        category = category["ChildCategories"][0]
    if not isinstance(category, Mapping) or category.get("CategoryId") is None:
        return None
    return int(category["CategoryId"])


def parameters(product: Mapping[str, Any]) -> dict[int, str]:
    """ParameterId to published text; DigiKey's "-" placeholder counts as no value."""
    values: dict[int, str] = {}
    for item in product.get("Parameters") or []:
        text = item.get("ValueText") if item.get("ValueText") is not None else item.get("Value")
        if item.get("ParameterId") is None or not _published(text):
            continue
        values[int(item["ParameterId"])] = str(text)
    return values


def _published(text: Any) -> bool:
    return isinstance(text, str) and text.strip() not in {"", "-", "--"}


def _verdict(key: Key, ours: str | None, theirs: str | None, fixed: bool) -> Verdict:
    if ours is None:
        return Verdict(key.name, None, theirs, "skipped")
    if theirs is None:
        return Verdict(key.name, ours, None, "missing")
    kind = key.when_fixed if fixed and key.when_fixed else key.kind
    ok = _compare(kind, ours, theirs, key.order)
    if ok is None:
        return Verdict(key.name, ours, theirs, "missing")
    return Verdict(key.name, ours, theirs, "pass" if ok else "fail")


def _compare(kind: str, ours: str, theirs: str, order: Sequence[str]) -> bool | None:
    """True when ``theirs`` serves where ``ours`` did; None when a value cannot be read."""
    if kind == EQUAL:
        return _items(ours) == _items(theirs)
    if kind == CONTAINS:
        return _items(ours) <= _items(theirs)
    if kind == RANK:
        a, b = _rank(ours, order), _rank(theirs, order)
        if a is None or b is None:
            return _items(ours) == _items(theirs)
        return b >= a
    if kind == COVERS:
        a, b = number_range(ours), number_range(theirs)
        if a is None or b is None:
            return None
        return b[0] <= a[0] + _slack(a[0]) and b[1] >= a[1] - _slack(a[1])
    a, b = first_number(ours), first_number(theirs)
    if a is None or b is None:
        return None
    if kind == SAME:
        return abs(a - b) <= _slack(a)
    if kind == HIGHER:
        return b >= a - _slack(a)
    if kind == LOWER:
        return b <= a + _slack(a)
    raise ValueError(f"unknown comparison {kind!r}")


def _slack(value: float) -> float:
    return abs(value) * 1e-6 + 1e-15


def _package_verdict(name: str, ours: str | None, theirs: str | None) -> Verdict:
    if ours is None:
        return Verdict(name, None, theirs, "skipped")
    if theirs is None:
        return Verdict(name, ours, None, "missing")
    # DigiKey lists aliases of one package ("TO-226-3, TO-92-3 Long Body"):
    # one shared alias is the same package.
    same = bool(_package_names(ours) & _package_names(theirs))
    return Verdict(name, ours, theirs, "pass" if same else "fail")


def _package_names(text: str) -> set[str]:
    return {re.sub(r"\s+", "", item) for item in _items(text)}


def _items(text: str) -> frozenset[str]:
    """Comma-separated items, case and spacing ignored, a trailing "(TA)" note dropped."""
    text = re.sub(r"\((?:TA|TJ|TC|Typ)\)", "", text, flags=re.IGNORECASE)
    return frozenset(
        re.sub(r"\s+", " ", item).strip().casefold() for item in re.split(r",(?![^()]*\))", text) if item.strip()
    )


def _rank(text: str, order: Sequence[str]) -> int | None:
    found = [index for index, name in enumerate(order) if name.casefold() in text.casefold()]
    return max(found) if found else None


_PREFIXES = {
    "p": 1e-12, "n": 1e-9, "µ": 1e-6, "μ": 1e-6, "u": 1e-6, "m": 1e-3,
    "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12,
}
# A number, an optional SI prefix, then the unit: "0.22 µF", "10 kOhms", "-40°C",
# "1/16W". A prefix counts when a unit letter follows it, so "5 m" stays 5; k, M
# and G also count on their own, as in a memory size "64K x 8".
_NUMBER = re.compile(
    r"(?P<sign>[-+±]?)\s*(?P<num>\d+(?:\.\d+)?(?:/\d+)?)\s*"
    r"(?P<prefix>[pnµμumkKMGT](?=[A-Za-zΩ°])|[kKMG](?![A-Za-z0-9]))?"
)
_RANGE_SPLIT = re.compile(r"\s*~\s*|\s+to\s+")


def first_number(text: str) -> float | None:
    """The first value in ``text`` in base units: "2V @ 1A (Typ)" is 2.0, "0.5 µV" is 5e-7."""
    match = _NUMBER.search(text.split("@")[0]) or _NUMBER.search(text)
    if match is None:
        return None
    return _value(match)


def number_range(text: str) -> tuple[float, float] | None:
    """A range "2.7V ~ 5.5V" as (low, high); a single value is a range of one point."""
    text = re.sub(r"\([^)]*\)", "", text)
    parts = _RANGE_SPLIT.split(text, maxsplit=1)
    low = first_number(parts[0])
    high = first_number(parts[1]) if len(parts) > 1 else low
    if low is None or high is None:
        return None
    return (min(low, high), max(low, high))


def _value(match: re.Match[str]) -> float:
    number = match.group("num")
    if "/" in number:
        top, bottom = number.split("/")
        value = float(top) / float(bottom)
    else:
        value = float(number)
    if match.group("sign") == "-":
        value = -value
    return value * _PREFIXES.get(match.group("prefix") or "", 1.0)


# --------------------------------------------------------------------------
# The label set: every candidate in a part's pool, graded and given a tier
# --------------------------------------------------------------------------

LABELS_VERSION = 1

# Where a label comes from, most trusted first.
NOTICE = "notice"                # the manufacturer names it in a notice of the original
DIGIKEY_TYPED = "digikey_typed"  # a DigiKey Substitute with a SubstituteType
SPEC_RULE = "spec_rule"          # any other part in the pool: the rule alone
TIERS = (NOTICE, DIGIKEY_TYPED, SPEC_RULE)

# The SubstituteTypes that claim the part can serve in the original's place. A
# "Similar" substitute claims no such thing, so the rule calling it wrong is no conflict.
CLAIMS_EQUIVALENCE = {"direct", "parametric equivalent", "mfr recommended", "upgrade"}

# DigiKey lists up to fifty substitutes for a commodity part; ProductDetails for
# each costs a call, so the label pass looks up the first ones only, in DigiKey's order.
SUBSTITUTE_LOOKUPS = 20
NOTICES_PER_PART = 6

# A notice names a replacement in one of two ways. In a table, on the original's
# own row ("MC7805CT MC7805CTG", "TDA8037TT/C1J ... TDA8035HN/C1,118"), in a notice
# that has a replacement column at all. In prose, right after a phrase that can
# only introduce one ("The new ordering code is SQ3585CEV-T1_GE3").
_TABLE_WORDING = re.compile(r"replacement|successor|new (?:ordering code|part number)", re.IGNORECASE)
_NAMING_PHRASE = re.compile(
    r"replaced\s+by|new\s+(?:ordering\s+code|part\s+number)\s+(?:is|will\s+be)|"
    r"(?:recommended|suggested)\s+replacement(?:\s+part)?(?:\s+number)?\s*(?:is|:)|"
    r"replacement\s+part\s+number\s*(?:is|:)|migrate\s+to|successor\s+(?:part\s+|device\s+)?(?:is|:)",
    re.IGNORECASE,
)
_PHRASE_REACH = 60
# Part numbers as notices print them, with the punctuation real MPNs carry
# ("SQ3585CEV-T1_GE3", "TJA1050T/CM,118", "R5F51118ADLF#UA").
_PART_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9/.#_+-]{3,}(?:,\d{3})?")
_NOT_A_PART = re.compile(r"^\d{1,2}[-/][A-Za-z]{3,9}[-/]\d{2,4}$|^\d+(\.\d+)?[A-Za-z]{1,3}$")


def part_tokens(text: str) -> list[str]:
    """Tokens that could be part numbers: letters and digits mixed, five characters or more."""
    found = []
    for token in _PART_TOKEN.findall(text):
        token = token.rstrip(".-/")
        if (len(token) >= 5 and any(c.isdigit() for c in token) and any(c.isalpha() for c in token)
                and not _NOT_A_PART.match(token)):
            found.append(token)
    return found


def notice_successors(text: str, original: str) -> list[list[str]]:
    """Where a notice may name a replacement for ``original``: groups of part numbers.

    Each group is one place: the tokens after the original on its own table row,
    or the first token after a naming phrase. A row often carries other columns
    (12NC codes, package names, the next row's pair), so the label builder takes
    the first token of a group that resolves to a real DigiKey product. Python
    only, so the `notice` tier does not lean on the model the benchmark grades.
    A token the original starts with (its family, "TDA8037TT/C1") is the original.
    """
    own = normalize_mpn(original)

    def candidates(tokens: list[str]) -> list[str]:
        kept: list[str] = []
        for token in tokens:
            name = normalize_mpn(token)
            if name != own and not own.startswith(name) and token not in kept:
                kept.append(token)
        return kept

    groups: list[list[str]] = []
    if _TABLE_WORDING.search(text):
        for line in text.splitlines():
            tokens = part_tokens(line)
            places = [i for i, token in enumerate(tokens) if normalize_mpn(token) == own]
            if places:
                groups.append(candidates(tokens[places[0] + 1:]))
    for match in _NAMING_PHRASE.finditer(text):
        groups.append(candidates(part_tokens(text[match.end(): match.end() + _PHRASE_REACH]))[:1])
    return [group for group in groups if group]


def notice_urls(lifecycle: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(evidence_id, document link) for each change notice behind a lifecycle result."""
    value = lifecycle.get("value") if isinstance(lifecycle.get("value"), Mapping) else {}
    evidence = value.get("evidence") or lifecycle.get("evidence") or []
    seen: list[tuple[str, str]] = []
    for record in evidence:
        url = record.get("source_locator") if isinstance(record, Mapping) else None
        if approved_document_url(url) and url not in [u for _, u in seen]:
            seen.append((str(record.get("evidence_id")), url))
    return seen[:NOTICES_PER_PART]


def record_label_calls(
    recording: Any,
    choice: Any,
    *,
    digikey: Any,
    read_notice: Any,
    now: Any = None,
) -> dict[str, int]:
    """Add to a recorded part what its labels need: notice texts, and ProductDetails
    for the substitutes and notice successors the finder never looked up.

    Recorded answers are served first; only a missing call goes to ``digikey``,
    and a notice already read is not downloaded again. Returns what was added.
    """
    now = now or now_iso
    part = recording.part(choice.subject)
    original = choice.subject["value"]
    notices = part.setdefault("notices", [])
    read = {notice["url"] for notice in notices}
    added_notices = 0
    for evidence_id, url in notice_urls(part["lifecycle"]["outcome"]):
        if url in read:
            continue
        entry: dict[str, Any] = {"evidence_id": evidence_id, "url": url}
        try:
            entry["text"] = read_notice(url)
        except Exception as exc:  # one unreadable notice never stops the pass
            entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["retrieved_at"] = now()
        notices.append(entry)
        added_notices += 1

    added: list[dict[str, Any]] = []
    client = _TopUpClient(recording.replay_digikey(choice.subject), RecordingClient(digikey, DIGIKEY_CALLS, added, now))
    for mpn in _lookups_needed(part, original):
        try:
            client.product_details(mpn)
        except _CLIENT_ERRORS:  # an error answer is recorded like any other
            pass
    if transient_errors(added):
        raise BudgetSpent(f"DigiKey answered {transient_errors(added)[0]}; {original} not saved.")
    if added or added_notices:
        part["calls"]["digikey"].extend(added)
        recording.save_part(part)
    return {"notices": added_notices, "digikey": len(added)}


def _lookups_needed(part: Mapping[str, Any], original: str) -> list[str]:
    names: list[str] = []
    for call in part["calls"]["digikey"]:
        if call["call"] == "substitutions" and call.get("answer"):
            items = call["answer"].get("ProductSubstitutes") or []
            names.extend(item.get("ManufacturerProductNumber") for item in items[:SUBSTITUTE_LOOKUPS])
    for notice in part.get("notices") or []:
        for group in notice_successors(notice.get("text") or "", original):
            names.extend(group)
    unique: list[str] = []
    for name in names:
        if name and normalize_mpn(name) != normalize_mpn(original) and name not in unique:
            unique.append(name)
    return unique


@dataclass
class _Pooled:
    mpn: str
    manufacturer: str | None = None
    sources: set[str] = field(default_factory=set)
    product: Mapping[str, Any] | None = None
    category: int | None = None


def label_part(part: Mapping[str, Any], original: str, overrides: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """One part's labels from its recording: the pool, each candidate graded and tiered."""
    own = normalize_mpn(original)
    details: dict[str, Mapping[str, Any]] = {}
    for call in part["calls"]["digikey"]:
        if call["call"] == "product_details" and (call.get("answer") or {}).get("Product"):
            product = call["answer"]["Product"]
            details.setdefault(normalize_mpn(product.get("ManufacturerProductNumber") or call["args"][0]), product)
    original_product = details.get(own)
    if original_product is None:
        return {"original": original, "category": None, "labels": [], "conflicts": [],
                "gaps": ["no ProductDetails for the original"]}

    pool: dict[str, _Pooled] = {}

    def add(mpn: str | None, source: str, *, manufacturer: str | None = None,
            product: Mapping[str, Any] | None = None, category: int | None = None) -> None:
        if not mpn or normalize_mpn(mpn) == own:
            return
        entry = pool.setdefault(normalize_mpn(mpn), _Pooled(mpn=mpn))
        entry.sources.add(source)
        entry.manufacturer = entry.manufacturer or manufacturer
        if product is not None and entry.product is None:
            entry.product, entry.category = product, category

    for call in part["calls"]["digikey"]:
        answer = call.get("answer") or {}
        if call["call"] == "substitutions":
            for item in answer.get("ProductSubstitutes") or []:
                kind = (item.get("SubstituteType") or "").strip()
                add(item.get("ManufacturerProductNumber"), f"digikey:{kind}" if kind else "digikey",
                    manufacturer=(item.get("Manufacturer") or {}).get("Name"))
        elif call["call"] == "keyword_search" and call["kwargs"].get("category_id") is not None:
            category = int(call["kwargs"]["category_id"])
            for product in answer.get("Products") or []:
                add(product.get("ManufacturerProductNumber"), "parametric",
                    manufacturer=(product.get("Manufacturer") or {}).get("Name"),
                    product=product, category=category)
    own_category = leaf_category(original_product)
    for notice in part.get("notices") or []:
        for group in notice_successors(notice.get("text") or "", original):
            # The first name in the place that DigiKey knows as a product in the
            # original's category. A name in another category is a neighbouring
            # column or row of a long parts list, not a successor.
            known = next((
                normalize_mpn(mpn) for mpn in group
                if normalize_mpn(mpn) in details and leaf_category(details[normalize_mpn(mpn)]) == own_category
            ), None)
            if known is not None:
                add(details[known].get("ManufacturerProductNumber"), "notice")

    by_part = {normalize_mpn(o["mpn"]): o for o in overrides if normalize_mpn(o["part"]) == own}
    labels, conflicts, gaps = [], [], []
    for key in sorted(pool):
        entry = pool[key]
        product = details.get(key) or entry.product
        category = None if details.get(key) else entry.category
        tier = (NOTICE if "notice" in entry.sources
                else DIGIKEY_TYPED if any(s.startswith("digikey:") for s in entry.sources)
                else SPEC_RULE)
        if product is None:
            result = Grade(UNKNOWN, "no ProductDetails recorded")
            gaps.append(entry.mpn)
        else:
            result = grade(original_product, product, candidate_category=category)
            entry.manufacturer = entry.manufacturer or (product.get("Manufacturer") or {}).get("Name")
        label: dict[str, Any] = {
            "mpn": entry.mpn,
            "manufacturer": entry.manufacturer,
            "grade": result.grade,
            "tier": tier,
            "sources": sorted(entry.sources),
            "reason": result.reason,
            "basis": [
                {"parameter": v.name, "original": v.original, "candidate": v.candidate}
                for v in result.deciding()
            ],
        }
        if key in by_part:
            override = by_part[key]
            label["rule_grade"], label["grade"] = label["grade"], override["grade"]
            label["override"] = override["reason"]
        claims = "notice" in entry.sources or any(
            source.split(":", 1)[1].casefold() in CLAIMS_EQUIVALENCE
            for source in entry.sources if source.startswith("digikey:")
        )
        if claims and label.get("rule_grade", label["grade"]) == WRONG:
            conflicts.append({"mpn": entry.mpn, "tier": tier, "reason": result.reason,
                              "resolved_by_override": "override" in label})
        labels.append(label)
    return {
        "original": original,
        "category": own_category,
        "labels": labels,
        "conflicts": conflicts,
        "gaps": gaps,
    }


def build_labels(recording: Any, choices: Sequence[Any], overrides: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """The label set for every recorded part in ``choices``; no network."""
    parts: dict[str, Any] = {}
    for choice in choices:
        if not recording.has_part(choice.subject):
            continue
        name = choice.subject["value"]
        parts[name] = label_part(recording.part(choice.subject), name, overrides)
    return {"version": LABELS_VERSION, "parts": parts, "summary": summarize(parts)}


def summarize(parts: Mapping[str, Any]) -> dict[str, Any]:
    by_tier = {tier: {g: 0 for g in GRADES} for tier in TIERS}
    for entry in parts.values():
        for label in entry["labels"]:
            by_tier[label["tier"]][label["grade"]] += 1
    return {
        "parts": len(parts),
        "parts_with_a_drop_in": sum(any(l["grade"] == DROP_IN for l in e["labels"]) for e in parts.values()),
        "parts_with_a_replacement": sum(
            any(l["grade"] in (DROP_IN, FUNCTIONAL) for l in e["labels"]) for e in parts.values()
        ),
        "by_tier": by_tier,
        "conflicts": sum(len(e["conflicts"]) for e in parts.values()),
        "gaps": sum(len(e["gaps"]) for e in parts.values()),
    }
