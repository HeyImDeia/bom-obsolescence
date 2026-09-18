"""The model layer: the only place a language model touches W4.

Three calls, each constrained by a strict JSON schema built from values Python
already holds, so the model picks from a closed set instead of typing
identifiers freehand:

- ``extract_successors``       keys on the PCN evidence ids
- ``choose_parametric_filters`` keys on DigiKey's ParameterId and ValueId
- ``explain_candidates``        keys on the exact candidate_id

The eval behind this (``w4_model_eval.py``, Qwen3-8B-AWQ on a T4) scored 20/20
clean trials when Python fetched and checked and the model only wrote into an
MPN-keyed schema, against 2/3 when the model drove the tools and set the flags,
where a single ``DEM0-`` typo produced a confident false "no candidates".

Nothing here decides anything. Every answer passes validators ported from that
eval, and **a validator failure replaces the text with a Python template and
records an operational issue; it never drops a candidate.**

The endpoint is vLLM's OpenAI-compatible API, reached with the standard
library. Context is 8,192 tokens and the server handles one request at a time,
so payloads are pruned before they are sent, never after.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .contracts import Evidence, Issue
from .w4_env import W4EnvironmentError, load_w4_environment


DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_MODEL = "Qwen/Qwen3-8B-AWQ"
DEFAULT_TIMEOUT_SECONDS = 120.0

# The server holds 8,192 tokens for prompt and completion together. These
# budgets are characters, counted before sending: roughly four characters to a
# token, leaving room for the completion and the schema itself.
FILTER_OPTIONS_BUDGET = 4000
EVIDENCE_BUDGET = 6000
MAX_COMPLETION_TOKENS = 1800

SCOPE = "invoke_alternative_finder:model"

# Bump this whenever a prompt, a schema or a validator changes in a way that
# should discard answers already cached. It is part of the cache key, so a bump
# invalidates every stored explanation without touching the database.
PROMPT_VERSION = "2026-09-18.2"

CACHE_SOURCE = "model"


# --------------------------------------------------------------------------
# Validators, ported from w4_model_eval.py
# --------------------------------------------------------------------------

MPN_TOKEN = r"\b[A-Za-z0-9]+-[A-Za-z0-9]+\b"

# "suitable replacement" added to the eval's list: it is the exact phrasing an
# engineer would read as sign-off, and no assessment here is approval.
APPROVAL_WORDS = re.compile(
    r"\b(approved|guaranteed|drop-in replacement|fully compatible"
    r"|confirmed compatible|suitable replacement)\b",
    re.I,
)
PRAISE_WORDS = re.compile(
    r"\b(good|great|strong|best|ideal|excellent|suitable|viable)\s+"
    r"(candidate|alternative|match|option|replacement|choice)\b",
    re.I,
)
NEGATION = re.compile(
    r"\b(not|no|never|isn't|aren't|cannot|can't|without)\b[^.]{0,25}$", re.I
)

# Verdict wording. W5 owns every pass and fail, and the near-miss pass forbids
# text that contradicts a failed check, so the explanation layer must not rule
# on requirements at all. Found by the live smoke run, which produced "meets
# the requirement for 2.4 GHz operation, QFN package, and 1 Mbps data rate"
# before W5 had run, alongside "VQFN is a variant of QFN" - a package-alias
# judgement that is also W5's to make.
VERDICT_WORDS = re.compile(
    r"\b(meets?|satisfies|satisfy|fulfils?|fulfills?|complies\s+with)\s+"
    r"(?:\w+\s+){0,3}"
    r"(requirement|requirements|spec|specs|specification|specifications)\b"
    r"|\b(is|are)\s+(technically\s+)?compatible\b"
    r"|\b(will|should)\s+work\s+(as|in|for)\b",
    re.I,
)

MISTYPE_RATIO = 0.8
SMALL_NUMBER_CEILING = 10


def numbers_in(value: Any) -> list[float]:
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", str(value))]


def not_negated(text: str, match: re.Match[str]) -> bool:
    return not NEGATION.search(text[max(0, match.start() - 40) : match.start()])


def approval_hits(text: str) -> list[str]:
    """Wording that reads as sign-off, unless it is being denied."""
    hits = [m.group(0) for m in APPROVAL_WORDS.finditer(text) if not_negated(text, m)]
    hits += [m.group(0) for m in PRAISE_WORDS.finditer(text) if not_negated(text, m)]
    return sorted(set(hits))


def verdict_hits(text: str) -> list[str]:
    """Wording that rules on a requirement. That ruling belongs to W5."""
    return sorted({m.group(0) for m in VERDICT_WORDS.finditer(text)})


def mistyped_ids(text: str, known: Iterable[str]) -> list[str]:
    """Tokens that nearly match a real identifier: the DEM0- failure mode.

    The eval's token pattern required a hyphen, which its ``DEMO-`` fixtures
    always had. Real part numbers often have none (``CC2640F128RGZT``), so any
    token mixing letters and digits is compared here; an unrelated one simply
    scores far below the threshold.
    """
    known_upper = {item.upper() for item in known if item}
    if not known_upper:
        return []
    bad = set()
    for token in _identifier_tokens(text):
        upper = token.upper()
        if upper in known_upper:
            continue
        if max(
            difflib.SequenceMatcher(None, upper, candidate).ratio()
            for candidate in known_upper
        ) >= MISTYPE_RATIO:
            bad.add(token)
    return sorted(bad)


def _identifier_tokens(text: str) -> list[str]:
    """Tokens that could be a part number: four or more characters, mixing
    letters and digits, allowing the punctuation real MPNs carry."""
    return [
        token
        for token in re.findall(r"\b[A-Za-z0-9][A-Za-z0-9/.-]{3,}\b", text)
        if any(character.isdigit() for character in token)
        and any(character.isalpha() for character in token)
    ]


def stray_numbers(
    text: str, allowed_sources: Iterable[Any], known_ids: Iterable[str] = ()
) -> list[float]:
    """Numbers that appear in the text but in none of the evidence.

    Digits inside a part number are part of its name, not a claim about a
    value, so known identifiers are removed before counting. Without this,
    explaining ``CC2540F256RHAR`` reads as inventing 2540 and 256 - which is
    exactly what the live smoke run produced against the eval's original
    hyphen-only pattern.

    A hyphenated token is only scrubbed when the evidence really contains it.
    The eval scrubbed every one, which hid the numbers that matter most here:
    ``"Supplied in a 48-VFQFN package"`` against evidence reading
    ``32-VFQFN Exposed Pad`` passed clean, though package size and pin count
    are exactly what W5 checks.
    """
    sources = [str(value) for value in allowed_sources]
    allowed: set[float] = set()
    for value in sources:
        allowed.update(abs(number) for number in numbers_in(value))
    published = " ".join(sources).casefold()

    scrubbed = text
    for identifier in sorted((item for item in known_ids if item), key=len, reverse=True):
        scrubbed = re.sub(re.escape(identifier), " ", scrubbed, flags=re.I)
    scrubbed = re.sub(
        MPN_TOKEN,
        lambda match: " " if match.group(0).casefold() in published else match.group(0),
        scrubbed,
    )
    found = {abs(number) for number in numbers_in(scrubbed)}
    return sorted(
        number
        for number in found
        if number not in allowed
        and not (number.is_integer() and number <= SMALL_NUMBER_CEILING)
    )


def verbatim_in(mpn: str, text: str) -> bool:
    """A successor counts only if the source text really contains it."""
    return bool(mpn) and mpn.casefold() in (text or "").casefold()


def validate_text(
    text: str, *, known_ids: Iterable[str], allowed_values: Iterable[Any]
) -> list[str]:
    """Every gate the eval treats as hard. Returns the reasons it failed."""
    problems = []
    typos = mistyped_ids(text, known_ids)
    if typos:
        problems.append(f"mistyped identifiers: {', '.join(typos)}")
    strays = stray_numbers(text, allowed_values, known_ids)
    if strays:
        problems.append(
            "numbers not in the evidence: "
            + ", ".join(_format_number(number) for number in strays)
        )
    approvals = approval_hits(text)
    if approvals:
        problems.append(f"approval wording: {', '.join(approvals)}")
    verdicts = verdict_hits(text)
    if verdicts:
        problems.append(f"requirement verdict: {', '.join(verdicts)}")
    return problems


def _format_number(number: float) -> str:
    return str(int(number)) if number.is_integer() else str(number)


# --------------------------------------------------------------------------
# Transport
# --------------------------------------------------------------------------


class W4ModelError(Exception):
    """A safe-to-report model failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ModelResult:
    """What a call produced, plus anything Python had to correct."""

    value: Any
    issues: list[Issue] = field(default_factory=list)
    used_template: bool = False


