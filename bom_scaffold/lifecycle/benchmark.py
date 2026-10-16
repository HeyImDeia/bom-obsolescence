"""The Nimble against Qwen benchmark on the recorded notices: the runs, with the models injected.

Benchmark and test support; nothing in production imports this module. DigiKey is always
the replay of `notice_recording`, so no DigiKey call is possible. The two models are
callables: `nimble(state, questions)` (a `DecisionModelClient`) and `qwen(payload)` (an
`OpenAICompatibleClient`). `scripts/lifecycle/nimble_benchmark.py` builds them; tests and
the dry run pass `FakeNimble` and `FakeQwen`.

`run_benchmark` returns the saved answers `benchmark_scoring.parse_answers` reads:

- notice level: every labelled notice through each model's production classifier. Nimble is
  asked one notice at a time. Qwen is asked per part, in groups of up to six, newest first,
  as the researcher sends them. A notice that several parts list is asked in each of those
  parts' groups; its row is the answer in the first part's group (recorded order) and the
  other answers are kept in the row's `other_groups`.
- part level: every recorded part through the lookup, a runner behind the researcher hook
  and `assess_lifecycle`. The runner named "oracle" is the Nimble runner with
  `OracleDecisions` as its model: what a perfect classifier would give.

Requests go to one model at a time: the oracle pass, then everything for Nimble, then
everything for Qwen.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator, Mapping, Sequence

from ..contracts import PartIdentity
from .benchmark_scoring import NOT_RUN, REFERENCE_RUNNER, VERSION, parse_answers, render_report, score
from .evidence_records import SourceBatch, SourceRecord, parse_json
from .evidence_researcher import EvidenceResearcher, _choice
from .nimble_researcher import NimbleResearcher
from .notice_labels import NoticeLabel, quote_matches
from .notice_recording import NoticeFixtures
from .pcn_classifier import (
    CATEGORIES, MAX_NOTICES, NIMBLE_TECHNICAL_FACTS, PcnDecision, PcnNotice, candidate_sentences,
    classify_notices, classify_notices_nimble, unclear_reason,
)
from .pcn_documents import parse_notice
from .research_steps import ResearchFailure, model_call
from .service import (
    _RESEARCH_QUESTIONS, _lookup_digikey, assess_lifecycle, configure_evidence_researcher,
    invoke_evidence_researcher, research_if_needed,
)
from .sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources


Ask = Callable[[Any, dict[str, Any]], dict[str, Any]]
Transport = Callable[[dict[str, Any]], dict[str, Any]]
# (part, [(notice id, notice)]): one part's labelled notices, newest first. The part is None
# for a synthetic notice that belongs to no part.
NoticeGroup = tuple[str | None, list[tuple[str, PcnNotice]]]
WARM_UP_STATE = {"title": "Warm-up", "text": "This request only loads the model."}
WARM_UP_QUESTIONS = {"ready": {"type": "choice", "instructions": "Is this a warm-up request?",
                               "criteria": {"yes": "it is a warm-up request", "no": "it is not"}}}


# ------------------------------------------------------------------ the oracle

class OracleDecisions:
    """A decision model that answers from the label manifest.

    The category is the label's first acceptable one; the quote is the first offered sentence
    that `quote_matches` accepts, else `none`; the supply question is yes exactly on an
    end-of-life label. The technical facts, asked only after a routine or unclear category,
    are all no, so that category stands. A notice is recognized by its excerpt, which
    is what the classifier sends as `text`; an unknown text is a `LookupError`. `only` limits
    it to those notice ids, which saves parsing the other texts.
    """
    def __init__(self, labels: Mapping[str, NoticeLabel], folder: Path, *,
                 only: Sequence[str] | None = None) -> None:
        self._labels: dict[str, NoticeLabel] = {}
        for label in labels.values():
            if only is not None and label.notice_id not in only:
                continue
            text = (Path(folder) / label.file).read_text(encoding="utf-8")
            self._labels[parse_notice(text, next(iter(label.parts), "")).excerpt] = label

    def label(self, state: Any) -> NoticeLabel:
        try:
            return self._labels[state["text"]]
        except (KeyError, TypeError):
            raise LookupError("The oracle has no label for this notice text.") from None

    def __call__(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        label = self.label(state)
        answers = {}
        for name, question in questions.items():
            if question["type"] == "noul":  # The supply question: yes exactly on an end-of-life label.
                answers[name] = {"type": "noul", "noul": 1.0 if label.acceptable[0] == "end_of_life" else 0.0}
                continue
            options = question["criteria"]
            if name in NIMBLE_TECHNICAL_FACTS:
                choice = _NO_FACT[name]
            else:
                choice = label.acceptable[0] if name == "category" else next(
                    (key for key, sentence in options.items() if key != "none" and quote_matches(sentence, label)),
                    "none")
            answers[name] = _choice_answer(choice, {key: 1.0 if key == choice else 0.0 for key in options})
        return answers


# The answer that leaves a routine or unclear category as it is.
_NO_FACT = {name: "unstated" if name == "stated_impact" else "no" for name in NIMBLE_TECHNICAL_FACTS}


def _choice_answer(choice: str, probabilities: dict[str, float]) -> dict[str, Any]:
    return {"type": "choice", "choice": choice, "probabilities": probabilities}


# ------------------------------------------------------------------ fake models (dry run, tests)

_FAKE_EOL = re.compile(r"(?i)discontinu|obsolet|last[- ]time[- ]buy|end[- ]of[- ]life")
_FAKE_DESIGN = re.compile(r"(?i)design change|datasheet|die rev")


def _fake_category(text: str) -> str:
    return ("end_of_life" if _FAKE_EOL.search(text) else
            "design_or_part_change" if _FAKE_DESIGN.search(text) else "routine_change")


class FakeNimble:
    """Stands in for Nimble: a keyword category at 0.9, the first sentence offered at 0.8, a
    yes to the supply question (0.9) exactly when the keyword category is end of life, and no
    to every technical fact (0.8), which keeps the keyword category."""
    def __call__(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        answers = {}
        for name, question in questions.items():
            if question["type"] == "noul":
                answers[name] = {"type": "noul", "noul": 0.9 if _FAKE_EOL.search(state["text"]) else 0.1}
                continue
            options = list(question["criteria"])
            choice, share = ((_fake_category(state["text"]), 0.9) if name == "category" else
                             (_NO_FACT[name], 0.8) if name in NIMBLE_TECHNICAL_FACTS else (options[0], 0.8))
            rest = round((1 - share) / max(1, len(options) - 1), 4)
            answers[name] = _choice_answer(choice, {key: share if key == choice else rest for key in options})
        return answers


class FakeQwen:
    """Stands in for Qwen: the tool request, a keyword classification and an empty analysis.

    `quotes=False` answers with a sentence that is in no notice, as a model that paraphrases does.
    """
    def __init__(self, quotes: bool = True) -> None:
        self.quotes = quotes

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        asked = json.loads(payload["messages"][1]["content"])
        if "tools" in payload:
            name = payload["tools"][0]["function"]["name"]
            return {"choices": [{"finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [{"id": "call_0", "type": "function", "function": {
                    "name": name, "arguments": json.dumps({"subject": asked["subject"]})}}]}}]}
        if payload["response_format"]["json_schema"]["name"] == "pcn_classification":
            content: dict[str, Any] = {"notices": [{
                "notice_id": notice["notice_id"], "category": _fake_category(notice["text"]),
                "quote": (candidate_sentences(notice["text"]) or [notice["text"][:60]])[0] if self.quotes
                else "This sentence is in no notice."} for notice in asked["notices"]]}
        else:
            content = {"reviewed_record_ids": asked["expected_record_ids"], "conflicts": [],
                       "missing_information": [], "limitations": [], "question_reviews": [
                           {"question_id": question["question_id"], "supporting_record_ids": [],
                            "remaining_gap": "The reviewed records do not settle this."}
                           for question in asked["questions"]]}
        return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(content)}}]}


# ------------------------------------------------------------------ the notice set

def notice_groups(fixtures: NoticeFixtures, labels: Mapping[str, NoticeLabel], now: str, *,
                  parts: Sequence[str] | None = None) -> list[NoticeGroup]:
    """Every labelled notice as the classifier's input, per recorded part and newest first.

    All the notices a part lists are here, not only the ten the adapter reads. A notice whose
    text gives no excerpt is left out; `run_benchmark` records it as failed. A synthetic notice
    with no recorded part is a group of its own.
    """
    by_part: dict[str, list[tuple[str, str, PcnNotice]]] = {}
    for listing in fixtures.listed_notices():
        notice_id = listing.file[:-4] if listing.file else ""
        if notice_id not in labels or (parts is not None and listing.part not in parts):
            continue
        rows = by_part.setdefault(listing.part, [])
        if notice_id in [known for _, known, _ in rows]:
            continue
        notice = _notice(fixtures.folder, labels[notice_id], listing.part, listing.manufacturer, listing.link,
                         listing.pcn_type if isinstance(listing.pcn_type, str) else None, now)
        if notice is not None:
            rows.append((notice.record["published_on"] or "", notice_id, notice))
    groups: list[NoticeGroup] = []
    for part, rows in by_part.items():
        rows.sort(key=lambda row: row[0], reverse=True)  # Stable: DigiKey's order among equal dates.
        groups.append((part, [(notice_id, notice) for _, notice_id, notice in rows]))
    listed = {notice_id for _, group in groups for notice_id, _ in group}
    for notice_id, label in labels.items():
        if label.synthetic and notice_id not in listed and parts is None:
            notice = _notice(fixtures.folder, label, next(iter(label.parts), ""), label.manufacturer, None, None, now)
            if notice is not None:
                groups.append((None, [(notice_id, notice)]))
    return groups


def sampled_groups(groups: Sequence[NoticeGroup], notices: Sequence[str],
                   parts: Sequence[str] = ()) -> list[NoticeGroup]:
    """The groups cut down to a sample: each sampled notice once, in the first part's group that lists it.

    The groups of `parts` (the sample's parts) come first, so a notice they share with other
    parts is asked with theirs.
    """
    seen: set[str] = set()
    kept: list[NoticeGroup] = []
    for part, group in sorted(groups, key=lambda group: group[0] not in parts):  # Stable.
        mine = [(notice_id, notice) for notice_id, notice in group if notice_id in notices and notice_id not in seen]
        seen.update(notice_id for notice_id, _ in mine)
        if mine:
            kept.append((part, mine))
    return kept


def _notice(folder: Path, label: NoticeLabel, part: str, manufacturer: str, link: Any, pcn_type: str | None,
            now: str) -> PcnNotice | None:
    parsed = parse_notice((folder / label.file).read_text(encoding="utf-8"), part)
    if not parsed.excerpt:
        return None
    number = parsed.pcn_number or label.notice_id
    record: SourceRecord = {
        "record_id": "pcn_0", "subject": {"kind": "mpn", "value": part, "namespace": manufacturer},
        "claim": f"{manufacturer} change notice {number}.",
        "source_locator": link if isinstance(link, str) else f"https://{label.file}.invalid/",
        "publisher": manufacturer, "retrieved_at": now, "published_on": parsed.published_on,
        "effective_on": parsed.effective_on, "limitations": [], "authority": "manufacturer",
        "category": "unspecified", "lifecycle_status": None}
    return PcnNotice(record=record, pcn_number=number, title=parsed.title or label.notice_id, excerpt=parsed.excerpt,
                     pcn_type=pcn_type, sentences=parsed.sentences)


def _numbered(notices: Sequence[PcnNotice]) -> list[PcnNotice]:
    """Copies with the record IDs the adapter gives the notices of one call."""
    copies = []
    for index, notice in enumerate(notices):
        copy = deepcopy(notice)
        copy.record["record_id"] = f"pcn_{index}"
        copies.append(copy)
    return copies


# ------------------------------------------------------------------ recording a model's calls

class _Recorded:
    """A model with every call kept: its seconds, and what `keep` takes from the answer."""
    def __init__(self, model: Callable[..., Any], timer: Callable[[], float],
                 keep: Callable[[tuple[Any, ...], Any], dict[str, Any]]) -> None:
        self.model, self.timer, self.keep = model, timer, keep
        self.calls: list[dict[str, Any]] = []

    def __call__(self, *args: Any) -> Any:
        started = self.timer()
        try:
            answer = self.model(*args)
        except Exception as exc:
            self.calls.append({"seconds": _seconds(self.timer() - started), "error": type(exc).__name__})
            raise
        self.calls.append({"seconds": _seconds(self.timer() - started), **self.keep(args, answer)})
        return answer


def _seconds(value: float) -> float:
    return round(value, 3)


def _nimble_call(args: tuple[Any, ...], answers: Any) -> dict[str, Any]:
    return {"questions": list(args[1]), "answers": answers}


def _qwen_call(args: tuple[Any, ...], response: Any) -> dict[str, Any]:
    try:
        return {"content": _choice(response)["message"].get("content")}
    except (ValueError, TypeError, KeyError, AttributeError):
        return {"content": None}


def _failure(exc: Exception) -> str:
    return exc.code if isinstance(exc, ResearchFailure) else type(exc).__name__


# ------------------------------------------------------------------ notice level

def _decided(decision: PcnDecision) -> dict[str, Any]:
    return {"quote": decision.quote, "final_category": decision.category,
            "unclear_reason": unclear_reason(decision), "eol_signal": decision.eol_signal}


def nimble_notice(ask: Ask, notice: PcnNotice, *, timer: Callable[[], float] = time.perf_counter) -> dict[str, Any]:
    """One notice through `classify_notices_nimble`: the saved-answer fields and the raw calls."""
    asked: list[dict[str, Any]] = []

    def kept(state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        asked.append(questions)
        return model_call(recorded, state, questions)

    recorded = _Recorded(ask, timer, _nimble_call)
    started = timer()
    row: dict[str, Any] = {}
    try:
        [decision] = classify_notices_nimble(kept, _numbered([notice]))
        row.update(_decided(decision), error=None)
    except Exception as exc:  # An outage or a broken notice is a recorded failure, not a lost row.
        decision = None
        row["error"] = _failure(exc)
    calls = recorded.calls
    first = calls[0].get("answers", {}).get("category") if calls else None
    if isinstance(first, dict):
        row["model_category"] = first.get("choice") if first.get("choice") in CATEGORIES else None
        row["category_probabilities"] = _probabilities(first)
    if decision is not None and decision.quote:
        # A later group can return none. Keep the probability from the last call
        # that actually selected the winning sentence, including any play-off.
        for questions, call in reversed(list(zip(asked, calls))):
            for name, question in questions.items():
                answer = call.get("answers", {}).get(name)
                if isinstance(answer, dict) and question.get("criteria", {}).get(answer.get("choice")) == decision.quote:
                    row["quote_probability"] = (_probabilities(answer) or {}).get(answer["choice"])
                    break
            if "quote_probability" in row:
                break
    row.update(seconds=_seconds(timer() - started), calls=len(calls), raw_calls=calls)
    return row


def _probabilities(answer: dict[str, Any]) -> dict[str, float] | None:
    given = answer.get("probabilities")
    if isinstance(given, dict) and given and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in given.values()):
        return given
    return None


def qwen_group(transport: Transport, model: str | None, notices: Sequence[PcnNotice], *,
               timer: Callable[[], float] = time.perf_counter) -> list[dict[str, Any]]:
    """Up to six notices in one `classify_notices` call, as the Qwen researcher makes it.

    One dictionary per notice, in order. `model_category` is the model's own last answer for
    the notice, also when Python rejected its quote. Seconds are the group's, shared equally.
    """
    recorded = _Recorded(transport, timer, _qwen_call)
    # The recorder hides the client, so its model name is passed on here.
    complete = EvidenceResearcher(recorded, lambda _: SourceBatch(), frozenset(),
                                  model=model or getattr(transport, "model", None))._completion
    numbered = _numbered(notices)
    started = timer()
    rows: list[dict[str, Any]]
    try:
        decisions = classify_notices(complete, numbered, _choice)
        rows = [{**_decided(decision), "error": None} for decision in decisions]
    except Exception as exc:
        rows = [{"error": _failure(exc)} for _ in numbered]
    own: dict[str, str] = {}
    for call in recorded.calls:
        try:
            for entry in parse_json(call.get("content"))["notices"]:
                if entry["category"] in CATEGORIES:
                    own[entry["notice_id"]] = entry["category"]
        except (ValueError, TypeError, KeyError):
            continue
    seconds = timer() - started
    for row, notice in zip(rows, numbered):
        row.update(model_category=own.get(notice.record["record_id"]), calls=len(recorded.calls),
                   seconds=_seconds(seconds / len(numbered)),
                   group={"size": len(numbered), "seconds": _seconds(seconds), "raw_calls": recorded.calls})
    return rows


def _nimble_notices(ask: Ask, groups: Sequence[NoticeGroup], run: int, timer: Callable[[], float],
                    spent: Callable[[], bool] = lambda: False) -> Iterator[dict[str, Any]]:
    seen: set[str] = set()
    for part, group in groups:
        for notice_id, notice in group:
            if notice_id not in seen:  # Asked once, as the first part that lists it.
                seen.add(notice_id)
                yield {"model": "nimble", "run": run, "notice": notice_id, "parts": [part] if part else [],
                       **({"error": NOT_RUN} if spent() else nimble_notice(ask, notice, timer=timer))}


def _qwen_notices(transport: Transport, model: str | None, groups: Sequence[NoticeGroup], run: int,
                  timer: Callable[[], float], spent: Callable[[], bool] = lambda: False) -> Iterator[list[dict[str, Any]]]:
    """The new rows after each call; a notice asked again in a later part's group is added to its row."""
    first: dict[str, dict[str, Any]] = {}
    for part, group in groups:
        for start in range(0, len(group), MAX_NOTICES):
            chunk = group[start:start + MAX_NOTICES]
            new = []
            if spent():  # The time budget is used up: the group is not sent.
                for notice_id, _ in chunk:
                    if notice_id not in first:
                        first[notice_id] = {"model": "qwen", "run": run, "notice": notice_id,
                                            "parts": [part] if part else [], "error": NOT_RUN}
                        new.append(first[notice_id])
                yield new
                continue
            for (notice_id, _), answer in zip(chunk, qwen_group(transport, model, [n for _, n in chunk], timer=timer)):
                answer["group"]["part"] = part
                if notice_id in first:
                    first[notice_id].setdefault("other_groups", []).append({"part": part, **answer})
                else:
                    first[notice_id] = {"model": "qwen", "run": run, "notice": notice_id,
                                        "parts": [part] if part else [], **answer}
                    new.append(first[notice_id])
            yield new


# ------------------------------------------------------------------ part level

def part_result(subject: PartIdentity, fixtures_client: Any, calls: list[dict[str, Any]], *, now: str, today: date,
                gate: bool = False, timer: Callable[[], float] = time.perf_counter) -> dict[str, Any]:
    """One part through the lookup, the installed researcher and `assess_lifecycle`.

    `calls` is the installed runner's model-call log; the calls this part adds are counted.
    """
    before, started = len(calls), timer()
    row: dict[str, Any] = {"part": subject["value"]}
    try:
        lookup = _lookup_digikey(subject, fixtures_client, now)
        research = research_if_needed(subject, lookup) if gate else invoke_evidence_researcher({
            "subject": subject, "lookup": lookup, "known_evidence": lookup["evidence"],
            "questions": list(_RESEARCH_QUESTIONS)})
        final = assess_lifecycle(subject, lookup, research, today=today)
        value, found = final["value"], research["value"]
        row.update(
            label=value["lifecycle_label"] if value else None, risk=value["risk_level"] if value else None,
            issues=len(final["issues"]), issue_codes=[issue["code"] for issue in final["issues"]],
            error=research["issues"][-1]["code"] if research["status"] == "failed" else None,
            lookup_status=lookup["status"], research_status=research["status"], assess_status=final["status"],
            notices=[{"category": c["category"], "reason": c.get("reason"), "quote": c["quote"]}
                     for c in (found["pcn_classifications"] if found else [])])
    except Exception as exc:  # A crash is a recorded failure of this part; the run goes on.
        row["error"] = _failure(exc)
    mine = calls[before:]
    row.update(seconds=_seconds(timer() - started), calls=len(mine), raw_calls=mine)
    return row


# ------------------------------------------------------------------ the whole benchmark

def warm_up(ask: Ask) -> None:
    """One request that makes the decision model load; give `ask` a long timeout."""
    ask(WARM_UP_STATE, WARM_UP_QUESTIONS)


def run_benchmark(fixtures: NoticeFixtures, labels: Mapping[str, NoticeLabel], *, nimble: Ask | None,
                  qwen: Transport | None, now: str, today: date, runs: int = 3, qwen_model: str | None = None,
                  warm_up: Callable[[], Any] | None = None, gate: bool = False,
                  parts: Sequence[str] | None = None, meta: Mapping[str, Any] | None = None,
                  checkpoint: Callable[[dict[str, Any]], Any] | None = None,
                  timer: Callable[[], float] = time.perf_counter, notices: Sequence[str] | None = None,
                  budget_seconds: float | None = None) -> dict[str, Any]:
    """Run the oracle pass, then Nimble, then Qwen; return the saved answers.

    A model given as None is left out. `warm_up` is called once before the first Nimble
    request and its failure stops the run. `checkpoint` gets the results so far after every
    notice call and every part, so an interrupted run keeps what it measured.

    `notices` is a sample: the notice level asks only these, each once, and `parts` then
    limits the part level only. With `budget_seconds` the models take turns within each run
    (Nimble notices, Qwen notices, Nimble parts, Qwen parts), and once that much time has
    passed since the start no further notice, group or part is begun: each one left is
    saved with the error `NOT_RUN`.
    """
    began = timer()
    client = fixtures.replay_client()
    source = DigiKeyLifecycleSources(client, clock=lambda: now, read_document=fixtures.read_document)
    subjects = [s for s in fixtures.subjects() if parts is None or s["value"] in parts]
    if notices is None:
        groups = notice_groups(fixtures, labels, now, parts=parts)
    else:  # Only the sampled texts are parsed.
        groups = sampled_groups(notice_groups(fixtures, {key: labels[key] for key in notices if key in labels}, now),
                                notices, parts or ())
    answered = {notice_id for _, group in groups for notice_id, _ in group}
    # The oracle also answers the part level, which reads notices of the parts that are not sampled.
    known = answered if notices is None else answered | {
        listing.file[:-4] for listing in fixtures.listed_notices()
        if listing.file and listing.part in [s["value"] for s in subjects]}

    def spent() -> bool:
        return budget_seconds is not None and timer() - began > budget_seconds
    results: dict[str, Any] = {
        "version": VERSION,
        "meta": {**(meta or {}), "runs": runs, "now": now, "today": today.isoformat(), "gate": gate,
                 "parts": len(subjects), "notices": len(answered), "qwen_groups": sum(
                     -(-len(group) // MAX_NOTICES) for _, group in groups)},
        "notice_answers": [], "part_results": []}

    def save() -> None:
        if checkpoint:
            checkpoint(results)

    def part_level(name: str, runner: Any, calls: list[dict[str, Any]], run: int) -> None:
        configure_evidence_researcher(runner)
        try:
            for subject in subjects:
                results["part_results"].append({"runner": name, "run": run, **(
                    {"part": subject["value"], "error": NOT_RUN} if name != REFERENCE_RUNNER and spent()
                    else part_result(subject, client, calls, now=now, today=today, gate=gate, timer=timer))})
                save()
        finally:
            configure_evidence_researcher(None)

    def unreadable(model: str, run: int) -> None:
        # A wanted notice that never reaches a model is a row that says why, not a dropped one: its
        # text gives no excerpt, or no recorded part lists it with a text.
        for notice_id, label in labels.items():
            wanted = (parts is None or any(part in parts for part in label.parts)) if notices is None \
                else notice_id in notices
            if notice_id not in answered and wanted:
                text = (fixtures.folder / label.file).read_text(encoding="utf-8")
                results["notice_answers"].append({
                    "model": model, "run": run, "notice": notice_id, "parts": [],
                    "error": "not_listed" if parse_notice(text, "").excerpt else "no_excerpt"})

    oracle = _Recorded(OracleDecisions(labels, fixtures.folder, only=sorted(known)), timer, _nimble_call)
    part_level(REFERENCE_RUNNER, NimbleResearcher(oracle, source, DIGIKEY_SOURCE_HOSTS), oracle.calls, 1)
    asked = _Recorded(nimble, timer, _nimble_call) if nimble is not None else None
    sent = _Recorded(qwen, timer, lambda args, response: {}) if qwen is not None else None
    if nimble is not None and warm_up:
        started = timer()
        warm_up()
        results["meta"]["warm_up_seconds"] = _seconds(timer() - started)

    def step(model: str, level: str, run: int) -> None:
        if model == "nimble" and nimble is not None and asked is not None:
            if level == "parts":
                part_level("nimble", NimbleResearcher(asked, source, DIGIKEY_SOURCE_HOSTS), asked.calls, run)
                return
            for row in _nimble_notices(nimble, groups, run, timer, spent):
                results["notice_answers"].append(row)
                save()
            unreadable("nimble", run)
        elif model == "qwen" and qwen is not None and sent is not None:
            if level == "parts":
                part_level("qwen", EvidenceResearcher(sent, source, DIGIKEY_SOURCE_HOSTS,
                                                      model=qwen_model or getattr(qwen, "model", None)),
                           sent.calls, run)
                return
            for rows in _qwen_notices(qwen, qwen_model, groups, run, timer, spent):
                results["notice_answers"].extend(rows)
                save()
            unreadable("qwen", run)

    # Without a budget one model finishes before the other starts. With one, the models take turns
    # inside each run, so that a cut-off leaves comparable data for both.
    turns = [(model, level, run) for run in range(1, runs + 1) for level in ("notices", "parts")
             for model in ("nimble", "qwen")] if budget_seconds is not None else \
        [(model, level, run) for model in ("nimble", "qwen") for run in range(1, runs + 1)
         for level in ("notices", "parts")]
    for model, level, run in turns:
        step(model, level, run)
    save()
    return results


def report_text(results: Any, labels: Mapping[str, NoticeLabel]) -> str:
    """The Markdown report of saved answers, through the scoring function."""
    return render_report(score(labels, parse_answers(results)))


def with_second_run(results: Mapping[str, Any], second: Mapping[str, Any], suffix: str) -> dict[str, Any]:
    """`results` plus the model rows of a second results file, their model and runner renamed `<name>-<suffix>`.

    For scoring a rerun beside the run it repeats: nothing of either file is replaced, so a
    failed row of the first run stays in the report. The second file's oracle rows are left
    out (the first file has the reference); its `meta` is kept under `second_runs`.
    """
    merged = deepcopy(dict(results))
    merged["notice_answers"] = merged["notice_answers"] + [
        {**row, "model": f"{row['model']}-{suffix}"} for row in deepcopy(list(second["notice_answers"]))]
    merged["part_results"] = merged["part_results"] + [
        {**row, "runner": f"{row['runner']}-{suffix}"} for row in deepcopy(list(second["part_results"]))
        if row["runner"] != REFERENCE_RUNNER]
    meta = merged.get("meta", {})
    merged["meta"] = {**meta, "second_runs": {**meta.get("second_runs", {}), suffix: second.get("meta", {})}}
    return merged
