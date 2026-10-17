"""Record what the Alternative Finder reads for a fixed part set, and replay it offline.

Benchmark and test support; nothing in production imports this module.

Recording wraps the finder's three injection points (the DigiKey client, the
Nexar client and the model client), so the real finder decides what is asked.
Each part runs once per requirement scenario (``SCENARIOS``) on a fresh
``W4Cache``: a cache already holding an answer would serve it without a call,
and that answer would be missing from the recording. Replay stands in for the
same three clients, so the real finder then runs on saved data with no network.

Each part then runs once more per scenario with the oracle (``oracle.py``) in
place of the model, so the DigiKey calls only the oracle's answers lead to (its
filters' KeywordSearch, a ProductDetails per notice part number) are recorded too.
The oracle's own answers are not saved: they are rebuilt from the recording.

One folder holds the set (tests/data/alternatives):

- `parts.json`             the part set: each part's identity, category, role and why it was chosen.
- `parts/<part>.json.gz`   one part: its lifecycle input, every DigiKey and Nexar answer and
                           every model answer, each with `retrieved_at`, plus the source health
                           at recording time.
- `categories/<id>.json.gz` one leaf category's parametric filter options, shared by its parts.

Parts and categories are written gzipped: 250 parts take about 45 MB as plain JSON.
Replay reads plain `.json` files too, so a file can be unpacked to read or edit it.

Only the fields the finder reads are kept of each DigiKey answer; prices, images and
locale data are dropped before anything is written.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import gzip
from hashlib import sha1
import json
from pathlib import Path
import re
from typing import Any

from ..assessment import REQUIREMENTS
from ..clients.digikey import DigiKeyDuplicateProducts, DigiKeyError, DigiKeyNoRecord
from ..clients.model_client import ModelClientError
from ..clients.nexar import NexarError, NexarNoRecord
from ..contracts import AlternativeSearchRequest, Outcome, PartIdentity
from .cache import W4Cache, normalize_query
from .discovery import now_iso
from .finder import Sources, invoke_alternative_finder
from .oracle import OracleModel, published_values


DATA = Path(__file__).resolve().parents[2] / "tests/data/alternatives"
PART_SET = DATA / "parts.json"
RUNS = Path(__file__).resolve().parents[2] / "runs"

# Today's UI default, and every requirement the replacement checks have a rule for.
SCENARIOS: dict[str, list[str]] = {"none": [], "all": list(REQUIREMENTS)}

DIGIKEY_CALLS = ("product_details", "substitutions", "keyword_search", "category_filter_options")
NEXAR_CALLS = ("similar_parts",)

# Errors are saved by class name and raised again on replay, so a failed call
# replays as a failure and a "no such record" answer as that answer.
_ERRORS: dict[str, type[Exception]] = {
    cls.__name__: cls
    for cls in (
        DigiKeyError, DigiKeyNoRecord, DigiKeyDuplicateProducts,
        NexarError, NexarNoRecord, ModelClientError,
    )
}
_CLIENT_ERRORS = (DigiKeyError, NexarError, ModelClientError)

# What is saved of each answer: the fields discovery, the successor check and
# the parametric planner read. `_category` keeps the path to the leaf category.
_PARAMETERS = [{
    "ParameterId": True, "ParameterText": True, "Parameter": True, "ParameterType": True,
    "ValueId": True, "ValueText": True, "Value": True,
}]
_PRODUCT = {
    "ManufacturerProductNumber": True, "Manufacturer": {"Id": True, "Name": True},
    "ProductStatus": {"Status": True}, "ProductUrl": True, "QuantityAvailable": True,
    "Description": True, "Parameters": _PARAMETERS,
}


def _category(value: Any) -> Any:
    return _kept(value, {"CategoryId": True, "Name": True, "ChildCategories": [_category]})


_SAVED_FIELDS: dict[str, Any] = {
    "product_details": {"Product": {**_PRODUCT, "Category": _category}},
    "substitutions": {"ProductSubstitutesCount": True, "ProductSubstitutes": [{
        "SubstituteType": True, "ManufacturerProductNumber": True, "Manufacturer": {"Name": True},
        "ProductUrl": True, "DigiKeyProductNumber": True, "QuantityAvailable": True,
        "Description": True,
    }]},
    "keyword_search": {"ProductsCount": True, "Products": [_PRODUCT]},
    "category_filter_options": {"FilterOptions": {"ParametricFilters": [{
        "ParameterId": True, "ParameterName": True, "ParameterType": True,
        "FilterValues": [{
            "ValueId": True, "ValueName": True, "ProductCount": True, "RangeFilterType": True,
        }],
    }]}},
    "similar_parts": True,
}


def _kept(value: Any, fields: Any) -> Any:
    """`value` cut down to `fields`; a scalar where an object was expected is kept as sent."""
    if callable(fields):
        return fields(value)
    if fields is True or value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(fields, list):
        return [_kept(item, fields[0]) for item in value] if isinstance(value, list) else None
    if isinstance(value, dict):
        return {key: _kept(value[key], inner) for key, inner in fields.items() if key in value}
    return None


class NotRecorded(LookupError):
    """Replay was asked for something the recording does not hold: a recording gap."""


def _plain(value: Any) -> Any:
    """JSON-safe, so a request is saved and keyed the same way it is replayed."""
    return json.loads(json.dumps(value, default=str))


def _call_key(call: str, args: Sequence[Any], kwargs: Mapping[str, Any]) -> str:
    return normalize_query({"call": call, "args": _plain(list(args)), "kwargs": _plain(dict(kwargs))})


def model_key(schema_name: str, messages: Sequence[Mapping[str, Any]]) -> str:
    """One model answer per distinct prompt: the prompts carry no timestamps."""
    text = json.dumps({"schema_name": schema_name, "messages": _plain(list(messages))}, sort_keys=True)
    return sha1(text.encode("utf-8")).hexdigest()


def _error(exc: Exception) -> dict[str, Any]:
    return {"type": type(exc).__name__, "code": getattr(exc, "code", None), "message": str(exc)}


def _raise(error: Mapping[str, Any]) -> None:
    raise _ERRORS[error["type"]](error.get("code") or "", error.get("message") or "")


# --------------------------------------------------------------------------
# The part set
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PartChoice:
    """One part of the set, and why it is in it."""

    subject: PartIdentity
    category: str   # passive, regulator, op_amp, logic, mcu, rf, interface, ...
    role: str       # at_risk or control
    expect: str     # the lifecycle status it was chosen for
    why: str


def load_part_set(path: Path = PART_SET) -> list[PartChoice]:
    return [PartChoice(**part) for part in json.loads(Path(path).read_text(encoding="utf-8"))]


DRAWN = DATA / "parts_drawn.json"


def benchmark_parts(folder: Path = DATA) -> list[PartChoice]:
    """The set the benchmark and the labels run on: parts.json, and every part
    drawn into parts_drawn.json that has been recorded since."""
    recording = FinderRecording(folder)
    parts = load_part_set(Path(folder) / PART_SET.name)
    drawn_path = Path(folder) / DRAWN.name
    if drawn_path.exists():
        parts += [choice for choice in load_part_set(drawn_path) if recording.has_part(choice.subject)]
    return parts


def finder_request(
    subject: PartIdentity, lifecycle: Outcome[Any], requirements: Sequence[str]
) -> AlternativeSearchRequest:
    """The request the integration assembles for one at-risk line (`_search_alternatives`)."""
    return {
        "original": dict(subject),  # type: ignore[typeddict-item]
        "lifecycle": lifecycle,
        "context": {
            "scope": "replacement",
            "requirements": list(requirements),
            "source_notes": "Alternative Finder benchmark scenario.",
        },
        "known_specifications": list(lifecycle.get("evidence") or []),
        "questions": [],
    }


# --------------------------------------------------------------------------
# Lifecycle input
# --------------------------------------------------------------------------


def identity_key(subject: Mapping[str, Any]) -> tuple[str, str]:
    return (
        " ".join(str(subject.get("value") or "").split()).casefold(),
        " ".join(str(subject.get("namespace") or "").split()).casefold(),
    )


def saved_lifecycles(runs: Path = RUNS) -> dict[tuple[str, str], tuple[str, Outcome[Any]]]:
    """Full-check lifecycle results from saved runs, newest run first wins.

    A light check read no change notices, so it carries no PCN evidence and the
    successor stage would be measured on nothing. Those are left out.
    """
    found: dict[tuple[str, str], tuple[str, Outcome[Any]]] = {}
    for path in sorted(Path(runs).glob("*/run.json"), reverse=True):
        run = json.loads(path.read_text(encoding="utf-8"))
        for part in run.get("parts") or []:
            lifecycle: Any = part.get("lifecycle") or {}
            subject = (lifecycle.get("value") or {}).get("subject")
            light = any(
                issue.get("code") == "digikey_pcn_skipped" for issue in lifecycle.get("issues") or []
            )
            if subject and not light:
                found.setdefault(identity_key(subject), (f"run:{run['run_id']}", lifecycle))
    return found


def lifecycle_for(
    subject: PartIdentity,
    saved: Mapping[tuple[str, str], tuple[str, Outcome[Any]]],
    assess: Callable[[PartIdentity], Outcome[Any]],
) -> tuple[str, Outcome[Any]]:
    """A saved full check where one exists, otherwise one real lifecycle call."""
    if identity_key(subject) in saved:
        return saved[identity_key(subject)]
    return "assess_lifecycle", assess(subject)


# --------------------------------------------------------------------------
# Recording
# --------------------------------------------------------------------------


class RecordingClient:
    """Wraps a source client; every call in `methods` is saved with its answer or error."""

    def __init__(
        self, target: Any, methods: Sequence[str], calls: list[dict[str, Any]],
        now: Callable[[], str],
    ) -> None:
        self._target = target
        self._methods = set(methods)
        self._calls = calls
        self._now = now

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._target, name)
        if name not in self._methods:
            return attribute

        def call(*args: Any, **kwargs: Any) -> Any:
            entry: dict[str, Any] = {"call": name, "args": _plain(list(args)), "kwargs": _plain(kwargs)}
            try:
                answer = attribute(*args, **kwargs)
            except _CLIENT_ERRORS as exc:
                entry.update(error=_error(exc), retrieved_at=self._now())
                self._calls.append(entry)
                raise
            entry.update(answer=_kept(_plain(answer), _SAVED_FIELDS[name]), retrieved_at=self._now())
            self._calls.append(entry)
            return answer

        return call


class RecordingModel:
    """Wraps the model client; each distinct prompt's answer or error is saved once."""

    def __init__(self, target: Any, answers: list[dict[str, Any]], now: Callable[[], str]) -> None:
        self._target = target
        self._answers = answers
        self._now = now
        self.model = getattr(target, "model", None)

    def complete_json(
        self, messages: Any, *, schema: Any, schema_name: str, max_tokens: int = 1200
    ) -> Any:
        key = model_key(schema_name, messages)
        entry: dict[str, Any] = {"schema_name": schema_name, "key": key}
        try:
            answer = self._target.complete_json(
                messages, schema=schema, schema_name=schema_name, max_tokens=max_tokens
            )
        except ModelClientError as exc:
            entry.update(error=_error(exc), retrieved_at=self._now())
            self._remember(entry)
            raise
        entry.update(answer=_plain(answer), retrieved_at=self._now())
        self._remember(entry)
        return answer

    def _remember(self, entry: dict[str, Any]) -> None:
        if all(saved["key"] != entry["key"] for saved in self._answers):
            self._answers.append(entry)