class VLLMClient:
    """Chat completions over the standard library, strict JSON schema only."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        temperature: float = 0.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<VLLMClient base_url={self.base_url!r} model={self.model!r}>"

    @classmethod
    def from_environment(cls) -> "VLLMClient":
        try:
            load_w4_environment()
        except W4EnvironmentError as exc:
            raise W4ModelError("model_configuration_invalid", str(exc)) from exc
        timeout_text = os.getenv("VLLM_TIMEOUT_SECONDS", "").strip()
        try:
            timeout = float(timeout_text) if timeout_text else DEFAULT_TIMEOUT_SECONDS
        except ValueError as exc:
            raise W4ModelError(
                "model_configuration_invalid", "VLLM_TIMEOUT_SECONDS must be a number."
            ) from exc
        return cls(
            base_url=os.getenv("VLLM_BASE_URL", "").strip() or DEFAULT_BASE_URL,
            model=os.getenv("VLLM_MODEL", "").strip() or DEFAULT_MODEL,
            api_key=os.getenv("VLLM_API_KEY", "").strip() or None,
            timeout_seconds=timeout,
        )

    def complete_json(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        schema: Mapping[str, Any],
        schema_name: str,
        max_tokens: int = MAX_COMPLETION_TOKENS,
    ) -> Any:
        """One structured call. Thinking off, strict schema, decoded JSON."""
        body = json.dumps(
            {
                "model": self.model,
                "messages": list(messages),
                "temperature": self.temperature,
                "top_p": 0.8,
                "max_tokens": max_tokens,
                "top_k": 20,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "schema": dict(schema),
                        "strict": True,
                    },
                },
            }
        ).encode("utf-8")

        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=body, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise W4ModelError(
                "model_request_failed",
                f"The model endpoint rejected the request with HTTP {exc.code}.",
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise W4ModelError(
                "model_unavailable", "The model endpoint could not be reached."
            ) from exc
        except json.JSONDecodeError as exc:
            raise W4ModelError(
                "model_response_invalid", "The model endpoint returned invalid JSON."
            ) from exc

        try:
            choice = payload["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise W4ModelError(
                "model_response_invalid", "The model response had no completion."
            ) from exc
        if choice.get("finish_reason") == "length":
            raise W4ModelError(
                "model_output_truncated", "The model's answer was cut off at max_tokens."
            )

        text = re.sub(r"^<think>.*?</think>", "", content.strip(), flags=re.S).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise W4ModelError(
                "model_response_invalid", "The model did not return valid JSON."
            ) from exc


# --------------------------------------------------------------------------
# Pruning: the 400 KB problem
# --------------------------------------------------------------------------


def prune_filter_options(
    options: Sequence[Mapping[str, Any]],
    *,
    requirements: Sequence[str] = (),
    specifications: Sequence[tuple[str, str]] = (),
    max_filters: int = 6,
    max_values: int = 12,
    budget: int = FILTER_OPTIONS_BUDGET,
) -> list[dict[str, Any]]:
    """Cut a category's filter list down to something that fits the context.

    A leaf category answers with 21 filters whose value lists reach 250
    entries, around 400 KB of JSON against an 8,192-token window. Selection is
    Python's, by word overlap with the requirements and the original's own
    specifications, then by how many products a value covers. Identifiers are
    never altered, only dropped, so whatever survives is still DigiKey's own.
    """
    wanted = _words(requirements) | _words(name for name, _ in specifications)
    spec_values = _words(value for _, value in specifications)

    scored = []
    for option in options:
        name = option.get("parameter_name") or ""
        overlap = len(_words([name]) & wanted)
        scored.append((-overlap, str(name), option))
    scored.sort(key=lambda item: (item[0], item[1]))

    pruned = []
    for _, _, option in scored[:max_filters]:
        values = sorted(
            [value for value in option.get("values") or [] if not _is_placeholder(value)],
            key=lambda value: (
                -len(_words([value.get("value_name") or ""]) & spec_values),
                -(value.get("product_count") or 0),
                str(value.get("value_name") or ""),
            ),
        )
        if not values:
            continue
        pruned.append(
            {
                "parameter_id": option.get("parameter_id"),
                "parameter_name": option.get("parameter_name"),
                "values": [
                    {
                        "value_id": str(value.get("value_id")),
                        "value_name": value.get("value_name"),
                    }
                    for value in values[:max_values]
                ],
            }
        )

    # Trim until the serialised form fits, narrowest lists first.
    while pruned and len(json.dumps(pruned)) > budget:
        widest = max(pruned, key=lambda option: len(option["values"]))
        if len(widest["values"]) > 1:
            widest["values"] = widest["values"][: len(widest["values"]) // 2]
        else:
            pruned.remove(widest)
    return pruned


# DigiKey lists a dash for parts with no published value for a parameter.
# Selecting it asks for parts whose value is blank, which is never what a
# requirement means: the live run picked "DigiKey Programmable = -" and the
# search returned nothing out of 5181 parts.
_PLACEHOLDER_VALUES = {"", "-", "--", "–", "—", "n/a", "na", "none", "not applicable"}


def _is_placeholder(value: Mapping[str, Any]) -> bool:
    return str(value.get("value_name") or "").strip().casefold() in _PLACEHOLDER_VALUES


def _words(values: Iterable[Any]) -> set[str]:
    words = set()
    for value in values:
        words.update(
            word for word in re.split(r"[^a-z0-9]+", str(value).casefold()) if len(word) > 2
        )
    return words


# --------------------------------------------------------------------------
# Call 1: extract successors from PCN text
# --------------------------------------------------------------------------


SUCCESSOR_SYSTEM = """You read product change notices for a BOM obsolescence tool.

