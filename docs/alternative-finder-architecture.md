# W4 Alternative Finder: Architecture

**Owner:** Student 4 · **Branch:** `alternative-assessment` · **Implements:** `invoke_alternative_finder` in `bom_scaffold/alternatives/finder.py`

Follows the D8 mitigation cascade. W4 owns discovery (D8 steps 1, 3, 4) and explanations (D8 step 6). The comparator (D8 step 5) belongs to W5. Internal ERP approved parts (D8 step 2) is out of prototype scope.

## Principles

- **Python owns facts, the model owns language.** API calls, identifiers, units, merging, stock and every pass/fail stay in Python. The model only extracts, picks from options Python gives it, and explains.
- **The model never types an identifier freehand.** Every MPN or ID it outputs is a JSON-schema enum or key built from known values, or it is checked verbatim against the source text.
- **Unknown stays unknown.** A missing spec is not a mismatch. A failed search is not an empty search.
- **One MPN per query, never the full BOM** (confidentiality). Every response is cached.

Why the model is constrained this way (eval on `Qwen3-8B-AWQ`, T4):

| Setup | Clean trials | Time per part |
|---|---|---|
| Model drives the tool calls and decides flags | 2/3 (one `DEM0-` typo produced a confident false "no candidates") | ~54 s |
| Python fetches and checks, model explains into an MPN-keyed schema | 20/20 | 9.6 s |

## Runtime

- **Model:** `Qwen/Qwen3-8B-AWQ` on vLLM (OpenAI-compatible, Lightning T4). Thinking off, strict JSON-schema output, 8,192-token context, one request at a time (shared with W3).
- **The model endpoint is optional.** With the Studio stopped, the base URL unset or the endpoint unreachable, the pipeline still runs: Python finds the candidates, attaches the evidence and writes every `reason` from its own template, and each affected stage records an `operational` issue naming the failure. The result is `partial` rather than `failed`, and no candidate is ever dropped for want of a model. A demo can therefore be given with the GPU switched off, which matters because the T4 bills by the hour whether or not a request is sent. The model's contribution is language, so losing it costs wording, never facts.
- **Model answers are cached like any other response.** The key is a digest of the candidate evidence, the requirements, the model id and a prompt version string, so re-explaining an already-explained part costs no GPU time, while a changed stock figure or a bumped prompt version produces a different key rather than a stale hit. Clean answers are kept for 30 days, matching the evidence they describe; a failed or rejected answer is kept for ten minutes only, long enough to stop a run from paying twice for the same bad answer, short enough that a recovered endpoint is used again.
- **Sources:** DigiKey Product Information V4 (W3's `digikey.py`, extended) and Nexar Supply GraphQL.
- **Cache:** SQLite, raw responses with `retrieved_at`.
- **Stack:** Python 3.11+, standard library first, matching the scaffold.

## Cascade

```
AlternativeSearchRequest
│
├─ Entry ............................ Python
│    candidates + checks present? ──► Near-miss pass
│
├─ PCN successor [D8-1] ............. model extracts, Python verifies
│    verified successor ────────────► skip to Build evidence
│
├─ ERP approved parts [D8-2] ........ not in prototype
│
├─ API crosses [D8-3] ┐ ............. Python
├─ Parametric  [D8-4] ┘ run together  model picks filters, Python runs
│
├─ Merge and rank ................... Python
├─ Build evidence (specs + stock) ... Python
├─ Explain .......................... model writes, Python validates
▼
Outcome[AlternativeSearchResult] ───► W5 comparator [D8-5]
                                          │ nothing passes
Near-miss pass [D8-6] ◄───────────────────┘ (W1 calls W4 again with checks)
```

## Stages

Every run leaves one structured record per stage, skipped ones included (`bom_scaffold/alternatives/stages.py`): stage, count in, count out, status and error code, plus stage facts such as the parametric category, filters offered and chosen, and products returned. `invoke_alternative_finder(stages=...)` hands them back; the text `trace` is rendered from them, so both say the same thing.

- `ok`: the stage ran and produced something. `empty`: its source answered with nothing.
- `failed`: the stage could not be completed (timeout, auth, an exception in the stage).
- `skipped`: the stage did not run, with a reason: live calls off, Nexar switched off or not configured, no model, a verified successor stands, an earlier stage stopped the run.

### Entry (Python)

- **In:** `AlternativeSearchRequest`
- Require `original.kind == "mpn"` with a manufacturer `namespace`, same rule as W3's lookup. A DigiKey distributor number is resolved to its MPN through ProductDetails first. Anything else returns `unsupported`.
- Collect: MPN and manufacturer, W3's evidence from `lifecycle["evidence"]` (includes DigiKey PCN claims), `known_specifications`, `context["requirements"]` (free-text list).
- If the request carries `candidates` and `checks`, go straight to the near-miss pass.

### PCN successor [D8-1]

- **In:** W3's PCN evidence. W4 does not re-fetch PCNs.
- **Model:** extract replacement MPNs named in the PCN text. Schema: `{"successors": [{"mpn": str, "evidence_id": <enum of PCN evidence ids>}]}`
- **Python:** keep an MPN only if it appears verbatim (case-insensitive) in that evidence's claim. Then an exact DigiKey ProductDetails lookup: returned MPN and manufacturer must match (W3's `_identity_mismatch` logic) and status must not be obsolete.
- **Out:** a verified successor becomes the only candidate and crosses/parametric are skipped. It still goes to W5's checks. Otherwise continue, with an issue explaining why no successor was accepted.
- Most PCN descriptions don't name a replacement. An empty result here is normal.