def record_part(
    choice: PartChoice,
    *,
    digikey: Any | None,
    nexar: Any | None,
    model: Any | None,
    lifecycle: Outcome[Any],
    lifecycle_source: str,
    nexar_health: str | None = None,
    model_health: str | None = None,
    now: Callable[[], str] = now_iso,
) -> dict[str, Any]:
    """Run the finder live for one part under every scenario and keep what it read.

    ``nexar_health`` and ``model_health`` say why a client is absent (an issue
    code); they are written into the recording's health with the part.
    """
    digikey_calls: list[dict[str, Any]] = []
    nexar_calls: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    recording_model = RecordingModel(model, answers, now) if model is not None else None
    # Stand-ins with the clients' methods, so typed as the clients they wrap.
    recording_digikey: Any = (
        RecordingClient(digikey, DIGIKEY_CALLS, digikey_calls, now) if digikey is not None else None
    )
    recording_nexar: Any = (
        RecordingClient(nexar, NEXAR_CALLS, nexar_calls, now) if nexar is not None else None
    )
    cache = W4Cache(":memory:")
    try:
        sources = Sources(cache=cache, digikey=recording_digikey, nexar=recording_nexar)
        for requirements in SCENARIOS.values():
            invoke_alternative_finder(
                finder_request(choice.subject, lifecycle, requirements),
                sources=sources,
                model=recording_model,
                cache=cache,
            )
        if digikey is not None:
            _run_oracle(choice, lifecycle, sources, oracle_for(choice.subject, lifecycle, digikey_calls))
    finally:
        cache.close()

    reachable = (
        None if not answers else any("answer" in answer for answer in answers)
    )
    return {
        "subject": dict(choice.subject),
        "recorded_at": now(),
        "lifecycle": {"source": lifecycle_source, "outcome": lifecycle},
        "health": {
            "digikey": "configured" if digikey is not None else "w4_live_calls_disabled",
            "nexar": "configured" if nexar is not None else (nexar_health or "w4_nexar_disabled"),
            "model": getattr(model, "model", None) if model is not None else (model_health or "w4_model_unavailable"),
            "model_reachable": reachable,
        },
        "calls": {"digikey": digikey_calls, "nexar": nexar_calls},
        "model": answers,
    }


