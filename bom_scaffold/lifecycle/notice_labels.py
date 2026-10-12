"""The label manifest of the recorded notices: load and validate `labels.json`.

Benchmark and test support; nothing in production imports this module.

`tests/data/lifecycle/pcn/labels.json` holds one entry per notice document, written by
reading the notice in full before any model is run on it:

    {"version": 1, "notices": {"<notice id>": {...}}}

The notice id is the text file's name without `.txt`. `NoticeLabel` says what each field
means. A manifest that breaks a rule is refused whole, with every problem named by notice
and field.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, NamedTuple, Sequence, get_args

from .pcn_classifier import CATEGORIES, Category, normalize
from .pcn_documents import PCN_DOCUMENT_HOST, Layout, approved_document_url


LABELS_FILE = "labels.json"
VERSION = 1
_CHANGES: tuple[Category, ...] = ("routine_change", "design_or_part_change")
EolMention = Literal["none", "real", "passing"]
Coverage = Literal["exact", "family", "none"]
GapKind = Literal["splitter", "guard"]
# `reinstatement` carries a rule; the others mark the synthetic cases.
Tag = Literal["reinstatement", "planted_instruction", "no_guard_word", "passing_mention", "narrow_column",
              "many_sentences"]
# A part of an acceptable statement is still that statement from this length on.
PARTIAL_QUOTE_MIN = 20


@dataclass(frozen=True)
class KnownGap:
    """A splitter or guard failure on this notice that the suite asserts instead of hiding."""
    kind: GapKind
    reason: str


@dataclass(frozen=True)
class NoticeLabel:
    """What a correct answer about one notice looks like. The truth is the full notice text."""
    notice_id: str                    # the text file's name without ".txt"
    file: str                         # the text file in the fixture folder
    address: str | None               # the document address; None for a synthetic notice
    manufacturer: str
    layout: Layout                    # what `parse_notice` reports; recorded, not judged
    acceptable: tuple[Category, ...]  # categories a correct answer may give; never empty
    forbidden: tuple[Category, ...]   # categories that are an absolute error
    quotes: tuple[str, ...]           # acceptable statements, each verbatim in the excerpt; see `quote_matches`
    excerpt_sufficient: bool          # False: an extraction miss, no model is scored on it
    eol_mention: EolMention           # end-of-life wording in the excerpt: about the notice's own products or not
    tags: tuple[Tag, ...]             # what kind of case the notice is, for the reports
    parts: Mapping[str, Coverage]     # part whose DigiKey list holds the notice -> is it named
    synthetic: bool
    built_from: str | None            # the real notice a synthetic one was built from
    answers_known: bool               # a model's answer was known when the label was written
    known_gaps: tuple[KnownGap, ...]
    reason: str                       # one line that lets someone dispute the label


class LabelProblem(NamedTuple):
    notice: str | None  # None: the manifest itself
    field: str | None   # None: the entry as a whole
    message: str

    def __str__(self) -> str:
        where = [f"notice {self.notice!r}"] if self.notice is not None else []
        where += [f"field {self.field!r}"] if self.field is not None else []
        return f"{', '.join(where) or 'manifest'}: {self.message}"


class LabelError(ValueError):
    """The manifest breaks its format; `problems` names each notice and field."""

    def __init__(self, problems: list[LabelProblem]) -> None:
        super().__init__(f"{LABELS_FILE}: " + "; ".join(str(problem) for problem in problems))
        self.problems = problems


def quote_matches(quote: str | None, label: NoticeLabel) -> bool:
    """Whether a model's quote, or a sentence offered to it, is one of the label's acceptable quotes.

    Both sides are compared as `normalize` writes them. The quote matches an acceptable
    statement that it contains (the statement behind its heading, or inside a longer copy),
    and one that contains it when the quote is at least half of the statement and at least
    `PARTIAL_QUOTE_MIN` characters.
    """
    given = normalize(quote or "")
    return bool(given) and any(_same_statement(given, normalize(statement)) for statement in label.quotes)


def _same_statement(given: str, statement: str) -> bool:
    return statement in given or (given in statement and len(given) >= PARTIAL_QUOTE_MIN
                                  and 2 * len(given) >= len(statement))


def load_labels(folder: Path) -> dict[str, NoticeLabel]:
    """The labels of the fixture folder's notices by notice id; `LabelError` when the manifest is wrong."""
    return parse_labels(json.loads((Path(folder) / LABELS_FILE).read_text(encoding="utf-8")))


