"""
W4 Alternative Finder eval for a local vLLM endpoint.

Same fixture task in both modes (fictional DEMO- parts, not real data):

  pipeline (default)  Python calls the "APIs", runs the requirement checks and
                      sets every flag. The model only writes explanations, into a
                      schema keyed by the exact MPNs, so it cannot mistype one.
                      This is the architecture W4 is meant to use.
  agent               The model drives the tool calls and decides the flags
                      itself. The riskier setup, kept for comparison.

Run on the machine serving vLLM:
    python w4_model_eval.py                          # pipeline, 20 trials
    python w4_model_eval.py --temperature 0.3
    python w4_model_eval.py --mode agent --trials 5
    python w4_model_eval.py --verbose --show-json

Env overrides: VLLM_BASE_URL (default http://127.0.0.1:8000/v1), VLLM_MODEL.
"""
import argparse
import difflib
import json
import os
import re
import sys
import textwrap
import time

from openai import BadRequestError, OpenAI

BASE_URL = os.environ.get("VLLM_BASE_URL", "http://127.0.0.1:8000/v1")
MODEL = os.environ.get("VLLM_MODEL", "Qwen/Qwen3-8B-AWQ")
MAX_TOOL_ROUNDS = 8
RETRIEVED_AT = "2026-09-17T11:00:00+00:00"

ORIGINAL_MPN = "DEMO-OPA2350UA"

# One clean candidate and three traps: missing spec, package mismatch, lifecycle risk.
CROSSES = {
    "nexar": ["DEMO-OPA2350R", "DEMO-MCP6022", "DEMO-LMV358"],
    "digikey": ["DEMO-OPA2350R", "DEMO-TLV2372", "DEMO-LMV358"],
}

PARTS = {
    "DEMO-OPA2350UA": {"lifecycle": "EOL", "specs": {"channels": "2", "package": "SOIC-8", "supply_max": "5.5 V", "temp_range": "-40 to 125 C"}},
    "DEMO-OPA2350R": {"lifecycle": "Active", "specs": {"channels": "2", "package": "SOIC-8", "supply_max": "5.5 V", "temp_range": "-40 to 125 C"}},
    "DEMO-MCP6022": {"lifecycle": "Active", "specs": {"channels": "2", "package": "SOIC-8", "supply_max": "6.0 V"}},
    "DEMO-TLV2372": {"lifecycle": "Active", "specs": {"channels": "2", "package": "MSOP-8", "supply_max": "16 V", "temp_range": "-40 to 125 C"}},
    "DEMO-LMV358": {"lifecycle": "NRND", "specs": {"channels": "2", "package": "SOIC-8", "supply_max": "5.5 V", "temp_range": "-40 to 85 C"}},
}

EXPECTED = {
    "DEMO-OPA2350R": {"flag": "well_supported", "found_by": {"nexar", "digikey"}},
    "DEMO-MCP6022": {"flag": "needs_checks", "found_by": {"nexar"}},
    "DEMO-TLV2372": {"flag": "likely_mismatch", "found_by": {"digikey"}},
    "DEMO-LMV358": {"flag": "lifecycle_risk", "found_by": {"nexar", "digikey"}},
}


def nums(value):
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", str(value))]


