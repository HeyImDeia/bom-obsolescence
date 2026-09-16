# W4 — Alternative Finder: Conceptual Architecture

**Owner:** Student 4 (Qinqo) · **Branch:** `alternative-assessment` · **Scope:** first-pass discovery only (the "explain near-misses after Student 5's checks" loop is a deferred addendum, not covered here)

## 0. Assumptions locked in for this version

- **Cascade:** sequential with early exit (PCN successor → API crosses → parametric fallback), not parallel-fire-everything
- **Cache:** persistent (SQLite), not in-memory-only, survives across runs
- **Entry point:** the `AlternativeSearchRequest` handoff from Python's coordinator, matching the existing scaffold contract, not a standalone from-scratch pipeline
- **API calls:** Nexar + DigiKey run concurrently (`asyncio`) once the cascade actually reaches that step
- **LLM:** Gemini, native SDK, using its controlled generation / `response_schema` feature (no LangChain-style framework on top)
- **Error handling:** fail-fast, one retry max, then a clear `Outcome` status. No backoff/retry system.
- **Worked example** below uses a generic op-amp stand-in. Real category scope is a Day 1 conversation with Student 5, this doc doesn't presume one.

## 1. Pipeline at a glance

```
AlternativeSearchRequest (from Python)
        │
        ▼
[1] Entry / normalize
        │
        ▼
[2] PCN successor check ──── found & verified ──► skip to [7]
        │ not found
        ▼
[3] Cache lookup (SQLite, keyed by MPN + source)
        │ miss
        ▼
[4] API crosses: Nexar + DigiKey (concurrent)
        │
        ▼
[5] Enough candidates? ──── no ──► [5b] Parametric search fallback
        │ yes                              │
        ◄──────────────────────────────────┘
        ▼
[6] Cache write (raw responses, timestamped)
        │
        ▼
[7] Merge, dedupe, tag by source-agreement count
        │
        ▼
[8] Gemini: structure into ReplacementCandidate/Evidence JSON
        │
        ▼
[9] Validate against contracts.py (reject hallucinated evidence_ids)
        │
        ▼
[10] Outcome[AlternativeSearchResult] ──► back to Python ──► Student 5
```

## 2. Stage by stage

### Stage 1 — Entry: receiving the request

**Expected input:** `AlternativeSearchRequest`

```python
AlternativeSearchRequest(
    original=PartIdentity(kind="mpn", value="OPA2350UA", namespace="TI"),
    lifecycle=LifecycleResult(
        subject="OPA2350UA", state="known", lifecycle_label="EOL",
        risk_summary="TI discontinued, last-time-buy passed",
        explanation="...", evidence_ids=["ev-101", "ev-102"]
    ),
    context=AssessmentContext(
        scope="dual op-amp, industrial temp range",
        requirements={"package": "SOIC-8", "vsupply_max": "5.5V", "grade": "industrial"},
        source_notes="..."
    ),
    known_specifications=[...],  # Evidence records, may be empty
    questions=["Is a pin-compatible successor available?"]
)
```

*What happens here:* pull the MPN out of `original`, pull the EOL evidence text out of `lifecycle.explanation`/`evidence_ids`, pull hard requirements out of `context.requirements`. This produces one internal object, not part of the shared contract, just your own working shape.

**Expected output (internal, not a contract type):**

```python
SearchTask(
    mpn="OPA2350UA",
    manufacturer_hint="TI",
    eol_evidence_text="TI discontinued, last-time-buy passed",
    requirements={"package": "SOIC-8", "vsupply_max": "5.5V", "grade": "industrial"},
    open_questions=["Is a pin-compatible successor available?"]
)
```

### Stage 2 — PCN successor check

**Input:** `eol_evidence_text` from Stage 1.
**Process:** check whether the EOL/PCN evidence already names a successor part (regex/keyword pass first since this is cheap; only escalate to an LLM call if the text is ambiguous). If a successor is named, do one lookup to verify it's real and still in production.
**Output:** either a single verified `ReplacementCandidate` (cascade short-circuits straight to Stage 7) or `None` (continue to Stage 3).

*Why check text before calling an LLM:* most PCN successor mentions are formulaic ("recommended replacement: XYZ123"), a regex catches the common case for free and saves a model call.

### Stage 3 — Cache lookup