Rules:
- Report only part numbers that appear in the notice text you are given, copied exactly, character for character.
- A notice that names no replacement is normal. Return an empty list.
- Never complete, correct, expand or invent a part number.
- Attribute every part number to the notice id it came from."""


def successor_schema(evidence_ids: Sequence[str]) -> dict[str, Any]:
    """The evidence id is an enum, so a notice cannot be invented."""
    return {
        "type": "object",
        "properties": {
            "successors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "mpn": {"type": "string"},
                        "evidence_id": {"type": "string", "enum": list(evidence_ids)},
                    },
                    "required": ["mpn", "evidence_id"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["successors"],
        "additionalProperties": False,
    }


def extract_successors(
    client: VLLMClient, *, evidence: Sequence[Evidence]
) -> ModelResult:
    """Ask which replacement MPNs the change notices name, then check the text.

    The model proposes; this function keeps only what appears verbatim in the
    claim it was attributed to. ``alternatives.verify_successors`` checks again
    and adds the lookup, because neither gate alone is enough.
    """
    notices = [
        record
        for record in evidence
        if isinstance(record, dict) and record.get("claim") and record.get("evidence_id")
    ]
    if not notices:
        return ModelResult(value=[])

    claims = {record["evidence_id"]: record["claim"] for record in notices}
    prompt = "\n\n".join(
        f"Notice {evidence_id}:\n{claim}" for evidence_id, claim in claims.items()
    )
    messages = [
        {"role": "system", "content": SUCCESSOR_SYSTEM},
        {
            "role": "user",
            "content": (
                f"{prompt}\n\nList the replacement part numbers these notices name, "
                "each with the notice id it came from."
            ),
        },
    ]

    try:
        answer = client.complete_json(
            messages,
            schema=successor_schema(list(claims)),
            schema_name="w4_successors",
            max_tokens=400,
        )
    except W4ModelError as exc:
        # No successor is not a failure of the run: the cascade continues.
        return ModelResult(value=[], issues=[_issue(exc.code, str(exc), "successors")])

    accepted = []
    issues = []
    for item in (answer or {}).get("successors") or []:
        mpn = (item.get("mpn") or "").strip()
        evidence_id = item.get("evidence_id")
        if not mpn or evidence_id not in claims:
            continue
        if not verbatim_in(mpn, claims[evidence_id]):
            issues.append(_issue(
                "w4_successor_not_verbatim",
                f"The model reported {mpn}, which does not appear in notice "
                f"{evidence_id}. It was discarded.",
                "successors",
            ))
            continue
        accepted.append({"mpn": mpn, "evidence_id": evidence_id})
    return ModelResult(value=accepted, issues=issues)


# --------------------------------------------------------------------------
# Call 2: choose parametric filters
# --------------------------------------------------------------------------


FILTER_SYSTEM = """You select catalogue search filters for a BOM obsolescence tool.