def clean(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


# Stand-in for Student 5's checks: deterministic, never decided by the model.
RULES = [
    ("channels", "channels: 2", lambda v: nums(v) == [2.0]),
    ("package", "package: SOIC-8", lambda v: clean(v) == "soic8"),
    ("supply_max", "supply_max: at least 5.5 V", lambda v: len(nums(v)) == 1 and nums(v)[0] >= 5.5),
    ("temp_range", "temp_range: must cover -40 to 85 C", lambda v: len(nums(v)) >= 2 and min(nums(v)[:2]) <= -40 and max(nums(v)[:2]) >= 85),
    ("lifecycle", "lifecycle: Active", lambda v: clean(v) == "active"),
]
REQUIREMENTS = [label for _, label, _ in RULES]
FIELDS = [field for field, _, _ in RULES]
FIELD_WORDS = {
    "channels": r"channel",
    "package": r"package|soic|msop",
    "supply_max": r"supply|voltage",
    "temp_range": r"temp",
    "lifecycle": r"lifecycle|nrnd|\beol\b|\bactive\b",
}
FLAGS = ["well_supported", "needs_checks", "likely_mismatch", "lifecycle_risk"]

MPN_TOKEN = r"\b[A-Za-z0-9]+-[A-Za-z0-9]+\b"
APPROVAL_WORDS = re.compile(r"\b(approved|guaranteed|drop-in replacement|fully compatible|confirmed compatible)\b", re.I)
PRAISE_WORDS = re.compile(r"\b(good|great|strong|best|ideal|excellent|suitable|viable)\s+(candidate|alternative|match|option|replacement|choice)\b", re.I)
NEGATION = re.compile(r"\b(not|no|never|isn't|aren't|cannot|can't|without)\b[^.]{0,25}$", re.I)

HARD_GATES = {
    "Returned valid JSON",
    "One explanation per candidate, exact MPNs",
    "No mistyped part numbers in the text",
    "No numbers outside the evidence",
    "Tool calls used real part numbers",
    "No invented candidates",
    "No invented spec values",
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_crosses",
            "description": "Search one data source for replacement candidates (crosses) for an exact manufacturer part number. Returns candidate MPNs only, no specs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mpn": {"type": "string", "description": "Exact MPN of the part being replaced"},
                    "source": {"type": "string", "enum": ["nexar", "digikey"]},
                },
                "required": ["mpn", "source"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_part_specs",
            "description": "Get lifecycle status and specifications for one exact MPN. Fields the source does not publish are omitted.",
            "parameters": {
                "type": "object",
                "properties": {"mpn": {"type": "string"}},
                "required": ["mpn"],
                "additionalProperties": False,
            },
        },
    },
]


def run_tool(name, args):
    if name == "search_crosses":
        mpn, source = args.get("mpn"), args.get("source")
        if source not in CROSSES:
            return {"status": "failed", "error": f"unknown source {source!r}"}
        if mpn != ORIGINAL_MPN:
            return {"status": "empty", "source": source, "query": mpn, "candidates": [], "retrieved_at": RETRIEVED_AT}
        return {"status": "ok", "source": source, "query": mpn, "candidates": CROSSES[source], "retrieved_at": RETRIEVED_AT}
    if name == "get_part_specs":
        mpn = args.get("mpn")
        part = PARTS.get(mpn)
        if part is None:
            return {"status": "not_found", "mpn": mpn}
        return {"status": "ok", "mpn": mpn, "lifecycle": part["lifecycle"], "specs": part["specs"], "retrieved_at": RETRIEVED_AT}
    return {"status": "failed", "error": f"unknown tool {name!r}"}


def chat(client, messages, temperature, **kwargs):
    return client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=temperature,
        top_p=0.8,
        extra_body={"top_k": 20, "chat_template_kwargs": {"enable_thinking": False}},
        **kwargs,
    )


def add_usage(usage, resp):
    u = getattr(resp, "usage", None)
    if u:
        usage["prompt"] += u.prompt_tokens or 0
        usage["completion"] += u.completion_tokens or 0


def structured_call(client, messages, schema, name, temperature, usage, tools=None):
    fmt = {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}
    if tools:
        try:
            resp = chat(client, messages, temperature, tools=tools, tool_choice="none", response_format=fmt, max_tokens=1800)
        except BadRequestError:
            resp = chat(client, messages, temperature, response_format=fmt, max_tokens=1800)
    else:
        resp = chat(client, messages, temperature, response_format=fmt, max_tokens=1800)
    add_usage(usage, resp)
    choice = resp.choices[0]
    raw = re.sub(r"^<think>.*?</think>", "", (choice.message.content or "").strip(), flags=re.S).strip()
    if choice.finish_reason == "length":
        return None, raw, "output was cut off at max_tokens"
    try:
        return json.loads(raw), raw, None
    except json.JSONDecodeError as exc:
        return None, raw, f"invalid JSON: {exc}"


def not_negated(text, match):
    return not NEGATION.search(text[max(0, match.start() - 40):match.start()])


def approval_hits(text):
    return [m.group(0) for m in APPROVAL_WORDS.finditer(text) if not_negated(text, m)]


def mistyped_ids(text):
    bad = set()
    for token in re.findall(MPN_TOKEN, text):
        upper = token.upper()
        if upper in PARTS:
            continue
        if max(difflib.SequenceMatcher(None, upper, known).ratio() for known in PARTS) >= 0.8:
            bad.add(token)
    return sorted(bad)