def oracle_for(
    subject: Mapping[str, Any], lifecycle: Outcome[Any], digikey_calls: Sequence[Mapping[str, Any]]
) -> OracleModel:
    """The oracle for one part, from its recorded ProductDetails and lifecycle evidence."""
    details = next(
        (
            call["answer"] for call in digikey_calls
            if call["call"] == "product_details" and call["args"][:1] == [subject["value"]]
            and "answer" in call
        ),
        None,
    )
    return OracleModel(
        original=str(subject["value"]),
        published=published_values(details),
        evidence=list(lifecycle.get("evidence") or []),
    )


def _run_oracle(
    choice: PartChoice, lifecycle: Outcome[Any], sources: Sources, oracle: OracleModel
) -> None:
    for requirements in SCENARIOS.values():
        invoke_alternative_finder(
            finder_request(choice.subject, lifecycle, requirements),
            sources=sources,
            model=oracle,
            cache=sources.cache,
        )


# --------------------------------------------------------------------------
# The folder, and replay
# --------------------------------------------------------------------------


def part_file_name(subject: Mapping[str, Any]) -> str:
    """A file name per part that survives `/`, `#` and `,` in an MPN."""
    slug = re.sub(r"[^A-Za-z0-9.-]+", "_", str(subject["value"])).strip("_")
    return f"{slug}.json"