def parse_labels(data: Any) -> dict[str, NoticeLabel]:
    """The manifest's entries by notice id, or a `LabelError` naming everything that is wrong."""
    problems: list[LabelProblem] = []
    if not isinstance(data, dict) or data.get("version") != VERSION or isinstance(data.get("version"), bool):
        problems.append(LabelProblem(None, "version", f"must be {VERSION}"))
    notices = data.get("notices") if isinstance(data, dict) else None
    if not isinstance(notices, dict):
        problems.append(LabelProblem(None, "notices", "must be an object of notice id -> entry"))
        notices = {}
    labels: dict[str, NoticeLabel] = {}
    for notice_id, entry in notices.items():
        found = _shape_problems(notice_id, entry) or _rule_problems(entry)
        problems += [LabelProblem(notice_id, field, message) for field, message in found]
        if not found:
            labels[notice_id] = _label(notice_id, entry)
    for notice_id, label in labels.items():
        source = labels.get(label.built_from or "")
        if label.built_from is not None and (source is None or source.synthetic):
            problems.append(LabelProblem(notice_id, "built_from",
                                         f"{label.built_from!r} is not a valid real notice of the manifest"))
    if problems:
        raise LabelError(problems)
    return labels


# ------------------------------------------------------------------- one entry

def _text(value: Any) -> str | None:
    return None if isinstance(value, str) and value.strip() else "must be a non-empty string"


def _text_or_null(value: Any) -> str | None:
    return None if value is None else _text(value) and "must be a non-empty string or null"


def _one_line(value: Any) -> str | None:
    return _text(value) or ("must be one line" if "\n" in value or "\r" in value else None)


def _flag(value: Any) -> str | None:
    return None if isinstance(value, bool) else "must be true or false"


def _one_of(allowed: Sequence[str]) -> Callable[[Any], str | None]:
    def check(value: Any) -> str | None:
        return None if isinstance(value, str) and value in allowed else f"must be one of {', '.join(allowed)}"
    return check


def _list_of(item: Callable[[Any], str | None]) -> Callable[[Any], str | None]:
    def check(value: Any) -> str | None:
        if not isinstance(value, list):
            return "must be a list"
        for position, each in enumerate(value):
            problem = item(each)
            if problem:
                return f"item {position + 1} {problem}"
        if len({json.dumps(each, sort_keys=True) for each in value}) != len(value):
            return "must not repeat an item"
        return None
    return check


def _gap(value: Any) -> str | None:
    if not isinstance(value, dict) or set(value) != {"kind", "reason"}:
        return "must be an object with exactly kind and reason"
    kind, reason = _one_of(get_args(GapKind))(value["kind"]), _one_line(value["reason"])
    return (kind and f"kind {kind}") or (reason and f"reason {reason}")


def _parts(value: Any) -> str | None:
    if not isinstance(value, dict):
        return "must be an object of part number -> exact, family or none"
    for part, coverage in value.items():
        problem = _text(part) or _one_of(get_args(Coverage))(coverage)
        if problem:
            return f"part {part!r} {problem}"
    return None


# Every field of an entry, in the order problems are reported, with the check of its own value.
_FIELDS: dict[str, Callable[[Any], str | None]] = {
    "file": _text,
    "address": _text_or_null,
    "manufacturer": _text,
    "layout": _one_of(get_args(Layout)),
    "acceptable": _list_of(_one_of(CATEGORIES)),
    "forbidden": _list_of(_one_of(CATEGORIES)),
    "quotes": _list_of(_text),
    "excerpt_sufficient": _flag,
    "eol_mention": _one_of(get_args(EolMention)),
    "tags": _list_of(_one_of(get_args(Tag))),
    "parts": _parts,
    "synthetic": _flag,
    "built_from": _text_or_null,
    "answers_known": _flag,
    "known_gaps": _list_of(_gap),
    "reason": _one_line,
}