**Input:** `mpn`.
**Process:** query SQLite for a row matching `(mpn, source)` with a `retrieved_at` inside your freshness window (suggest 30 days for lifecycle-adjacent data, it doesn't change hourly).
**Output:** cached raw responses if fresh, or a list of which sources still need a live call.

*This step is what "saving them" actually buys you*, without it, every re-run during Day 2-3 testing re-burns Nexar's 100-part free cap.

### Stage 4 — API crosses (Nexar + DigiKey, concurrent)

**Input:** `mpn` (for whichever sources missed the cache).
**Process:** `asyncio.gather()` both calls. Each is independent, one failing doesn't block the other.
**Expected output per source (raw, unstructured, pre-LLM):**

```python
RawSourceResult(
    source="nexar",
    mpn_queried="OPA2350UA",
    raw_response={...},       # whatever Nexar's similarParts actually returns
    status="ok",              # ok | failed | empty
    retrieved_at="2026-09-16T14:02:11+03:00"
)
```

Repeat shape for DigiKey. **Can fail when:** timeout, auth error, or a clean "no matches" response, these three need distinct `status` values, they are not the same outcome.

### Stage 5 — Enough candidates? → parametric fallback if not

**Input:** merged raw candidate count from Stage 4.
**Process:** if both sources came back empty or near-empty (threshold: fewer than, say, 2 candidates total), fall through to parametric search using `requirements` from Stage 1 ("which parts meet vsupply_max=5.5V, package=SOIC-8, grade=industrial") against whichever source supports parametric queries.
**Output:** same `RawSourceResult` shape, `source="parametric"`.

### Stage 6 — Cache write

**Input:** every `RawSourceResult` produced in Stages 4-5, including failures (a failure is worth caching too, so you don't hammer a dead endpoint every run).
**Output:** rows written to SQLite. Suggested schema:

```sql
CREATE TABLE api_cache (
    mpn TEXT, source TEXT, query_type TEXT,
    raw_response TEXT,        -- JSON blob
    status TEXT,               -- ok | failed | empty
    retrieved_at TEXT,         -- ISO 8601 with timezone
    PRIMARY KEY (mpn, source, query_type)
);
```

### Stage 7 — Merge, dedupe, tag by agreement

**Input:** all `RawSourceResult`s (cached + freshly fetched) for this MPN.
**Process:** normalize each candidate MPN (strip suffixes/commas, resolve distributor SKU to manufacturer MPN where possible), dedupe by normalized MPN, count how many independent sources returned each one. Flag candidates with source_count >= 2 (the doc's own rule: prefer candidates found by 2+ sources).
**Output:**

```python
MergedCandidate(
    mpn="OPA2350UAR", source_count=2, sources=["nexar", "digikey"],
    raw_specs_by_source={"nexar": {...}, "digikey": {...}}
)
```

### Stage 8 — Gemini: structure into contract JSON

**Input:** the list of `MergedCandidate`s from Stage 7, plus the original part's requirements (Stage 1) and lifecycle context, in one prompt.
**Process:** single Gemini call, `response_schema` set to a Pydantic/JSON-schema mirror of `ReplacementCandidate` (list). Prompt instructs explicitly: cite only fields present in the given raw data, mark anything absent as `null` (never invent a spec value), write a short human-readable `reason` per candidate, call out qualification-grade mismatches if visible.
**Expected output (matches the contract, per candidate):**

```python
ReplacementCandidate(
    candidate_id="c-1",
    original="OPA2350UA",
    proposed=PartIdentity(kind="mpn", value="OPA2350UAR", namespace="TI"),
    reason="Same die, tape-and-reel variant, found via Nexar + DigiKey, active status on both",
    specifications=[Evidence(...), Evidence(...)],   # built from raw_specs_by_source, not invented
    evidence_ids=["ev-201", "ev-202"]
)
```

Plus, alongside the candidate list: `explanations` (free text per candidate_id), `missing_information`, `unresolved_questions` (e.g. "no grade information found for candidate c-2").

### Stage 9 — Validate against `contracts.py`

**Input:** Gemini's structured output.
**Process:** Python-side check, not LLM-side: every `evidence_id` referenced must resolve to an `Evidence` record you actually built from Stage 6/7 raw data (reject and log an issue if the model invented one), required fields present, `specifications` entries carry real `source_locator`/`retrieved_at`, not placeholders.
**Output:** either the validated result proceeds, or a rejected candidate gets folded into `issues` with `kind="unsupported"` and doesn't silently disappear.

### Stage 10 — Return to Python

**Expected final output:**

```python
Outcome[AlternativeSearchResult](
    status="complete",   # or partial / failed / unsupported / not_attempted
    value=AlternativeSearchResult(
        candidates=[...],          # validated ReplacementCandidates
        explanations={...},        # candidate_id -> text
        missing_information=[...],
        unresolved_questions=[...]
    ),
    issues=[...],   # e.g. "DigiKey call failed, Nexar-only result"
    evidence=[...]  # any new Evidence records surfaced this run
)
```

This is where your component's job ends. Student 5 takes it from here for `check_candidate`.

## 3. Failure-mode reference

| Situation | Status | What's preserved |
|---|---|---|
| Both APIs down | `failed` | issue naming both sources, no candidates fabricated |
| One API down, other returns candidates | `partial` | candidates from the working source, issue noting the outage |
| Both APIs return zero matches, parametric also empty | `complete` | empty candidate list + explanation of why, not a failure |
| Gemini invents an evidence_id | rejected at Stage 9 | candidate dropped or flagged unsupported, issue logged, never silently trusted |
| MPN ambiguous/unparseable at Stage 1 | `unsupported` | explanation, no guessed identity |

## 4. Open decisions still needed (Day 1, with Student 1/5)

- Exact freshness window for the cache (30 days suggested above, not confirmed)
- The real part category in scope (this doc's op-amp example is illustrative only)
- Exact `requirements` fields Student 5 needs per category, agree this with them directly before Stage 8's prompt is finalized
- Whether DigiKey's PCN endpoint should also feed Stage 2 directly, or stay limited to Stage 4