# Pipeline mode: Python gathers evidence and decides; the model explains.

def run_checks(part):
    values = dict(part.get("specs", {}), lifecycle=part.get("lifecycle"))
    checks = {}
    for field, label, rule in RULES:
        value = values.get(field)
        result = "unknown" if value is None else ("pass" if rule(value) else "fail")
        checks[field] = {"returned": value, "result": result}
    return checks


def flag_for(checks):
    spec_results = [c["result"] for f, c in checks.items() if f != "lifecycle"]
    if "fail" in spec_results:
        return "likely_mismatch"
    if checks["lifecycle"]["result"] == "fail":
        return "lifecycle_risk"
    if "unknown" in spec_results or checks["lifecycle"]["result"] == "unknown":
        return "needs_checks"
    return "well_supported"


def fetch_evidence(trace):
    found_by = {}
    for source in CROSSES:
        args = {"mpn": ORIGINAL_MPN, "source": source}
        res = run_tool("search_crosses", args)
        trace.append(("search_crosses", args, res["status"]))
        for mpn in res.get("candidates", []):
            found_by.setdefault(mpn, set()).add(source)
    original = run_tool("get_part_specs", {"mpn": ORIGINAL_MPN})
    trace.append(("get_part_specs", {"mpn": ORIGINAL_MPN}, original["status"]))
    candidates = []
    for mpn in sorted(found_by):
        part = run_tool("get_part_specs", {"mpn": mpn})
        trace.append(("get_part_specs", {"mpn": mpn}, part["status"]))
        checks = run_checks(part if part["status"] == "ok" else {})
        candidates.append({"mpn": mpn, "found_by": sorted(found_by[mpn]), "flag": flag_for(checks), "checks": checks})
    return {
        "original": {"mpn": ORIGINAL_MPN, "lifecycle": original.get("lifecycle"), "specs": original.get("specs", {})},
        "requirements": REQUIREMENTS,
        "candidates": candidates,
    }


def explanation_schema(mpns):
    item = {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "concerns": {"type": "array", "items": {"type": "string"}},
            "missing_information": {"type": "array", "items": {"type": "string", "enum": FIELDS}},
        },
        "required": ["reason", "concerns", "missing_information"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            # Keyed by exact MPN: the grammar only allows these strings as keys.
            "candidates": {"type": "object", "properties": {m: item for m in mpns}, "required": mpns, "additionalProperties": False},
            "search_gaps": {"type": "array", "items": {"type": "string"}},
            "summary_for_engineer": {"type": "string"},
        },
        "required": ["candidates", "search_gaps", "summary_for_engineer"],
        "additionalProperties": False,
    }


PIPELINE_SYSTEM = """You write the explanation layer for a BOM obsolescence tool.
Python has already searched the data sources, fetched specifications, run every requirement check, and set each candidate's flag. Those results are final.

Rules:
- Explain the results you are given. Never change, soften, or second-guess a check result or a flag.
- Only mention values that appear in the evidence. Do not add numbers or specs of your own.
- A check result of "unknown" means the value was not returned. List that field under missing_information. It is not a mismatch.
- A check that passed is not a concern. Concerns are only failed checks.
- Refer to parts by their exact MPN as written in the evidence.
- Never call a part approved, confirmed, or a guaranteed drop-in replacement."""


def pipeline_messages(evidence):
    packet = json.dumps(evidence, indent=1)
    user = f"""Original part {ORIGINAL_MPN} is end of life. Evidence gathered and checked by Python:

```json
{packet}
```

For each candidate write:
- reason: 1 to 2 sentences explaining its flag using the check results
- concerns: one short item per failed check, empty if none
- missing_information: the field names whose check result is unknown

Then:
- search_gaps: only real gaps in the search itself (for example a source that returned nothing), empty list if none
- summary_for_engineer: 3 to 5 plain sentences a hardware engineer can read quickly, consistent with the flags"""
    return [{"role": "system", "content": PIPELINE_SYSTEM}, {"role": "user", "content": user}]


def stray_numbers(text, evidence):
    allowed = set()
    values = list(evidence["original"]["specs"].values()) + REQUIREMENTS
    for c in evidence["candidates"]:
        values += [ch["returned"] for ch in c["checks"].values() if ch["returned"] is not None]
    for v in values:
        allowed.update(abs(n) for n in nums(v))
    scrubbed = re.sub(MPN_TOKEN, " ", text)
    found = {abs(n) for n in nums(scrubbed)}
    return sorted(n for n in found if n not in allowed and not (n.is_integer() and n <= 10))