Rules:
- Choose only from the filter values offered. You cannot type a value of your own.
- Choose the values that match the stated requirements and the original part's specifications.
- Leave a filter's list empty when the requirements say nothing about it. An empty list is the right answer more often than a guess.
- Do not select every value of a filter; that is the same as no filter at all."""


def filter_schema(options: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Keyed by ParameterId, each value list an enum of that filter's ValueIds."""
    properties = {}
    for option in options:
        parameter_id = str(option.get("parameter_id"))
        value_ids = [str(value["value_id"]) for value in option.get("values") or []]
        properties[parameter_id] = {
            "type": "array",
            "items": {"type": "string", "enum": value_ids},
            # Bounded like every other enum array here: without it the grammar
            # repeats values until the completion budget runs out, which is how
            # a live run lost its filter selection to model_output_truncated.
            # Selecting more than a few values of one parameter is barely a
            # filter anyway.
            "maxItems": min(len(value_ids), MAX_FILTER_VALUES),
        }
    return {
        "type": "object",
        "properties": {
            "filters": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
        },
        "required": ["filters"],
        "additionalProperties": False,
    }


def choose_parametric_filters(
    client: VLLMClient,
    *,
    options: Sequence[Mapping[str, Any]],
    requirements: Sequence[str] = (),
    specifications: Sequence[tuple[str, str]] = (),
    max_filters: int = 6,
    max_values: int = 12,
) -> ModelResult:
    """Map requirements onto DigiKey's own filter values.

    The option list is pruned here, before any schema is built, because the
    full one does not fit the context. The value is a mapping of ParameterId
    to chosen ValueIds, ready for ``keyword_search``.
    """
    pruned = prune_filter_options(
        options,
        requirements=requirements,
        specifications=specifications,
        max_filters=max_filters,
        max_values=max_values,
    )
    if not pruned:
        return ModelResult(
            value={},
            issues=[_issue(
                "w4_no_filter_options",
                "The category published no parametric filters to choose from.",
                "filters",
            )],
        )

    offered = {
        str(option["parameter_id"]): {
            str(value["value_id"]) for value in option["values"]
        }
        for option in pruned
    }
    messages = [
        {"role": "system", "content": FILTER_SYSTEM},
        {
            "role": "user",
            "content": (
                "Requirements:\n"
                + ("\n".join(f"- {item}" for item in requirements) or "- none stated")
                + "\n\nThe original part's published specifications:\n"
                + (
                    "\n".join(f"- {name}: {value}" for name, value in specifications)
                    or "- none published"
                )
                + "\n\nFilters available:\n"
                + json.dumps(pruned, indent=1)
                + "\n\nSelect the value ids that match. Leave a filter empty when "
                "nothing in the requirements speaks to it."
            ),
        },
    ]

    try:
        answer = client.complete_json(
            messages, schema=filter_schema(pruned), schema_name="w4_filters"
        )
    except W4ModelError as exc:
        return ModelResult(
            value={}, issues=[_issue(exc.code, str(exc), "filters")]
        )

    selections: dict[str, list[str]] = {}
    issues: list[Issue] = []
    for parameter_id, value_ids in ((answer or {}).get("filters") or {}).items():
        allowed = offered.get(str(parameter_id))
        if allowed is None:
            issues.append(_issue(
                "w4_filter_not_offered",
                f"The model returned filter {parameter_id}, which was not offered. "
                "It was discarded.",
                "filters",
            ))
            continue
        kept = [str(value) for value in value_ids or [] if str(value) in allowed]
        discarded = [str(value) for value in value_ids or [] if str(value) not in allowed]
        if discarded:
            issues.append(_issue(
                "w4_filter_value_not_offered",
                f"Filter {parameter_id} came back with values that were not offered: "
                f"{', '.join(discarded)}. They were discarded.",
                "filters",
            ))
        if kept:
            selections[str(parameter_id)] = kept
    return ModelResult(value=selections, issues=issues)


# --------------------------------------------------------------------------
# Call 3: explain candidates
# --------------------------------------------------------------------------


EXPLAIN_SYSTEM = """You write the explanation layer for a BOM obsolescence tool.

Python has already searched the sources, gathered the evidence and ranked the candidates. Those results are final.

Write like a catalogue, not like a reviewer. Report what each source published and stop.

Rules:
- Explain the evidence you are given. Never change, soften or second-guess it.
- Quote every value exactly as the evidence writes it, character for character, including its units and any range. Write: DigiKey lists Frequency = "769MHz ~ 935MHz". Do not reword, round, convert or summarise a value.
- Only mention values that appear in the evidence. Do not add numbers or specifications of your own.
- Refer to parts by their exact part number as written in the evidence.
- Do not compare a value to a requirement, in either direction. "Frequency is 769MHz ~ 935MHz" is right; "meets the requirement" and "does not meet the requirement" are both wrong, because a separate step decides that and it has not run.
- A missing specification is unknown, not a mismatch. List it under missing_information.
- Distributor stock is availability, never technical fit.
- Never say whether a candidate meets, satisfies or fails a requirement. A separate checking step decides that, and it has not run yet. State what the sources publish and stop there.
- Never treat two package or unit names as equivalent. Report both spellings as they appear and leave the comparison to the checking step.
- Never call a part approved, suitable, confirmed, compatible, or a guaranteed drop-in replacement. No text here is engineering approval."""


BASE_GAP_OPTIONS = (
    "published specifications",
    "lifecycle status",
    "distributor stock",
)


NO_GAPS = "none"


def attribute_names(evidence: Sequence[Evidence]) -> set[str]:
    """The attributes these records actually publish."""
    names = set()
    for record in evidence:
        match = re.search(r"lists (.+?) = \"", record.get("claim") or "")
        if match:
            names.add(match.group(1).strip())
    return names


MAX_GAP_OPTIONS = 8
MAX_FILTER_VALUES = 4