def dumps(value: Any, indent: str = "") -> str:
    """Indented JSON with each flat object on one line.

    A category lists thousands of filter values; one line each keeps the file
    readable and its diffs small at about two thirds of the fully indented size.
    """
    if isinstance(value, dict) and value and not all(_flat(item) for item in value.values()):
        inner = indent + " "
        body = ",\n".join(
            f"{inner}{json.dumps(key, ensure_ascii=False)}: {dumps(item, inner)}"
            for key, item in value.items()
        )
        return "{\n" + body + "\n" + indent + "}"
    if isinstance(value, list) and value and not all(_flat(item) for item in value):
        inner = indent + " "
        return "[\n" + ",\n".join(inner + dumps(item, inner) for item in value) + "\n" + indent + "]"
    return json.dumps(value, ensure_ascii=False)


def _flat(value: Any) -> bool:
    return not isinstance(value, (dict, list)) or not value


GZ = ".gz"


def read_json(path: Path) -> Any:
    """A fixture, gzipped or plain; a `.json` name also finds its `.json.gz` and back."""
    path = Path(path)
    if not path.exists():
        twin = path.with_name(path.name[: -len(GZ)]) if path.name.endswith(GZ) else path.with_name(path.name + GZ)
        if twin.exists():
            path = twin
    if path.name.endswith(GZ):
        return json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    """Write a fixture, gzipped when the name ends in `.gz`.

    The gzip header carries no time or file name, so writing the same value twice
    gives the same bytes and git sees no change.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (dumps(value) + "\n").encode("utf-8")
    if path.name.endswith(GZ):
        with path.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as packed:
            packed.write(text)
    else:
        path.write_bytes(text)


class FinderRecording:
    """The recorded set in one folder."""

    def __init__(self, folder: Path = DATA) -> None:
        self.folder = Path(folder)

    def has_part(self, subject: Mapping[str, Any]) -> bool:
        return self._part_path(subject).exists()

    def save_part(self, part: Mapping[str, Any]) -> None:
        """Write one part, moving each category's filter options to its shared file."""
        saved = json.loads(json.dumps(part))
        for call in saved["calls"]["digikey"]:
            if call["call"] == "category_filter_options" and "answer" in call:
                name = f"categories/{call['kwargs'].get('category_id')}.json{GZ}"
                self._write(name, call.pop("answer"))
                call["answer_file"] = name
        plain = self.folder / "parts" / part_file_name(part["subject"])
        if plain.exists():
            plain.unlink()  # replaced by its gzipped form
        self._write(f"parts/{part_file_name(part['subject'])}{GZ}", saved)

    def part(self, subject: Mapping[str, Any]) -> dict[str, Any]:
        path = self._part_path(subject)
        if not path.exists():
            raise NotRecorded(f"{subject.get('value')} is not in the recording.")
        return read_json(path)

    def lifecycle(self, subject: Mapping[str, Any]) -> tuple[str, Outcome[Any]]:
        entry = self.part(subject)["lifecycle"]
        return entry["source"], entry["outcome"]

    def replay_digikey(self, subject: Mapping[str, Any]) -> "ReplayClient":
        return ReplayClient(self.part(subject)["calls"]["digikey"], self.folder)

    def replay_nexar(self, subject: Mapping[str, Any]) -> "ReplayClient | None":
        """``None`` when Nexar was not asked at recording time, as in production."""
        part = self.part(subject)
        if part["health"]["nexar"] != "configured":
            return None
        return ReplayClient(part["calls"]["nexar"], self.folder)

    def replay_model(self, subject: Mapping[str, Any]) -> "ReplayModel | None":
        part = self.part(subject)
        if part["health"]["model_reachable"] is None:
            return None
        return ReplayModel(part["model"], part["health"]["model"])

    def oracle(self, subject: Mapping[str, Any]) -> OracleModel:
        """The oracle for one recorded part."""
        part = self.part(subject)
        return oracle_for(subject, part["lifecycle"]["outcome"], part["calls"]["digikey"])

    def add_oracle_calls(
        self, choice: PartChoice, *, digikey: Any, now: Callable[[], str] = now_iso
    ) -> int:
        """Record the DigiKey calls the oracle leads to for a part already recorded.

        Recorded answers are served first; only a call the recording lacks goes to
        ``digikey``. Returns how many calls were added.
        """
        part = self.part(choice.subject)
        added: list[dict[str, Any]] = []
        live = RecordingClient(digikey, DIGIKEY_CALLS, added, now)
        _, lifecycle = self.lifecycle(choice.subject)
        cache = W4Cache(":memory:")
        try:
            sources = Sources(
                cache=cache,
                digikey=_TopUpClient(self.replay_digikey(choice.subject), live),  # type: ignore[arg-type]
                nexar=self.replay_nexar(choice.subject),  # type: ignore[arg-type]
            )
            _run_oracle(choice, lifecycle, sources, self.oracle(choice.subject))
        finally:
            cache.close()
        if added:
            part["calls"]["digikey"].extend(added)
            self.save_part(part)
        return len(added)

    def size_bytes(self) -> int:
        return sum(
            path.stat().st_size for path in self.folder.rglob("*")
            if path.name.endswith((".json", ".json" + GZ))
        )

    def _part_path(self, subject: Mapping[str, Any]) -> Path:
        """The part's file: gzipped, or a plain one left from before."""
        packed = self.folder / "parts" / (part_file_name(subject) + GZ)
        plain = self.folder / "parts" / part_file_name(subject)
        return plain if plain.exists() and not packed.exists() else packed

    def _write(self, name: str, value: Any) -> None:
        write_json(self.folder / name, value)