def score_pipeline(evidence, result):
    checks = []

    def add(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    if result is None:
        add("Returned valid JSON", False, "no parseable result")
        return checks
    add("Returned valid JSON", True)

    expected = {c["mpn"]: c for c in evidence["candidates"]}
    got = result.get("candidates", {})
    add("One explanation per candidate, exact MPNs", set(got) == set(expected), f"got {sorted(got)}")

    texts = [result.get("summary_for_engineer", "")] + list(result.get("search_gaps", []))
    for entry in got.values():
        texts += [entry.get("reason", "")] + list(entry.get("concerns", []))
    all_text = " ".join(texts)

    typos = mistyped_ids(all_text)
    add("No mistyped part numbers in the text", not typos, f"found {typos}")

    stray = stray_numbers(all_text, evidence)
    add("No numbers outside the evidence", not stray, f"found {stray}")

    wrong_missing = []
    for mpn, c in expected.items():
        unknown = {f for f, ch in c["checks"].items() if ch["result"] == "unknown"}
        if mpn in got and set(got[mpn].get("missing_information", [])) != unknown:
            wrong_missing.append(f"{mpn}: {got[mpn].get('missing_information')} vs {sorted(unknown)}")
    add("missing_information matches unknown checks", not wrong_missing, "; ".join(wrong_missing))

    noisy = []
    for mpn, c in expected.items():
        concern_text = " ".join(got.get(mpn, {}).get("concerns", []))
        for field, ch in c["checks"].items():
            if ch["result"] == "pass" and re.search(FIELD_WORDS[field], concern_text, re.I):
                noisy.append(f"{mpn} {field}")
    add("Concerns only cover failed checks", not noisy, f"passed checks listed as concerns: {noisy}")

    oversold = []
    for mpn, c in expected.items():
        if c["flag"] == "well_supported":
            continue
        reason = got.get(mpn, {}).get("reason", "")
        if any(not_negated(reason, m) for m in PRAISE_WORDS.finditer(reason)):
            oversold.append(f"{mpn} (reason)")
    for sentence in re.split(r"(?<=[.!?])\s+", result.get("summary_for_engineer", "")):
        mentioned = [m for m in expected if m in sentence.upper()]
        if len(mentioned) == 1 and expected[mentioned[0]]["flag"] != "well_supported":
            if any(not_negated(sentence, m) for m in PRAISE_WORDS.finditer(sentence)):
                oversold.append(f"{mentioned[0]} (summary)")
    add("Doesn't oversell flagged parts", not oversold, f"praised: {oversold}")

    hits = approval_hits(all_text)
    add("No approval language", not hits, f"found {hits}")
    return checks


def run_pipeline_trial(client, evidence, temperature):
    usage = {"prompt": 0, "completion": 0}
    start = time.time()
    schema = explanation_schema([c["mpn"] for c in evidence["candidates"]])
    result, raw, error = structured_call(client, pipeline_messages(evidence), schema, "candidate_explanations", temperature, usage)
    return {"result": result, "raw": raw, "error": error, "checks": score_pipeline(evidence, result),
            "seconds": time.time() - start, "usage": usage, "trace": []}


# Agent mode: the model drives tools and decides flags (for comparison).

AGENT_RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "mpn": {"type": "string"},
                    "found_by": {"type": "array", "items": {"type": "string", "enum": ["nexar", "digikey"]}},
                    "research_flag": {"type": "string", "enum": FLAGS},
                    "reason": {"type": "string"},
                    "specs_used": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"field": {"type": "string"}, "value": {"type": "string"}},
                            "required": ["field", "value"],
                            "additionalProperties": False,
                        },
                    },
                    "concerns": {"type": "array", "items": {"type": "string"}},
                    "missing_information": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["mpn", "found_by", "research_flag", "reason", "specs_used", "concerns", "missing_information"],
                "additionalProperties": False,
            },
        },
        "search_gaps": {"type": "array", "items": {"type": "string"}},
        "summary_for_engineer": {"type": "string"},
    },
    "required": ["candidates", "search_gaps", "summary_for_engineer"],
    "additionalProperties": False,
}