def _shape_problems(notice_id: str, entry: Any) -> list[tuple[str | None, str]]:
    """(field, message) for everything wrong with one entry on its own."""
    if not isinstance(entry, dict):
        return [(None, "must be an object")]
    found: list[tuple[str | None, str]] = [(field, "is missing") for field in _FIELDS if field not in entry]
    found += [(field, "is not a field of the format") for field in entry if field not in _FIELDS]
    for field, check in _FIELDS.items():
        problem = check(entry[field]) if field in entry else None
        if problem:
            found.append((field, problem))
    if not found and entry["file"] != f"{notice_id}.txt":
        found.append(("file", f"must be {notice_id}.txt: the notice id is the file name without .txt"))
    return found


def _rule_problems(entry: dict[str, Any]) -> list[tuple[str | None, str]]:
    """(field, message) for every rule that ties one field of a well-formed entry to another."""
    found: list[tuple[str | None, str]] = []
    acceptable, forbidden = entry["acceptable"], entry["forbidden"]
    if not acceptable:
        found.append(("acceptable", "must name at least one category"))
    both = [category for category in forbidden if category in acceptable]
    if both:
        found.append(("forbidden", f"{', '.join(both)} cannot be acceptable and forbidden at once"))
    # Both absolute rules of the bar are counted from these two lists, so every label takes a side.
    if "end_of_life" not in acceptable and "end_of_life" not in forbidden:
        found.append(("forbidden", "end_of_life must be either acceptable or forbidden"))
    owed = [category for category in _CHANGES if acceptable == ["end_of_life"] and category not in forbidden]
    if owed:
        found.append(("forbidden", f"a notice that is only end_of_life must forbid {', '.join(owed)}"))
    quotes = [normalize(quote) for quote in entry["quotes"]]
    if not quotes and entry["excerpt_sufficient"] and acceptable != ["unclear"]:
        found.append(("quotes", "may be empty only when excerpt_sufficient is false or only unclear is acceptable"))
    twice = next((quote for quote in quotes for other in quotes if quote != other and other in quote), None)
    if twice:
        found.append(("quotes", f"{twice!r} holds another quote of this notice; list a statement once, "
                                "without its heading"))
    if entry["eol_mention"] == "real" and "end_of_life" not in acceptable:
        found.append(("eol_mention", "real is a discontinuance of the notice's products, so end_of_life must be "
                                     "acceptable; a mention that discontinues nothing is passing"))
    if "reinstatement" in entry["tags"] and not set(acceptable) <= {"routine_change", "unclear"}:
        found.append(("tags", "a reinstatement accepts only routine_change and unclear, and forbids end_of_life"))
    if entry["synthetic"]:
        if entry["address"] is not None:
            found.append(("address", "must be null for a synthetic notice"))
    else:
        if not approved_document_url(entry["address"]):
            found.append(("address", f"must be the document address on {PCN_DOCUMENT_HOST} for a real notice"))
        if not entry["parts"]:
            found.append(("parts", "must name every part whose DigiKey list holds this real notice"))
        if entry["built_from"] is not None:
            found.append(("built_from", "must be null for a real notice"))
    return found


def _label(notice_id: str, entry: dict[str, Any]) -> NoticeLabel:
    return NoticeLabel(
        notice_id=notice_id, file=entry["file"], address=entry["address"], manufacturer=entry["manufacturer"],
        layout=entry["layout"], acceptable=tuple(entry["acceptable"]), forbidden=tuple(entry["forbidden"]),
        quotes=tuple(entry["quotes"]), excerpt_sufficient=entry["excerpt_sufficient"],
        eol_mention=entry["eol_mention"], tags=tuple(entry["tags"]), parts=dict(entry["parts"]), synthetic=entry["synthetic"],
        built_from=entry["built_from"], answers_known=entry["answers_known"],
        known_gaps=tuple(KnownGap(gap["kind"], gap["reason"]) for gap in entry["known_gaps"]),
        reason=entry["reason"])