### API crosses [D8-3]

- **In:** exact MPN and manufacturer
- **Python, concurrent:** DigiKey Substitutions (for the original's DigiKey product number) and Nexar `similarParts`
- Every call: cache check, then call, then store raw response with `retrieved_at`
- **Out per source:** `{source, query, status: ok | empty | failed, raw, retrieved_at, error_code}`
- **Fails:** auth, rate limit or timeout marks that source `failed`. The other source continues.

### Parametric search [D8-4]

- Runs **alongside** crosses, not only as a fallback. Crosses answer "what is similar to X" and DigiKey's lists are noisy. Parametric search finds parts no cross list contains. *(Fallback-only saves calls but misses better parts when crosses are poor.)*
- DigiKey only, to protect the Nexar part quota.
- **Two KeywordSearch calls, not a lookup and a search.** Product Information V4 publishes no standalone filter-options endpoint: a category's parametric filters only come back inside `KeywordResponse.FilterOptions.ParametricFilters`. So the stage is:
    1. **Python, call 1:** take the category from the original's ProductDetails and **descend `Category.ChildCategories` to the leaf**, then a minimal KeywordSearch filtered to that leaf category purely to harvest `FilterOptions.ParametricFilters`: each filter's `ParameterId`, `ParameterName`, `ParameterType`, and its `FilterValues` (`ValueId`, `ValueName`, `ProductCount`, `RangeFilterType`). Keywords may be empty; the category filter alone is enough.
    2. **Python:** prune the options before the model sees them. The full set does not fit the 8,192-token context.
    3. **Model:** map `requirements` and the original's specs to filter selections. Schema is an enum of the `ParameterId` and `ValueId` values DigiKey just returned, so the model cannot invent a filter.
    4. **Python, call 2:** KeywordSearch again with those selections as `FilterOptionsRequest.ParameterFilterRequest`, capped (start at 10 results).
- **Parametric filters exist only at leaf categories.** Verified on `CC2400-RTB1`: its ProductDetails `Category.CategoryId` is 37 (*RF and Wireless*, a top-level node) and a search filtered to 37 returns **zero** parametric filters, while its child 879 (*RF Transceiver ICs*) returns 21. Seeding from the top-level id silently disables the whole stage.
- **The option list is large.** Category 879 answers with 21 filters whose value lists reach 250 entries, about 400 KB of JSON. Python selects which filters and values to offer, by requirement keyword and `ProductCount`, before building the model's enum.
- **`AppliedParametricFiltersDto` comes back empty even when a filter was applied**, so it cannot be used to confirm the request landed. Confirm by the `ProductsCount` drop and the returned products' own `Parameters`.
- **Cache:** filter options are cached per leaf `CategoryId` with a long TTL, not per part. A category's filter set barely changes, and every part in that category reuses it, so call 1 is usually free after the first part of a category.
- **Out:** same shape as crosses, `source = "digikey_parametric"`
- **Fails:** unusable model output means parametric is skipped with an issue. Crosses still count. A failed call 1 skips the stage; there is nothing for the model to choose from.

### Merge and rank (Python)

- Key on (normalized MPN, manufacturer). Normalization is explicit rules only (trim, casefold, known packaging suffixes). The raw string is always kept. A distributor number never becomes an MPN without a lookup.
- Drop the original part and duplicates. DigiKey lists one row per product variation, so the same MPN arrives several times with different `QuantityAvailable`; collapse those into one candidate and keep the highest published quantity.
- **Rank by DigiKey's `SubstituteType`**, strongest first:

    | Rank | `SubstituteType` | Meaning |
    |---|---|---|
    | 1 | `Direct` | DigiKey's closest equivalent |
    | 2 | `Parametric Equivalent` | matched on published parameters |
    | 3 | `Upgrade` | a superseding part |
    | 4 | `Similar` | same family, weaker claim |
    | 5 | *(parametric search hit)* | found by our own filter query, not claimed as a substitute by anyone |

    Parametric hits rank below every substitute type: a cross list is a distributor's own equivalence claim, while a parametric hit is only "matches the filters we chose".
- Source agreement is no longer a ranking signal. Nexar's evaluation app has a lifetime allowance of 10 parts, so it is a recorded source rather than a runtime one and `found_by` is usually a single source. Keep `found_by` in the evidence, but do not rank on it.
- Cap at 8 candidates **after** that ordering, so the cap drops the weakest candidates rather than an arbitrary slice. Report truncation as an issue.
- **Truncation leaves the status `complete`, not `partial`.** The decision matters because commodity parts hit it constantly: `GRM1885C1H330GA01D` returns 52 substitutes, so 44 are dropped on an ordinary successful run. `partial` is reserved for a source or the model failing, which is a fault the caller may want to retry or escalate; truncation is a designed bound applied after a defined ordering, and re-running changes nothing. Marking it `partial` would make `partial` the normal state for every passive component and drain the word of meaning exactly where it needs to carry weight. What the caller loses is visibility, and that is returned by the `uncertainty` issue `w4_candidates_truncated`, which names how many were found, how many were kept and on what rule, so a reader who wants the rest knows they exist and can re-run with a larger cap. *(The counter-argument, that dropping 44 candidates may hide the right one, is real but is an argument for the ranking being sound, not for reporting a fault that did not occur.)*
- **Zero substitutes does not mean a healthy part.** `CC2400-RTB1` is `Not For New Designs` and DigiKey lists no substitutes for it at all, while a healthy `GRM1885C1H330GA01D` lists 52. Substitute coverage tracks how commodity a part is, not how replaceable it is, so parametric search is the only discovery path for exactly the parts that most need replacing. This is why it runs alongside crosses rather than as a fallback.

### Build evidence (Python)

- ProductDetails for each candidate, plus any Nexar specs and offers already returned
- One `Evidence` per attribute, subject = the candidate's `PartIdentity`. Example claim: `DigiKey lists Package / Case = "8-SOIC"`. Locator = product URL, `retrieved_at` set, `limitations` filled.
- Lifecycle status and stock are their own Evidence records. Stock limitation: "snapshot; stock is not compatibility". A candidate that is itself NRND or obsolete keeps that evidence so W5 can drop it.
- **Out:** one `ReplacementCandidate` per candidate with a deterministic `candidate_id` (hash of original, proposed MPN, manufacturer), `specifications`, `evidence_ids`

### Explain (model, then Python)

- **Model, one call:** schema keyed by exact `candidate_id` (the grammar forbids other keys). Each entry: `reason` (1 to 2 sentences), `missing_information`, plus top-level `unresolved_questions`.
- **Python gates:** every candidate has an entry; no MPN-like token that nearly matches a known MPN; no number that isn't in the evidence; no approval wording ("approved", "suitable replacement", "drop-in", "guaranteed").
- A failed gate replaces that text with a Python template and adds an `operational` issue. A candidate is never dropped because the model failed, and an endpoint that is absent or down is treated as one more failed gate: every candidate keeps a template reason and the run continues.
- **The two passes gate comparisons differently, on purpose.** On the first pass a grounded comparison is allowed: *"DigiKey lists Frequency = '142MHz ~ 1.05GHz', which does not match the requirement of 2.4 GHz operation"* quotes the published value and is still only a reading of the evidence, which W5's checks overrule in either direction. What stays refused is unsupported endorsement: approval wording, praise, and the verdict forms `meets` / `satisfies` / `is compatible`. In the near-miss pass the checks have already run, so the bar is higher: **any agreement wording** (`matches`, `equivalent`, `identical`, `passes`, `within tolerance`, `acceptable`) **in a sentence naming a failed check is refused** and the template stands. A comparison before the verdict is description; the same sentence after a failing verdict is an argument against it.

### Near-miss pass [D8-6]

- **Trigger:** W1 calls again with `candidates` and W5's `checks` when nothing passed
- **Python:** rank near-misses by fewest failed checks
- **Model:** explain, keyed by `candidate_id`, why each failed and how close it was, using only `checks_failed`, `checks_unknown` and evidence. It cannot change a check or suggest relaxing a requirement (human decision only).
- **Python gates:** same as Explain, plus no text contradicting a failed check

## Output

`Outcome[AlternativeSearchResult]`

| Status | Meaning |
|---|---|
| `complete` | Search ran. Candidates may be empty, with an explanation, or capped at 8 with a truncation issue. |
| `partial` | A source or the model failed. Remaining results are valid and issues say what failed. Truncation is not a failure; see Merge and rank. |
| `failed` | Every discovery source failed. |
| `unsupported` | The identity can't be resolved to an exact MPN and manufacturer. |

```python
{
  "status": "partial",
  "value": {
    "candidates": [{
      "candidate_id": "cand_3f9a1c2b7d",
      "original": {"kind": "mpn", "value": "<original MPN>", "namespace": "<manufacturer>"},
      "proposed": {"kind": "mpn", "value": "<candidate MPN>", "namespace": "<manufacturer>"},
      "reason": "Listed by DigiKey substitutions and Nexar similarParts. Package and supply evidence attached; operating temperature not published.",
      "specifications": ["<Evidence>", "..."],
      "evidence_ids": ["ev_..."]
    }],
    "explanations": {"cand_3f9a1c2b7d": "..."},
    "missing_information": {"cand_3f9a1c2b7d": ["operating temperature"]},
    "unresolved_questions": []
  },
  "issues": [{"kind": "operational", "code": "nexar_rate_limited", "message": "...", "scope": "invoke_alternative_finder:crosses:nexar"}],
  "evidence": ["<every new Evidence record>"]
}
```

## Watch-outs (from D8)

- **Partial matches:** confirm the returned MPN equals the queried one before trusting a record
- **Messy MPNs:** suffixes, commas (`LPC1758FBD80,551`), distributor numbers
- **Unit and package aliases** (`0.3A` = `300 mA`, `SOT-23-5` = `SOT-753`): W4 keeps raw values. Normalizing for comparison is W5's job.
- **Placeholder values:** DigiKey writes `-` where a part has no published value. It is the absence of a value, never a claim, so it is dropped before it can become Evidence and never offered as a filter choice. Offering it once cost a live parametric search every one of its 5,181 candidate parts.
- **Test conditions:** keep them in the claim text, values under different conditions aren't comparable
- **Qualification grade:** capture as Evidence when published
- **Quotas:** cache everything. The Nexar part limit is small.
- **Relaxing constraints:** a logged human decision, never the model

## Open items

- **W5:** requirement format (`requirements` is free text today) and required attributes per category
- **W3:** adding Substitutions and keyword search to `digikey.py` without changing existing behavior
- **DigiKey:** the sandbox returns static sample data. Judging real candidate quality needs a production app.
- **Nexar:** confirm how parts are counted against the limit before any batch run
- **Cache freshness:** stock goes stale fast, specs don't. Start with 1 day for stock, 30 days for specs and crosses, 10 minutes for failures, 90 days for a category's filter options keyed by `CategoryId` rather than by part, and 30 days for model explanations keyed by an evidence digest plus the prompt version.