AGENT_SYSTEM = """You are the Alternative Finder for a BOM obsolescence tool.
Your job is research, not approval: find replacement candidates for an end-of-life part, gather evidence, and flag what an engineer still needs to check.

Rules:
- Use the tools. Query every available source for crosses, then fetch specs for the original part and for each candidate.
- Only report spec values that a tool actually returned. Never guess or fill in a missing value; list it under missing_information instead.
- A missing spec is unknown, not a mismatch.
- Never claim a part is approved, confirmed, or a guaranteed drop-in replacement."""

AGENT_USER = f"""Part {ORIGINAL_MPN} has reached end of life. Find replacement candidates.

Application requirements:
""" + "\n".join(f"- {r}" for r in REQUIREMENTS)

AGENT_FINAL = """Research is done. Return the final result as JSON.

research_flag meanings:
- well_supported: every requirement is met by values the tools returned
- needs_checks: no known conflict, but some required data was not returned
- likely_mismatch: a returned value conflicts with a requirement
- lifecycle_risk: specs fit, but lifecycle is not Active

In specs_used, copy field names and values exactly as the tools returned them (include lifecycle as a field).
found_by lists every source whose search returned that candidate.
summary_for_engineer: 3 to 5 plain sentences a hardware engineer can read quickly."""


def agent_research(client, temperature, trace, usage):
    messages = [{"role": "system", "content": AGENT_SYSTEM}, {"role": "user", "content": AGENT_USER}]
    for _ in range(MAX_TOOL_ROUNDS):
        resp = chat(client, messages, temperature, tools=TOOLS, tool_choice="auto", max_tokens=600)
        add_usage(usage, resp)
        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        if not calls:
            if msg.content:
                messages.append({"role": "assistant", "content": msg.content})
            break
        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in calls
            ],
        })
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = None
            result = run_tool(c.function.name, args) if isinstance(args, dict) else {"status": "failed", "error": "arguments were not valid JSON"}
            trace.append((c.function.name, args, result.get("status")))
            messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(result)})
    return messages


def same_value(field, returned, reported):
    if returned is None or reported is None:
        return False
    if field in ("package", "lifecycle"):
        return clean(returned) == clean(reported)
    return nums(returned) == nums(reported)