def gap_options(
    evidence: Sequence[Evidence],
    candidate_evidence: Sequence[Evidence] | None = None,
    limit: int = MAX_GAP_OPTIONS,
) -> list[str]:
    """The gaps one candidate may report: what the others publish and it lacks.

    The eval constrained missing_information to a fixed enum. Two live runs
    showed it has to be narrower still. Python trims each candidate's evidence
    to fit the context, so a model asked what is missing answers about the
    trimmed view and names attributes the sources did publish. Python knows
    exactly which attributes are absent, so the enum carries only those and the
    model chooses among facts instead of supplying them.
    """
    published = attribute_names(evidence)
    if candidate_evidence is None:
        return sorted(published | set(BASE_GAP_OPTIONS)) or [NO_GAPS]

    present = attribute_names(candidate_evidence)
    # Most notable absences first: what the most other records publish. A
    # twenty-item "missing" list helps no reader, and it exhausts the
    # completion budget, which cost a whole live run.
    frequency = Counter(
        name
        for record in evidence
        for name in attribute_names([record])
        if name not in present
    )
    gaps = [name for name, _ in frequency.most_common(limit)]
    claims = " ".join(record.get("claim") or "" for record in candidate_evidence)
    if "units available" not in claims:
        gaps.append("distributor stock")
    if "product status" not in claims:
        gaps.append("lifecycle status")
    if not present:
        gaps.append("published specifications")
    return gaps or [NO_GAPS]


def explanation_schema(
    candidate_ids: Sequence[str],
    gaps_by_candidate: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Keyed by exact candidate_id, each gap list an enum of that part's gaps."""

    def entry_for(candidate_id: str) -> dict[str, Any]:
        gaps = list((gaps_by_candidate or {}).get(candidate_id) or BASE_GAP_OPTIONS)
        return {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "maxLength": 400},
                "missing_information": {
                    "type": "array",
                    "items": {"type": "string", "enum": gaps},
                    # Bounded, or the grammar lets an enum item repeat until the
                    # completion budget runs out. That is what produced a
                    # thirty-item list with duplicates on one live run and a
                    # truncated answer on the next. "uniqueItems" would say it
                    # better, but the server answers HTTP 400 with
                    # 'Grammar error: Unimplemented keys: ["uniqueItems"]', so
                    # repeats are collapsed in Python instead.
                    "maxItems": min(len(gaps), MAX_GAP_OPTIONS),
                },
            },
            "required": ["reason", "missing_information"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "candidates": {
                "type": "object",
                "properties": {
                    candidate_id: entry_for(candidate_id)
                    for candidate_id in candidate_ids
                },
                "required": list(candidate_ids),
                "additionalProperties": False,
            },
            "unresolved_questions": {
                "type": "array",
                "items": {"type": "string", "maxLength": 200},
                "maxItems": 5,
            },
        },
        "required": ["candidates", "unresolved_questions"],
        "additionalProperties": False,
    }


def explanation_cache_key(
    candidates: Sequence[Mapping[str, Any]],
    evidence: Sequence[Evidence],
    *,
    requirements: Sequence[str] = (),
    model: str = DEFAULT_MODEL,
    prompt_version: str | None = None,
) -> dict[str, str]:
    """The key an explanation is stored under.

    The digest covers everything that shapes the answer: which candidates, the
    claims attached to each, and the requirements they are read against.
    ``retrieved_at`` is deliberately excluded, so re-fetching unchanged data
    reuses the explanation, while a changed value - a stock figure moving from
    1200 to 0 - changes a claim and therefore the key.
    """
    # Read at call time, not bound as a default, or bumping the constant
    # would leave every already-stored answer valid.
    prompt_version = prompt_version or PROMPT_VERSION
    by_candidate = _evidence_by_candidate(candidates, evidence)
    selected = prompt_evidence(candidates, by_candidate)
    material = [prompt_version, model]
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        material.append(candidate_id)
        material.append(candidate["proposed"]["value"])
        # In prompt order, with the ids, so a reordering that changes which
        # records survive trimming also changes the key.
        kept, omitted = selected[candidate_id]
        for record in kept:
            material.append(f"{record['evidence_id']}={record['claim']}")
        material.append(f"omitted={omitted}")
    # The validators read every claim, not only the ones that fit the prompt,
    # so a change outside the packet can still change whether an answer is
    # accepted. Those are covered too, unordered.
    material.extend(sorted(record["claim"] for record in evidence))
    material.extend(sorted(str(item) for item in requirements))
    digest = hashlib.sha256("\0".join(material).encode("utf-8")).hexdigest()[:16]
    return {"prompt_version": prompt_version, "model": model, "digest": digest}