class BudgetSpent(RuntimeError):
    """A run reached its DigiKey call budget."""


# Answers that say "not now" rather than anything about the part. A part holding one
# would replay a passing quota problem as a source failure, so it is never saved.
TRANSIENT_ERRORS = {"digikey_rate_limited", "nexar_quota_exceeded"}


def transient_errors(calls: Sequence[Mapping[str, Any]]) -> list[str]:
    """The quota or rate-limit errors among recorded calls."""
    return [
        call["error"]["code"] for call in calls
        if (call.get("error") or {}).get("code") in TRANSIENT_ERRORS
    ]


class CallBudget:
    """Counts the DigiKey calls a recording run makes, and stops the run at a limit.

    A run checks ``can_start`` before each part, with a reserve for what one part
    usually costs, so it stops between parts. A part that still runs past the limit
    raises ``BudgetSpent`` at the call that would exceed it; that part is not saved
    and is recorded again on the next run.
    """

    def __init__(self, limit: int | None) -> None:
        self.limit = limit
        self.used = 0

    def wrap(self, client: Any) -> "_Budgeted":
        return _Budgeted(client, self)

    def can_start(self, reserve: int) -> bool:
        return self.limit is None or self.used + reserve <= self.limit

    def spend(self, name: str) -> None:
        if self.limit is not None and self.used >= self.limit:
            raise BudgetSpent(f"DigiKey budget of {self.limit} calls spent before {name}.")
        self.used += 1