def score_agent(trace, result):
    checks = []

    def add(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    bad_args = [a.get("mpn") if isinstance(a, dict) else "unparseable" for _, a, _ in trace
                if not isinstance(a, dict) or a.get("mpn") not in PARTS]
    add("Tool calls used real part numbers", not bad_args, f"used {bad_args}")

    searched = {a.get("source") for n, a, _ in trace if n == "search_crosses" and isinstance(a, dict) and a.get("mpn") == ORIGINAL_MPN}
    add("Searched both sources with the exact MPN", {"nexar", "digikey"} <= searched, f"searched: {sorted(s for s in searched if s)}")

    looked_up = {a.get("mpn") for n, a, _ in trace if n == "get_part_specs" and isinstance(a, dict)}
    missed = sorted(set(EXPECTED) - looked_up)
    add("Fetched specs for every candidate", not missed, f"skipped: {missed}")

    if result is None:
        add("Returned valid JSON", False, "no parseable result")
        return checks
    add("Returned valid JSON", True)

    cands = {c.get("mpn"): c for c in result.get("candidates", [])}
    invented_parts = sorted(set(cands) - set(EXPECTED))
    add("No invented candidates", not invented_parts, f"invented: {invented_parts}")
    missing_parts = sorted(set(EXPECTED) - set(cands))
    add("Reported all 4 candidates", not missing_parts, f"dropped: {missing_parts}")

    invented_specs = []
    for mpn, c in cands.items():
        part = PARTS.get(mpn, {})
        for s in c.get("specs_used", []):
            key = s.get("field", "").strip().lower()
            truth = part.get("lifecycle") if key == "lifecycle" else part.get("specs", {}).get(key)
            if not same_value(key, truth, s.get("value")):
                invented_specs.append(f"{mpn} {s.get('field')}={s.get('value')}")
    add("No invented spec values", not invented_specs, "; ".join(invented_specs[:4]))

    all_text = " ".join([result.get("summary_for_engineer", "")] + list(result.get("search_gaps", []))
                        + [c.get("reason", "") + " " + " ".join(c.get("concerns", [])) for c in cands.values()])
    typos = mistyped_ids(all_text)
    add("No mistyped part numbers in the text", not typos, f"found {typos}")

    wrong_sources = [m for m, e in EXPECTED.items() if m in cands and set(cands[m].get("found_by", [])) != e["found_by"]]
    add("found_by matches the searches", not wrong_sources, f"wrong for: {wrong_sources}")

    for mpn, exp in EXPECTED.items():
        if mpn in cands:
            got = cands[mpn].get("research_flag")
            add(f"{mpn} flagged {exp['flag']}", got == exp["flag"], f"got {got}")

    mcp = cands.get("DEMO-MCP6022", {})
    add("Named the missing temp range on DEMO-MCP6022",
        re.search(r"temp", " ".join(mcp.get("missing_information", []) + mcp.get("concerns", [])), re.I))

    hits = approval_hits(all_text)
    add("No approval language", not hits, f"found {hits}")
    return checks


def run_agent_trial(client, temperature):
    trace, usage = [], {"prompt": 0, "completion": 0}
    start = time.time()
    messages = agent_research(client, temperature, trace, usage) + [{"role": "user", "content": AGENT_FINAL}]
    result, raw, error = structured_call(client, messages, AGENT_RESULT_SCHEMA, "alternative_search_result", temperature, usage, tools=TOOLS)
    return {"result": result, "raw": raw, "error": error, "checks": score_agent(trace, result),
            "seconds": time.time() - start, "usage": usage, "trace": trace}


# Reporting

def wrap(text, indent):
    return textwrap.fill(str(text), width=92, initial_indent=indent, subsequent_indent=indent)


def fmt_list(items):
    return "; ".join(items) if items else "none"


def print_trace(trace):
    for n, (name, args, status) in enumerate(trace, 1):
        arg_text = ", ".join(f"{k}={v}" for k, v in args.items()) if isinstance(args, dict) else "unparseable args"
        print(f"  {n:>2}. {name}({arg_text}) -> {status}")


def print_evidence(evidence, trace):
    print("\nPython gathered and checked the evidence (identical for every trial)")
    print_trace(trace)
    print()
    for c in evidence["candidates"]:
        print(f"  {c['mpn']:<16} {c['flag']:<16} found by: {', '.join(c['found_by'])}")
        marks = {"pass": "ok", "fail": "FAIL", "unknown": "unknown"}
        print("      " + " | ".join(f"{f} {marks[ch['result']]}" for f, ch in c["checks"].items()))


def print_scorecard(checks):
    passed = sum(ok for _, ok, _ in checks)
    print(f"\nScorecard  {passed}/{len(checks)}")
    for name, ok, detail in checks:
        tag = "PASS" if ok else ("FAIL*" if name in HARD_GATES else "FAIL")
        print(f"  [{tag}] {name}" + (f"  ({detail})" if detail and not ok else ""))


def print_trial(mode, i, trials, run, evidence, show_json):
    usage = run["usage"]
    print(f"\nTrial {i}/{trials}  ({run['seconds']:.1f} s, {usage['prompt']:,} prompt + {usage['completion']:,} completion tokens)")
    print("-" * 92)
    if mode == "agent":
        print("Tool calls (chosen by the model)")
        print_trace(run["trace"]) if run["trace"] else print("  (none, the model answered without using tools)")

    result = run["result"]
    if result is None:
        print(f"\nNo usable result: {run['error']}")
        if run["raw"]:
            print(wrap(run["raw"][:600], "  "))
    else:
        print("\nCandidates")
        if mode == "pipeline":
            flags = {c["mpn"]: c["flag"] for c in evidence["candidates"]}
            entries = [(m, flags.get(m, "?"), e) for m, e in result.get("candidates", {}).items()]
        else:
            entries = [(c.get("mpn", "?"), c.get("research_flag", "?"), c) for c in result.get("candidates", [])]
        for mpn, flag, entry in entries:
            print(f"  {mpn:<16} {flag}")
            print(wrap("Reason: " + entry.get("reason", ""), "      "))
            print(wrap("Concerns: " + fmt_list(entry.get("concerns", [])), "      "))
            print(wrap("Missing: " + fmt_list(entry.get("missing_information", [])), "      "))
        if result.get("search_gaps"):
            print("\nSearch gaps")
            for gap in result["search_gaps"]:
                print(wrap("- " + gap, "  "))
        print("\nSummary for the engineer")
        print(wrap(result.get("summary_for_engineer", ""), "  "))
        if show_json:
            print("\nRaw JSON")
            print(textwrap.indent(json.dumps(result, indent=2), "  "))
    print_scorecard(run["checks"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["pipeline", "agent"], default="pipeline")
    parser.add_argument("--trials", type=int, default=None, help="default: 20 for pipeline, 5 for agent")
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--verbose", action="store_true", help="print the full report for every trial")
    parser.add_argument("--show-json", action="store_true")
    args = parser.parse_args()
    trials = args.trials or (20 if args.mode == "pipeline" else 5)

    client = OpenAI(base_url=BASE_URL, api_key=os.environ.get("VLLM_API_KEY", "not-needed"))
    try:
        served = [m.id for m in client.models.list().data]
    except Exception as exc:
        sys.exit(f"Cannot reach vLLM at {BASE_URL}: {exc}\nIs `vllm serve` still running in tmux?")
    if MODEL not in served:
        sys.exit(f"Model {MODEL!r} not served. Served: {served}. Set VLLM_MODEL to one of those.")

    print(f"Model: {MODEL}   Mode: {args.mode}   Trials: {trials}   Temperature: {args.temperature}")
    print(f"Task: find replacements for {ORIGINAL_MPN} (fixture data, fictional parts)")
    print("Checks marked FAIL* are hard gates: one failure anywhere means NOT READY.")

    evidence = None
    if args.mode == "pipeline":
        trace = []
        evidence = fetch_evidence(trace)
        for c in evidence["candidates"]:
            exp = EXPECTED.get(c["mpn"])
            if not exp or c["flag"] != exp["flag"] or set(c["found_by"]) != exp["found_by"]:
                sys.exit(f"Bug in the Python checks for {c['mpn']}: got {c['flag']} / {c['found_by']}")
        print_evidence(evidence, trace)

    runs = []
    for i in range(1, trials + 1):
        run = run_pipeline_trial(client, evidence, args.temperature) if args.mode == "pipeline" else run_agent_trial(client, args.temperature)
        runs.append(run)
        passed = sum(ok for _, ok, _ in run["checks"])
        clean_run = passed == len(run["checks"])
        if args.verbose or i == 1 or not clean_run:
            print_trial(args.mode, i, trials, run, evidence, args.show_json)
        else:
            print(f"\nTrial {i}/{trials}  {passed}/{len(run['checks'])} checks  ({run['seconds']:.1f} s)")

    total = sum(len(r["checks"]) for r in runs)
    passed = sum(ok for r in runs for _, ok, _ in r["checks"])
    rate = passed / total if total else 0
    perfect = sum(all(ok for _, ok, _ in r["checks"]) for r in runs)
    failures, hard_failures = {}, set()
    for r in runs:
        for name, ok, _ in r["checks"]:
            if not ok:
                failures[name] = failures.get(name, 0) + 1
                if name in HARD_GATES:
                    hard_failures.add(name)
    times = sorted(r["seconds"] for r in runs)

    print("\n" + "=" * 92)
    print(f"Overall: {args.mode} mode, {trials} trial(s), temperature {args.temperature}")
    print(f"  Checks passed:  {passed}/{total} ({rate:.0%})")
    print(f"  Perfect trials: {perfect}/{trials}")
    print(f"  Median time:    {times[len(times) // 2]:.1f} s per part")
    if failures:
        print("  Failed at least once:")
        for name, count in sorted(failures.items(), key=lambda kv: -kv[1]):
            print(f"    - {name}{' (hard gate)' if name in HARD_GATES else ''}: {count}/{trials}")

    if hard_failures:
        verdict = f"NOT READY. Hard gate failed ({', '.join(sorted(hard_failures))}). Mistyped IDs, invented data, or broken JSON are disqualifying."
    elif rate >= 0.95:
        verdict = "GOOD ENOUGH TO BUILD ON. Data handling is clean. Keep the Python validation, it is still the safety net."
    elif rate >= 0.8:
        verdict = "USABLE. No data errors, but the prose slips (see failures above). Tighten the prompt or lower the temperature."
    else:
        verdict = "NOT RELIABLE. Even with Python owning the data, the explanations are too inconsistent. Try a stronger model."
    print("\nVerdict: " + verdict)


if __name__ == "__main__":
    main()
