"""Benchmark scoring: the labels and the saved model answers in, the report out.

Benchmark and test support; nothing in production imports this module. It is pure:
no file, no model, no DigiKey. The benchmark script saves every answer in the form
`parse_answers` reads, so the report and the three rules that are not built (a routine
notice without a quote, a floor on the quote's probability, `unclear` for a close
category) can be worked out again from the saved answers without a GPU.

Saved answers (JSON):

    {"version": 1,
     "notice_answers": [one object per model, run and notice],
     "part_results":   [one object per runner, run and part]}

`NoticeAnswer` and `PartResult` name the fields. Other keys are kept out of the way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Callable, Iterable, Mapping, Sequence

from .notice_labels import NoticeLabel, quote_matches
from .pcn_classifier import CATEGORIES, Category


VERSION = 1
REFERENCE_RUNNER = "oracle"  # the part-level pass that answers from the labels
NOT_RUN = "time budget"      # the `error` of a notice or part the run's time budget left out
UNCLEAR_REASONS = ("eol_signal", "quote_unverified", "model_unclear")
QUOTE_FLOORS = (0.3, 0.5, 0.7, 0.9)
CLOSE_MARGINS = (0.05, 0.1)


# ------------------------------------------------------------------ saved answers

@dataclass(frozen=True)
class NoticeAnswer:
    """What one model said about one notice in one run, and what Python made of it."""
    model: str
    run: int
    notice: str                                       # notice id, as in the label manifest
    parts: tuple[str, ...] = ()                       # the part(s) the notice was asked for
    model_category: Category | None = None            # the model's own answer, also when it was thrown away
    category_probabilities: Mapping[str, float] | None = None  # over the four categories; None: not given
    quote: str | None = None                          # the quote that was kept
    quote_probability: float | None = None            # of that quote among the options offered
    final_category: Category | None = None            # after the quote check and the end-of-life guard
    unclear_reason: str | None = None                 # `unclear_reason(decision)`
    eol_signal: str | None = None                     # `decision.eol_signal`
    seconds: float | None = None
    calls: int | None = None
    error: str | None = None                          # the notice failed to run; nothing else is read


@dataclass(frozen=True)
class PartResult:
    """One part through lookup, a runner and `assess_lifecycle` in one run."""
    runner: str                   # "qwen", "nimble" or REFERENCE_RUNNER
    run: int
    part: str
    label: str | None = None      # the lifecycle label of the result
    risk: str | None = None
    issues: int | None = None     # issues on the part's result
    seconds: float | None = None
    calls: int | None = None      # model calls
    error: str | None = None      # the part's research failed, with this code


@dataclass(frozen=True)
class SavedAnswers:
    notice_answers: tuple[NoticeAnswer, ...] = ()
    part_results: tuple[PartResult, ...] = ()


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _category(value: Any) -> bool:
    return isinstance(value, str) and value in CATEGORIES


def _probabilities(value: Any) -> bool:
    return isinstance(value, dict) and bool(value) and all(_text(k) and _number(v) for k, v in value.items())


def _optional(check: Callable[[Any], bool]) -> Callable[[Any], bool]:
    return lambda value: value is None or check(value)


# field -> (check, required)
_ANSWER_FIELDS: dict[str, tuple[Callable[[Any], bool], bool]] = {
    "model": (_text, True), "run": (_whole, True), "notice": (_text, True),
    "parts": (lambda value: isinstance(value, list) and all(_text(part) for part in value), False),
    "model_category": (_optional(_category), False),
    "category_probabilities": (_optional(_probabilities), False),
    "quote": (_optional(_text), False), "quote_probability": (_optional(_number), False),
    "final_category": (_optional(_category), False),
    "unclear_reason": (_optional(lambda value: value in UNCLEAR_REASONS), False),
    "eol_signal": (_optional(_text), False), "seconds": (_optional(_number), False),
    "calls": (_optional(_whole), False), "error": (_optional(_text), False),
}
_PART_FIELDS: dict[str, tuple[Callable[[Any], bool], bool]] = {
    "runner": (_text, True), "run": (_whole, True), "part": (_text, True),
    "label": (_optional(_text), False), "risk": (_optional(_text), False), "issues": (_optional(_whole), False),
    "seconds": (_optional(_number), False), "calls": (_optional(_whole), False), "error": (_optional(_text), False),
}


def _rows(data: dict[str, Any], name: str, fields: dict[str, tuple[Callable[[Any], bool], bool]],
          key: tuple[str, str, str]) -> list[dict[str, Any]]:
    rows = data.get(name, [])
    if not isinstance(rows, list):
        raise ValueError(f"{name}: must be a list")
    seen: set[tuple[Any, ...]] = set()
    kept = []
    for position, row in enumerate(rows):
        where = f"{name}[{position}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where}: must be an object")
        for name_, (check, required) in fields.items():
            if name_ not in row and required:
                raise ValueError(f"{where}.{name_}: is missing")
            if name_ in row and not check(row[name_]):
                raise ValueError(f"{where}.{name_}: {row[name_]!r} is not a valid value")
        identity = tuple(row[part] for part in key)
        if identity in seen:
            raise ValueError(f"{where}: a second row for {', '.join(f'{k} {v!r}' for k, v in zip(key, identity))}")
        seen.add(identity)
        kept.append({name_: row[name_] for name_ in fields if name_ in row})
    return kept


def parse_answers(data: Any) -> SavedAnswers:
    """The saved answers of a benchmark run; a `ValueError` names the row and the field that is wrong."""
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError(f"version: must be {VERSION}")
    answers = []
    for position, row in enumerate(_rows(data, "notice_answers", _ANSWER_FIELDS, ("model", "run", "notice"))):
        if row.get("error") is None and row.get("final_category") is None:
            raise ValueError(f"notice_answers[{position}].error: an answer without a final_category needs an error")
        answers.append(NoticeAnswer(**{**row, "parts": tuple(row.get("parts", ()))}))
    parts = [PartResult(**row) for row in _rows(data, "part_results", _PART_FIELDS, ("runner", "run", "part"))]
    return SavedAnswers(tuple(answers), tuple(parts))


# ------------------------------------------------------------------------ report

@dataclass
class Tally:
    scored: int = 0           # answers on notices whose excerpt is sufficient, errors left out
    acceptable: int = 0       # final category is one the label accepts
    forbidden: int = 0        # final category is one the label forbids
    unclear: int = 0
    quotes: int = 0           # answers that kept a quote
    quotes_accepted: int = 0  # ... and the quote matches an acceptable quote of the label

    def add(self, label: NoticeLabel, final: Category | None, quote: str | None) -> None:
        self.scored += 1
        self.acceptable += final in label.acceptable
        self.forbidden += final in label.forbidden
        self.unclear += final == "unclear"
        self.quotes += quote is not None
        self.quotes_accepted += quote is not None and quote_matches(quote, label)


@dataclass
class ModelScore:
    model: str
    runs: list[int] = field(default_factory=list)
    tally: Tally = field(default_factory=Tally)
    # label's acceptable categories joined by "/" -> final category -> answers
    confusion: dict[str, dict[str, int]] = field(default_factory=dict)
    eol_lowered: list[tuple[int, str, str]] = field(default_factory=list)   # rule 1 broken: (run, notice, final)
    false_eol: list[tuple[int, str]] = field(default_factory=list)          # rule 2 broken: (run, notice)
    unclear_by_reason: dict[str, int] = field(default_factory=dict)
    flips: dict[str, list[str]] = field(default_factory=dict)               # notice -> final category per run
    by_layout: dict[str, Tally] = field(default_factory=dict)
    by_manufacturer: dict[str, Tally] = field(default_factory=dict)
    eol_without_part: list[tuple[int, str, str]] = field(default_factory=list)  # (run, notice, part not named)
    errors: list[tuple[int, str, str]] = field(default_factory=list)        # (run, notice, error); not scored
    extraction_miss_answers: int = 0                                        # answers left out with their notice
    unanswered: list[str] = field(default_factory=list)                     # labelled notices with no answer at all
    scored_notices: list[str] = field(default_factory=list)                 # notices with at least one scored answer
    right: list[str] = field(default_factory=list)                          # acceptable in every scored run


@dataclass
class Pair:
    """Two models on the notices both were scored on. Right: acceptable in every run."""
    first: str
    second: str
    only_first: list[str]
    only_second: list[str]
    both: int
    neither: int


@dataclass
class Replay:
    """What one rule that is not built would have changed for one model."""
    rule: str
    model: str
    replayable: int = 0       # scored answers that carry what the rule needs
    not_replayable: int = 0   # ... and those that do not (no probabilities, no model category)
    changed: list[tuple[int, str, str, str]] = field(default_factory=list)  # (run, notice, before, after)
    acceptable_before: int = 0
    acceptable_after: int = 0
    forbidden_before: int = 0
    forbidden_after: int = 0
    unclear_before: int = 0
    unclear_after: int = 0
    quotes_before: int = 0
    quotes_after: int = 0
    quotes_accepted_before: int = 0
    quotes_accepted_after: int = 0


@dataclass
class NoticeSection:
    """Real notices, or synthetic ones: never mixed."""
    notices: list[str] = field(default_factory=list)
    extraction_misses: list[str] = field(default_factory=list)  # excerpt not sufficient: no model is scored on them
    models: dict[str, ModelScore] = field(default_factory=dict)
    pairs: list[Pair] = field(default_factory=list)
    replays: list[Replay] = field(default_factory=list)


@dataclass
class RunnerScore:
    runner: str
    runs: list[int] = field(default_factory=list)
    parts: int = 0
    errors: list[tuple[int, str, str]] = field(default_factory=list)  # (run, part, error)
    compared: int = 0           # rows with a result on a part the reference has
    matches_reference: int = 0  # ... with the reference's label and risk
    differs: list[tuple[int, str, tuple[str | None, str | None], tuple[str | None, str | None]]] = \
        field(default_factory=list)                                   # (run, part, (label, risk), reference)
    flips: list[str] = field(default_factory=list)                    # parts whose label or risk changes between runs
    mean_issues: float | None = None
    mean_seconds: float | None = None
    mean_calls: float | None = None


@dataclass
class PartSection:
    reference: dict[str, tuple[str | None, str | None]] = field(default_factory=dict)  # part -> (label, risk)
    runners: dict[str, RunnerScore] = field(default_factory=dict)


@dataclass
class BenchmarkReport:
    real: NoticeSection
    synthetic: NoticeSection
    parts: PartSection
    unlabelled: list[str] = field(default_factory=list)  # answered notices that have no label; not scored
    notes: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------- scoring

def score(labels: Mapping[str, NoticeLabel], answers: SavedAnswers, *,
          quote_floors: Sequence[float] = QUOTE_FLOORS,
          close_margins: Sequence[float] = CLOSE_MARGINS) -> BenchmarkReport:
    """The benchmark report. Notices with an insufficient excerpt, failed notices and unlabelled ones are not scored."""
    rules = _rules(quote_floors, close_margins)
    sections = [_section({key: label for key, label in labels.items() if label.synthetic is synthetic},
                         answers.notice_answers, rules) for synthetic in (False, True)]
    report = BenchmarkReport(sections[0], sections[1], _parts(answers.part_results),
                             unlabelled=sorted({a.notice for a in answers.notice_answers if a.notice not in labels}))
    for model in sorted({a.model for a in answers.notice_answers}):
        given = [a for a in answers.notice_answers if a.model == model and a.error is None and a.notice in labels]
        bare = sum(a.category_probabilities is None for a in given)
        if bare:
            report.notes.append(f"{model}: {bare} of {len(given)} answers carry no probabilities; the quote floor "
                                "and the close-category rule are replayed on the other answers only.")
    # What the time budget left out is counted with the errors below; say how much it was, by run.
    for kind, rows in (("notice answers", [(a.model, a.run, a.error) for a in answers.notice_answers]),
                       ("parts", [(p.runner, p.run, p.error) for p in answers.part_results])):
        for name in sorted({name for name, _, _ in rows}):
            cut = {run: sum(1 for n, r, e in rows if (n, r, e) == (name, run, NOT_RUN))
                   for run in sorted({r for n, r, _ in rows if n == name})}
            if any(cut.values()):
                total = sum(1 for n, _, _ in rows if n == name)
                report.notes.append(f"{name}: {sum(cut.values())} of {total} {kind} were not run ({NOT_RUN}): "
                                    + ", ".join(f"run {run} {count}" for run, count in cut.items()) + ".")
    return report


def _section(labels: Mapping[str, NoticeLabel], answers: Iterable[NoticeAnswer],
             rules: list[tuple[str, _Rule]]) -> NoticeSection:
    section = NoticeSection(notices=list(labels),
                            extraction_misses=[key for key, label in labels.items() if not label.excerpt_sufficient])
    mine = [answer for answer in answers if answer.notice in labels]
    for model in sorted({answer.model for answer in mine}):
        given = sorted((a for a in mine if a.model == model), key=lambda a: (a.run, a.notice))
        result = section.models[model] = ModelScore(model, runs=sorted({a.run for a in given}))
        result.unanswered = [key for key in labels if key not in {a.notice for a in given}]
        scored: list[NoticeAnswer] = []
        for answer in given:
            label = labels[answer.notice]
            if answer.error is not None:
                result.errors.append((answer.run, answer.notice, answer.error))
            elif not label.excerpt_sufficient:
                result.extraction_miss_answers += 1
            else:
                scored.append(answer)
                _count(result, label, answer)
        finals: dict[str, list[str]] = {}
        for answer in scored:
            finals.setdefault(answer.notice, []).append(str(answer.final_category))
        result.scored_notices = list(finals)
        result.flips = {notice: seen for notice, seen in finals.items() if len(set(seen)) > 1}
        result.right = [notice for notice, seen in finals.items() if set(seen) <= set(labels[notice].acceptable)]
        section.replays += [_replay(name, rule, model, labels, scored) for name, rule in rules]
    for first, second in combinations(section.models, 2):
        one, other = section.models[first], section.models[second]
        shared = [key for key in labels if key in one.scored_notices and key in other.scored_notices]
        section.pairs.append(Pair(
            first, second,
            only_first=[key for key in shared if key in one.right and key not in other.right],
            only_second=[key for key in shared if key in other.right and key not in one.right],
            both=sum(key in one.right and key in other.right for key in shared),
            neither=sum(key not in one.right and key not in other.right for key in shared)))
    return section


def _count(result: ModelScore, label: NoticeLabel, answer: NoticeAnswer) -> None:
    final = answer.final_category
    for tally in (result.tally, result.by_layout.setdefault(label.layout, Tally()),
                  result.by_manufacturer.setdefault(label.manufacturer, Tally())):
        tally.add(label, final, answer.quote)
    row = result.confusion.setdefault("/".join(label.acceptable), {})
    row[str(final)] = row.get(str(final), 0) + 1
    # The two absolute rules of the bar.
    if "end_of_life" in label.acceptable and final in ("routine_change", "design_or_part_change"):
        result.eol_lowered.append((answer.run, answer.notice, str(final)))
    if "end_of_life" in label.forbidden and final == "end_of_life":
        result.false_eol.append((answer.run, answer.notice))
    if final == "unclear":
        reason = answer.unclear_reason or "not recorded"
        result.unclear_by_reason[reason] = result.unclear_by_reason.get(reason, 0) + 1
    if final == "end_of_life":
        result.eol_without_part += [(answer.run, answer.notice, part) for part in answer.parts
                                    if label.parts.get(part) == "none"]


# ------------------------------------------------------------- the undecided rules

# A rule: the answer -> (final category, quote) under the rule, or None when the saved
# answer does not carry what the rule needs.
_Rule = Callable[[NoticeAnswer], "tuple[Category | None, str | None] | None"]


def _routine_without_quote(answer: NoticeAnswer) -> tuple[Category | None, str | None] | None:
    """Open question 6: a routine answer with no sentence behind it stays routine_change."""
    if answer.final_category != "unclear" or answer.unclear_reason != "quote_unverified":
        return answer.final_category, answer.quote
    if answer.model_category is None:
        return None
    if answer.model_category == "routine_change" and not answer.eol_signal:
        return "routine_change", None
    return answer.final_category, answer.quote


def _quote_floor(floor: float) -> _Rule:
    """Open question 2: a quote the model gave less than `floor` is rejected, so the notice is unclear."""
    def rule(answer: NoticeAnswer) -> tuple[Category | None, str | None] | None:
        if answer.quote is None:
            return answer.final_category, None
        if answer.quote_probability is None:
            return None
        return ("unclear", None) if answer.quote_probability < floor else (answer.final_category, answer.quote)
    return rule


def _close_category(margin: float) -> _Rule:
    """Open question 3: the top two categories less than `margin` apart make the notice unclear."""
    def rule(answer: NoticeAnswer) -> tuple[Category | None, str | None] | None:
        if answer.category_probabilities is None:
            return None
        top = sorted(answer.category_probabilities.values(), reverse=True) + [0.0]
        return ("unclear", None) if top[0] - top[1] < margin else (answer.final_category, answer.quote)
    return rule


def _rules(quote_floors: Sequence[float], close_margins: Sequence[float]) -> list[tuple[str, _Rule]]:
    return ([("routine_without_quote", _routine_without_quote)]
            + [(f"quote_floor {floor:g}", _quote_floor(floor)) for floor in quote_floors]
            + [(f"close_category {margin:g}", _close_category(margin)) for margin in close_margins])


def _replay(name: str, rule: _Rule, model: str, labels: Mapping[str, NoticeLabel],
            scored: list[NoticeAnswer]) -> Replay:
    replay = Replay(name, model)
    before, after = Tally(), Tally()
    for answer in scored:
        label, outcome = labels[answer.notice], rule(answer)
        if outcome is None:
            replay.not_replayable += 1
            continue
        replay.replayable += 1
        before.add(label, answer.final_category, answer.quote)
        after.add(label, *outcome)
        if outcome[0] != answer.final_category:
            replay.changed.append((answer.run, answer.notice, str(answer.final_category), str(outcome[0])))
    for name_ in ("acceptable", "forbidden", "unclear", "quotes", "quotes_accepted"):
        setattr(replay, f"{name_}_before", getattr(before, name_))
        setattr(replay, f"{name_}_after", getattr(after, name_))
    return replay


# ------------------------------------------------------------------------- parts

def _mean(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) / len(known) if known else None


def _parts(rows: Sequence[PartResult]) -> PartSection:
    section = PartSection()
    for row in sorted((r for r in rows if r.runner == REFERENCE_RUNNER and r.error is None), key=lambda r: r.run):
        section.reference.setdefault(row.part, (row.label, row.risk))  # the first run; the oracle does not vary
    for runner in sorted({row.runner for row in rows} - {REFERENCE_RUNNER}):
        mine = sorted((row for row in rows if row.runner == runner), key=lambda row: row.run)
        result = section.runners[runner] = RunnerScore(runner, runs=sorted({row.run for row in mine}),
                                                       parts=len({row.part for row in mine}))
        seen: dict[str, set[tuple[str | None, str | None]]] = {}
        for row in mine:
            if row.error is not None:
                result.errors.append((row.run, row.part, row.error))
                continue
            seen.setdefault(row.part, set()).add((row.label, row.risk))
            if row.part in section.reference:
                result.compared += 1
                if (row.label, row.risk) == section.reference[row.part]:
                    result.matches_reference += 1
                else:
                    result.differs.append((row.run, row.part, (row.label, row.risk), section.reference[row.part]))
        result.flips = [part for part, results in seen.items() if len(results) > 1]
        result.mean_issues = _mean(row.issues for row in mine)
        result.mean_seconds = _mean(row.seconds for row in mine)
        result.mean_calls = _mean(row.calls for row in mine)
    return section


# --------------------------------------------------------------------- rendering

def _of(count: int, total: int) -> str:
    return f"{count} of {total}" + (f" ({100 * count / total:.0f}%)" if total else "")


def _listed(items: Iterable[Any]) -> str:
    return ", ".join(str(item) for item in items) or "none"


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    lines = [" | ".join(head), " | ".join("---" for _ in head)]
    return [f"| {line} |" for line in lines + [" | ".join(str(cell) for cell in row) for row in rows]] + [""]


def _render_section(title: str, section: NoticeSection) -> list[str]:
    scored = len(section.notices) - len(section.extraction_misses)
    out = [f"## {title}", "",
           f"{len(section.notices)} labelled notices, {scored} scored. Extraction misses (excerpt not sufficient, "
           f"no model scored): {len(section.extraction_misses)} ({_listed(section.extraction_misses)}).", ""]
    if not section.models:
        return out + ["No answers.", ""]
    out += _table(["model", "runs", "scored", "acceptable", "forbidden", "unclear", "quote accepted", "flips",
                   "errors"],
                  [[m.model, len(m.runs), m.tally.scored, _of(m.tally.acceptable, m.tally.scored), m.tally.forbidden,
                    m.tally.unclear, _of(m.tally.quotes_accepted, m.tally.quotes), len(m.flips), len(m.errors)]
                   for m in section.models.values()])
    for m in section.models.values():
        out += [f"### {m.model}", "", "Confusion (label -> final category, answers over all runs):", ""]
        finals: list[str] = [c for c in CATEGORIES if any(c in row for row in m.confusion.values())]
        out += _table(["label"] + finals, [[expected] + [row.get(c, 0) for c in finals]
                                           for expected, row in m.confusion.items()])
        out.append(f"- Absolute rule 1, an end_of_life notice finished as a change: {len(m.eol_lowered)}.")
        out += [f"  - run {run}, {notice}: finished {final}" for run, notice, final in m.eol_lowered]
        out.append(f"- Absolute rule 2, end_of_life on a notice that forbids it: {len(m.false_eol)}.")
        out += [f"  - run {run}, {notice}: finished end_of_life" for run, notice in m.false_eol]
        out.append("- Unclear by reason: " + _listed(f"{reason} {count}" for reason, count in
                                                     m.unclear_by_reason.items()) + ".")
        out.append(f"- Flips across runs: {len(m.flips)} notices.")
        out += [f"  - {notice}: {' / '.join(seen)}" for notice, seen in m.flips.items()]
        out.append(f"- End-of-life results on a notice that does not name the part: {len(m.eol_without_part)} "
                   f"({_listed(f'run {run} {notice} for {part}' for run, notice, part in m.eol_without_part)}).")
        out.append(f"- Failed to run: {len(m.errors)} "
                   f"({_listed(f'run {run} {notice} {error}' for run, notice, error in m.errors)}). "
                   f"Answers left out as extraction misses: {m.extraction_miss_answers}. "
                   f"Notices never answered: {len(m.unanswered)} ({_listed(m.unanswered)}).")
        out.append("")
        for name, split in (("layout", m.by_layout), ("manufacturer", m.by_manufacturer)):
            out += _table([name, "scored", "acceptable", "forbidden", "unclear", "quote accepted"],
                          [[key, t.scored, _of(t.acceptable, t.scored), t.forbidden, t.unclear,
                            _of(t.quotes_accepted, t.quotes)] for key, t in split.items()])
    out += ["### Paired disagreements", "", "A notice is right for a model when its final category is acceptable in "
            "every run. Only notices both models were scored on are compared.", ""]
    for pair in section.pairs:
        out += [f"{pair.first} against {pair.second}: both right {pair.both}, neither {pair.neither}.",
                f"- Only {pair.first} right ({len(pair.only_first)}): {_listed(pair.only_first)}",
                f"- Only {pair.second} right ({len(pair.only_second)}): {_listed(pair.only_second)}", ""]
    out += ["### Rules that are not built, replayed on the saved answers", ""]
    out += _table(["rule", "model", "replayed", "not replayable", "changed", "acceptable", "forbidden", "unclear",
                   "quote accepted"],
                  [[r.rule, r.model, r.replayable, r.not_replayable, len(r.changed),
                    f"{r.acceptable_before} -> {r.acceptable_after}", f"{r.forbidden_before} -> {r.forbidden_after}",
                    f"{r.unclear_before} -> {r.unclear_after}",
                    f"{r.quotes_accepted_before} of {r.quotes_before} -> {r.quotes_accepted_after} of {r.quotes_after}"]
                   for r in section.replays])
    for r in section.replays:
        out += [f"- {r.rule}, {r.model}, run {run}, {notice}: {before} -> {after}"
                for run, notice, before, after in r.changed]
    return out + [""]


def render_report(report: BenchmarkReport) -> str:
    """The report as Markdown: counts first, percentages beside them, every disagreement by name."""
    out = ["# Evidence Researcher benchmark", ""]
    out += [f"- {note}" for note in report.notes]
    if report.unlabelled:
        out.append(f"- Answers about notices without a label, not scored: {_listed(report.unlabelled)}.")
    out.append("")
    out += _render_section("Real notices", report.real)
    out += _render_section("Synthetic notices (never part of an accuracy figure)", report.synthetic)
    out += ["## Parts", "", f"Reference: the {REFERENCE_RUNNER} pass, {len(report.parts.reference)} parts.", ""]

    def mean(value: float | None) -> str:
        return "-" if value is None else f"{value:.1f}"
    out += _table(["runner", "runs", "parts", "same label and risk as the reference", "flips", "errors",
                   "issues per part", "seconds per part", "model calls per part"],
                  [[r.runner, len(r.runs), r.parts, _of(r.matches_reference, r.compared), len(r.flips), len(r.errors),
                    mean(r.mean_issues), mean(r.mean_seconds), mean(r.mean_calls)]
                   for r in report.parts.runners.values()])
    for r in report.parts.runners.values():
        out += [f"- {r.runner}, run {run}, {part}: {got[0]}/{got[1]}, reference {ref[0]}/{ref[1]}"
                for run, part, got, ref in r.differs]
        out += [f"- {r.runner}, run {run}, {part}: failed with {error}" for run, part, error in r.errors]
    return "\n".join(out).rstrip() + "\n"