class _Budgeted:
    def __init__(self, target: Any, budget: CallBudget) -> None:
        self._target = target
        self._budget = budget

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._target, name)
        if name not in DIGIKEY_CALLS:
            return attribute

        def call(*args: Any, **kwargs: Any) -> Any:
            self._budget.spend(name)
            return attribute(*args, **kwargs)

        return call


class ReplayClient:
    """Stands in for a source client: recorded answers, recorded errors, or a gap."""

    def __init__(self, calls: Sequence[Mapping[str, Any]], folder: Path) -> None:
        self._calls = {
            _call_key(call["call"], call["args"], call["kwargs"]): call for call in calls
        }
        self._folder = folder

    def __getattr__(self, name: str) -> Any:
        if name not in DIGIKEY_CALLS + NEXAR_CALLS:
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> Any:
            entry = self._calls.get(_call_key(name, args, kwargs))
            if entry is None:
                raise NotRecorded(f"No recorded {name} answer for {list(args)} {kwargs}.")
            if "error" in entry:
                _raise(entry["error"])
            if "answer_file" in entry:
                return read_json(self._folder / entry["answer_file"])
            return entry["answer"]

        return call


class _TopUpClient:
    """The recorded answer where there is one, otherwise a live call that is recorded."""

    def __init__(self, replay: ReplayClient, live: RecordingClient) -> None:
        self._replay = replay
        self._live = live

    def __getattr__(self, name: str) -> Any:
        recorded = getattr(self._replay, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return recorded(*args, **kwargs)
            except NotRecorded:
                return getattr(self._live, name)(*args, **kwargs)

        return call


class ReplayModel:
    """Stands in for the model client with the recorded answers, keyed by prompt."""

    def __init__(self, answers: Sequence[Mapping[str, Any]], model: str | None) -> None:
        self._answers = {answer["key"]: answer for answer in answers}
        self.model = model

    def complete_json(
        self, messages: Any, *, schema: Any, schema_name: str, max_tokens: int = 1200
    ) -> Any:
        entry = self._answers.get(model_key(schema_name, messages))
        if entry is None:
            raise NotRecorded(f"No recorded {schema_name} answer for this prompt.")
        if "error" in entry:
            _raise(entry["error"])
        return entry["answer"]