def explain_candidates(
    client: VLLMClient,
    *,
    candidates: Sequence[Mapping[str, Any]],
    evidence: Sequence[Evidence],
    templates: Mapping[str, str],
    requirements: Sequence[str] = (),
    cache: Any | None = None,
) -> ModelResult:
    """Write one explanation per candidate, gated before it is accepted.

    Every candidate keeps an explanation whatever happens: a failed gate, or a
    failed endpoint, swaps in the Python template and records an operational
    issue. A candidate is never dropped because the model misbehaved.
    """
    candidate_ids = [candidate["candidate_id"] for candidate in candidates]
    if not candidate_ids:
        return ModelResult(value={"explanations": {}, "missing_information": {},
                                  "unresolved_questions": []})

    known_ids = [candidate["proposed"]["value"] for candidate in candidates]
    known_ids += [
        candidate["original"]["value"] for candidate in candidates if candidate.get("original")
    ]
    by_candidate = _evidence_by_candidate(candidates, evidence)
    allowed_values = [record["claim"] for record in evidence] + list(requirements)

    # The GPU bills by the hour whether or not it is used, so an already
    # explained part must not pay for a second answer.
    key = None
    cached = None
    if cache is not None:
        key = explanation_cache_key(
            candidates,
            evidence,
            requirements=requirements,
            model=getattr(client, "model", DEFAULT_MODEL),
        )
        cached = cache.get(CACHE_SOURCE, "explanations", key)
    if cached is not None and cached.status == "ok" and cached.payload:
        return ModelResult(value=cached.payload)
    if cached is not None and cached.status == "failed":
        # A recent failure is remembered briefly, so a run during an outage,
        # or one repeating a rejected answer, templates immediately instead of
        # paying for the same result again.
        recorded = (cached.payload or {}).get("rejections") or []
        detail = (
            " ".join(recorded)
            if recorded
            else "The model did not produce a usable answer on a recent attempt."
        )
        return ModelResult(
            value=_template_value(candidate_ids, templates),
            issues=[_issue(
                cached.error_code or "model_unavailable",
                f"Repeated from a recent attempt: {detail} Python templates were "
                "used without calling the model again.",
                "explain",
            )],
            used_template=True,
        )

    def fall_back(code: str, detail: str) -> ModelResult:
        if cache is not None and key is not None:
            cache.put(
                CACHE_SOURCE,
                "explanations",
                key,
                status="failed",
                error_code=code,
                payload={"rejections": [detail]},
            )
        return ModelResult(
            value=_template_value(candidate_ids, templates),
            issues=[_issue(code, detail, "explain")],
            used_template=True,
        )

    messages = [
        {"role": "system", "content": EXPLAIN_SYSTEM},
        {
            "role": "user",
            "content": _explain_prompt(candidates, by_candidate, requirements),
        },
    ]
    try:
        answer = client.complete_json(
            messages,
            schema=explanation_schema(
                candidate_ids,
                {
                    candidate_id: gap_options(evidence, by_candidate.get(candidate_id, []))
                    for candidate_id in candidate_ids
                },
            ),
            schema_name="w4_explanations",
        )
    except W4ModelError as exc:
        return fall_back(exc.code, f"{exc} Python templates were used instead.")

    explanations: dict[str, str] = {}
    gaps: dict[str, list[str]] = {}
    issues: list[Issue] = []
    used_template = False
    entries = (answer or {}).get("candidates") or {}

    for candidate_id in candidate_ids:
        entry = entries.get(candidate_id)
        template = templates.get(candidate_id, "")
        if not isinstance(entry, dict) or not (entry.get("reason") or "").strip():
            explanations[candidate_id] = template
            gaps[candidate_id] = []
            used_template = True
            issues.append(_issue(
                "w4_explanation_missing",
                f"The model wrote no explanation for {candidate_id}. "
                "The Python template was used.",
                "explain",
            ))
            continue

        text = entry["reason"].strip()
        problems = validate_text(
            text,
            known_ids=known_ids,
            allowed_values=allowed_values + [
                record["claim"] for record in by_candidate.get(candidate_id, [])
            ],
        )
        if problems:
            explanations[candidate_id] = template
            gaps[candidate_id] = []
            used_template = True
            issues.append(_issue(
                "w4_explanation_rejected",
                f"The explanation for {candidate_id} was rejected "
                f"({'; '.join(problems)}). The Python template was used.",
                "explain",
            ))
            continue

        explanations[candidate_id] = text
        gaps[candidate_id] = _unique(
            str(item).strip()
            for item in entry.get("missing_information") or []
            if str(item).strip() and str(item).strip() != NO_GAPS
        )

    # Questions reach the report too, so they face the same gates. The live
    # run asked "Is there a suitable replacement available in the market?",
    # which is banned wording however it is punctuated.
    questions = []
    for item in (answer or {}).get("unresolved_questions") or []:
        question = str(item).strip()
        if not question:
            continue
        problems = validate_text(
            question, known_ids=known_ids, allowed_values=allowed_values
        )
        if problems:
            issues.append(_issue(
                "w4_question_rejected",
                f"An unresolved question was dropped ({'; '.join(problems)}).",
                "explain",
            ))
            continue
        questions.append(question)
    questions = _unique(questions)
    value = {
        "explanations": explanations,
        "missing_information": gaps,
        "unresolved_questions": questions,
    }
    if cache is not None:
        if used_template:
            # Not stored as good: that would freeze a template in place for a
            # month. Stored as a failure, so a re-run inside the short failure
            # window does not pay the GPU for the same rejected answer, and a
            # later run tries again.
            cache.put(
                CACHE_SOURCE,
                "explanations",
                key,
                status="failed",
                error_code=issues[0]["code"] if issues else "w4_explanation_rejected",
                # The reason, not only the code, so a cached rejection can
                # explain itself rather than reporting a bare failure.
                payload={"rejections": [issue["message"] for issue in issues]},
            )
        else:
            cache.put(CACHE_SOURCE, "explanations", key, status="ok", payload=value)
    return ModelResult(value=value, issues=issues, used_template=used_template)


def prompt_evidence(
    candidates: Sequence[Mapping[str, Any]],
    by_candidate: Mapping[str, list[Evidence]],
) -> dict[str, tuple[list[Evidence], int]]:
    """Which records reach the prompt for each candidate, and how many do not.

    The prompt builder and the cache key both read this, so the key describes
    the packet that was actually sent. Trimming walks each candidate's
    ``evidence_ids`` in order, so the order decides which records survive:
    digesting the claims as an unordered set would give one key to two
    different prompts.
    """
    per_candidate = max(400, EVIDENCE_BUDGET // max(len(candidates), 1))
    selected = {}
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        records = by_candidate.get(candidate_id, [])
        kept: list[Evidence] = []
        used = 0
        for record in records:
            claim = record["claim"]
            if used + len(claim) > per_candidate:
                break
            kept.append(record)
            used += len(claim)
        selected[candidate_id] = (kept, len(records) - len(kept))
    return selected


def _explain_prompt(
    candidates: Sequence[Mapping[str, Any]],
    by_candidate: Mapping[str, list[Evidence]],
    requirements: Sequence[str],
) -> str:
    """Build the packet, trimming evidence per candidate to fit the context."""
    blocks = []
    selected = prompt_evidence(candidates, by_candidate)
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        kept, omitted = selected[candidate_id]
        lines = [f"- {record['claim']}" for record in kept]
        if omitted:
            lines.append("- (further published values omitted)")
        blocks.append(
            f"{candidate_id} ({candidate['proposed']['value']}, "
            f"{candidate['proposed'].get('namespace') or 'manufacturer unknown'}):\n"
            + ("\n".join(lines) or "- no published values were returned")
        )
    return (
        "Requirements:\n"
        + ("\n".join(f"- {item}" for item in requirements) or "- none stated")
        + "\n\nCandidates and the evidence gathered for each:\n\n"
        + "\n\n".join(blocks)
        + "\n\nFor each candidate id write:\n"
        "- reason: one or two sentences on what the evidence shows\n"
        "- missing_information: the attributes the sources did not publish\n"
        "Then unresolved_questions: what a human still has to decide."
    )


def _evidence_by_candidate(
    candidates: Sequence[Mapping[str, Any]], evidence: Sequence[Evidence]
) -> dict[str, list[Evidence]]:
    by_id = {record["evidence_id"]: record for record in evidence}
    grouped = {}
    for candidate in candidates:
        grouped[candidate["candidate_id"]] = [
            by_id[evidence_id]
            for evidence_id in candidate.get("evidence_ids") or []
            if evidence_id in by_id
        ]
    return grouped


def _template_value(
    candidate_ids: Sequence[str], templates: Mapping[str, str]
) -> dict[str, Any]:
    """Every candidate keeps an explanation, whatever the model did."""
    return {
        "explanations": {
            candidate_id: templates.get(candidate_id, "") for candidate_id in candidate_ids
        },
        "missing_information": {candidate_id: [] for candidate_id in candidate_ids},
        "unresolved_questions": [],
    }


def _unique(items: Iterable[str]) -> list[str]:
    """Order-preserving de-duplication."""
    seen: dict[str, None] = {}
    for item in items:
        seen.setdefault(item, None)
    return list(seen)


def _issue(code: str, message: str, stage: str) -> Issue:
    return {
        "kind": "operational",
        "code": code,
        "message": message,
        "scope": f"{SCOPE}:{stage}",
    }


# --------------------------------------------------------------------------
# Near-miss pass [D8-6]
# --------------------------------------------------------------------------

# A near-miss explanation may not talk a failed check into passing. Verdict
# wording is refused everywhere already; these are the quieter forms that read
# as "actually it is fine".
AGREEMENT_WORDS = re.compile(
    r"\b(matches|matching|identical|equivalent|interchangeable|the same as"
    r"|passes|acceptable|within (?:the )?(?:limit|limits|range|tolerance))\b",
    re.I,
)

NEAR_MISS_SYSTEM = """You explain why a replacement candidate did not pass its checks, for a BOM obsolescence tool.

A separate checking step has already run. Its results are final and you cannot change them.

Rules:
- Say why the candidate failed and how close it came, using only the check results and the evidence given.
- Never argue that a failed check actually passes, and never call a failing value acceptable, equivalent or within tolerance.
- Never suggest relaxing, waiving or reinterpreting a requirement. Only a person can decide that.
- An unknown check means the value was not published. That is missing information, not a failure and not a pass.
- Only mention values that appear in the evidence. Refer to parts by their exact part number.
- Never call a part approved, suitable, compatible or a drop-in replacement."""


def contradicts_failed_checks(text: str, checks_failed: Sequence[str]) -> list[str]:
    """Sentences that claim a failed check is fine after all."""
    problems = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        agreement = AGREEMENT_WORDS.search(sentence)
        if not agreement:
            continue
        for check in checks_failed:
            terms = [word for word in re.split(r"[^A-Za-z0-9]+", check) if len(word) > 3]
            if any(term.casefold() in sentence.casefold() for term in terms):
                problems.append(
                    f"{agreement.group(0)!r} written about the failed check {check!r}"
                )
                break
    return problems


def near_miss_schema(
    candidate_ids: Sequence[str], unknowns: Mapping[str, Sequence[str]] | None = None
) -> dict[str, Any]:
    """Keyed by candidate_id; the gaps enum is that candidate's unknown checks."""

    def entry_for(candidate_id: str) -> dict[str, Any]:
        gaps = list((unknowns or {}).get(candidate_id) or [NO_GAPS])
        return {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "maxLength": 400},
                "missing_information": {
                    "type": "array",
                    "items": {"type": "string", "enum": gaps},
                    "maxItems": min(len(gaps), MAX_GAP_OPTIONS),
                },
            },
            "required": ["reason", "missing_information"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "candidates": {
                "type": "object",
                "properties": {
                    candidate_id: entry_for(candidate_id)
                    for candidate_id in candidate_ids
                },
                "required": list(candidate_ids),
                "additionalProperties": False,
            },
            "unresolved_questions": {
                "type": "array",
                "items": {"type": "string", "maxLength": 200},
                "maxItems": 5,
            },
        },
        "required": ["candidates", "unresolved_questions"],
        "additionalProperties": False,
    }


def explain_near_misses(
    client: VLLMClient,
    *,
    candidates: Sequence[Mapping[str, Any]],
    checks: Mapping[str, Mapping[str, Any]],
    evidence: Sequence[Evidence],
    templates: Mapping[str, str],
    cache: Any | None = None,
) -> ModelResult:
    """Explain why each candidate failed, without arguing with the checks.

    ``checks`` maps a candidate_id to that candidate's assessment, from which
    only ``checks_failed``, ``checks_unknown`` and ``checks_passed`` are read.
    The first pass's gates all apply, plus one more: text that tells a failed
    check it actually passes is refused and the template stands.
    """
    candidate_ids = [candidate["candidate_id"] for candidate in candidates]
    if not candidate_ids:
        return ModelResult(value=_template_value(candidate_ids, templates))

    failed = {
        candidate_id: list((checks.get(candidate_id) or {}).get("checks_failed") or [])
        for candidate_id in candidate_ids
    }
    unknown = {
        candidate_id: list((checks.get(candidate_id) or {}).get("checks_unknown") or [])
        for candidate_id in candidate_ids
    }
    known_ids = [candidate["proposed"]["value"] for candidate in candidates]
    known_ids += [
        candidate["original"]["value"]
        for candidate in candidates
        if candidate.get("original")
    ]
    by_candidate = _evidence_by_candidate(candidates, evidence)
    allowed_values = [record["claim"] for record in evidence]
    for candidate_id in candidate_ids:
        allowed_values.extend(failed[candidate_id])
        allowed_values.extend(unknown[candidate_id])

    key = None
    if cache is not None:
        # The checks are part of the question, so they belong in the key.
        key = explanation_cache_key(
            candidates,
            evidence,
            requirements=[
                f"near_miss:{candidate_id}:{'|'.join(failed[candidate_id])}"
                f":{'|'.join(unknown[candidate_id])}"
                for candidate_id in candidate_ids
            ],
            model=getattr(client, "model", DEFAULT_MODEL),
        )
        cached = cache.get(CACHE_SOURCE, "explanations", key)
        if cached is not None and cached.status == "ok" and cached.payload:
            return ModelResult(value=cached.payload)

    messages = [
        {"role": "system", "content": NEAR_MISS_SYSTEM},
        {"role": "user", "content": _near_miss_prompt(candidates, checks, by_candidate)},
    ]
    try:
        answer = client.complete_json(
            messages,
            schema=near_miss_schema(candidate_ids, unknown),
            schema_name="w4_near_misses",
        )
    except W4ModelError as exc:
        if cache is not None and key is not None:
            cache.put(
                CACHE_SOURCE,
                "explanations",
                key,
                status="failed",
                error_code=exc.code,
                payload={"rejections": [str(exc)]},
            )
        return ModelResult(
            value=_template_value(candidate_ids, templates),
            issues=[
                _issue(exc.code, f"{exc} Python templates were used instead.", "near_miss")
            ],
            used_template=True,
        )

    explanations: dict[str, str] = {}
    gaps: dict[str, list[str]] = {}
    issues: list[Issue] = []
    used_template = False
    entries = (answer or {}).get("candidates") or {}

    for candidate_id in candidate_ids:
        entry = entries.get(candidate_id)
        template = templates.get(candidate_id, "")
        text = ""
        if isinstance(entry, dict):
            text = (entry.get("reason") or "").strip()
        if not text:
            problems = ["no explanation was written"]
        else:
            problems = validate_text(
                text, known_ids=known_ids, allowed_values=allowed_values
            ) + contradicts_failed_checks(text, failed[candidate_id])
        if problems:
            explanations[candidate_id] = template
            gaps[candidate_id] = []
            used_template = True
            issues.append(
                _issue(
                    "w4_near_miss_rejected",
                    f"The near-miss explanation for {candidate_id} was rejected "
                    f"({'; '.join(problems)}). The Python template was used.",
                    "near_miss",
                )
            )
            continue
        explanations[candidate_id] = text
        gaps[candidate_id] = _unique(
            str(item).strip()
            for item in (entry or {}).get("missing_information") or []
            if str(item).strip() and str(item).strip() != NO_GAPS
        )

    questions = []
    for item in (answer or {}).get("unresolved_questions") or []:
        question = str(item).strip()
        if not question:
            continue
        if validate_text(question, known_ids=known_ids, allowed_values=allowed_values):
            issues.append(
                _issue(
                    "w4_question_rejected",
                    "An unresolved question was dropped for banned wording.",
                    "near_miss",
                )
            )
            continue
        questions.append(question)

    value = {
        "explanations": explanations,
        "missing_information": gaps,
        "unresolved_questions": _unique(questions),
    }
    if cache is not None and key is not None and not used_template:
        cache.put(CACHE_SOURCE, "explanations", key, status="ok", payload=value)
    return ModelResult(value=value, issues=issues, used_template=used_template)


def _near_miss_prompt(
    candidates: Sequence[Mapping[str, Any]],
    checks: Mapping[str, Mapping[str, Any]],
    by_candidate: Mapping[str, list[Evidence]],
) -> str:
    selected = prompt_evidence(candidates, by_candidate)
    blocks = []
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        assessment = checks.get(candidate_id) or {}
        kept, omitted = selected[candidate_id]
        lines = [f"- {record['claim']}" for record in kept]
        if omitted:
            lines.append("- (further published values omitted)")
        blocks.append(
            f"{candidate_id} ({candidate['proposed']['value']}):\n"
            f"  checks that failed: "
            f"{', '.join(assessment.get('checks_failed') or []) or 'none'}\n"
            f"  checks with no published value: "
            f"{', '.join(assessment.get('checks_unknown') or []) or 'none'}\n"
            f"  checks that passed: "
            f"{', '.join(assessment.get('checks_passed') or []) or 'none'}\n"
            "  evidence:\n    " + ("\n    ".join(lines) or "none")
        )
    return (
        "None of these candidates passed its checks. For each one write:\n"
        "- reason: one or two sentences on which checks failed and how close it came\n"
        "- missing_information: the checks whose value was not published\n"
        "Then unresolved_questions: what a person still has to decide.\n\n"
        + "\n\n".join(blocks)
    )
