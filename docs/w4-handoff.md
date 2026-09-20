# W4 Alternative Finder: handoff

**Owner:** Student 4 · **Branch:** `alternative-assessment` · **Written:** 2026-09-18

What `invoke_alternative_finder` does today, what has been proven against live
services rather than fixtures, and what the next person needs to know before
trusting it. The design itself is in
[alternative_finder_architecture.md](../alternative_finder_architecture.md).

## Supported scope

One part per call. Nothing here reads a BOM or loops over one.

| Stage | State |
|---|---|
| Entry validation | Exact MPN with a manufacturer. A DigiKey distributor number is resolved through ProductDetails and the lookup becomes evidence. Anything else is `unsupported`. |
| PCN successor [D8-1] | The model proposes successors from W3's PCN evidence; Python keeps one only if it appears verbatim in that notice **and** a lookup returns the same part, from a matching manufacturer, in a status that is not obsolete. A verified successor becomes the only candidate. |
| ERP approved parts [D8-2] | Not in the prototype. |
| API crosses [D8-3] | DigiKey Substitutions and Nexar similarParts, run concurrently and cached. One failing never stops the other. |
| Parametric search [D8-4] | Two KeywordSearch calls: harvest the leaf category's filters, prune them, let the model pick from DigiKey's own ids, search with them. |
| Merge and rank | Duplicates collapsed, ranked by `SubstituteType` with parametric hits last, capped at 8 after ordering. |
| Evidence | One dated record per published claim, with specifications, lifecycle and stock kept apart. |
| Explain | Model writes, Python validates; a failed gate falls back to a template and an `operational` issue. |
| Near-miss pass [D8-6] | Triggered when the request carries `candidates` and `checks`; ranks by fewest failed checks and explains without touching a check. |

Run it by hand:

```
python -m bom_scaffold.w4_smoke --mpn CC2400-RTB1 --manufacturer "Texas Instruments" \
    --requirement "2.4 GHz operation" --live
```

Without `--live` nothing reaches the network; with `--no-model` the whole
cascade runs on Python templates.

## Verified live vs fixture-only

**Verified against live services (2026-09-18):**

- DigiKey **production** ProductDetails, Substitutions, KeywordSearch and the
  two-call parametric flow, on three real parts.
- The vLLM endpoint for all three model calls: successor extraction, filter
  selection and explanation.
- End to end: `CC2400-RTB1` reached 8 candidates through parametric search
  alone, which is the path that matters for a part with no substitutes at all.
  `GRM1885C1H330GA01D` collapsed 52 substitute rows into 28 candidates, kept 8
  ranked `Direct` then `Parametric Equivalent`, and reported the 20 dropped.
- Explanation gates on real output: **24 explanations, 0 rejected** under the
  current prompt, and no rejection anywhere for invented numbers, mistyped
  identifiers or package sizes.

**Fixture-only, never exercised live:**

- **Nexar `similarParts`.** One recording exists (`CC2400-RTB1`, 3 similar
  parts). Every code path around it is tested against that fixture.
- **The PCN successor stage.** W3's PCN evidence was not available, so no
  request has carried a real change notice. The stage is tested against
  synthetic notices only, including the verbatim, wrong-part, wrong-manufacturer
  and obsolete-successor rejections.
- **The near-miss pass.** No real `CandidateAssessment` from W5 has been seen;
  the tests build their own.
- **The empty-search path.** Still unproven live. `CONREVSMA003.031` was chosen
  for it and turned out to be stocked by DigiKey with a substitute listed. The
  closest live evidence is `CC2400-RTB1`, whose Substitutions came back empty
  and correctly fell through to parametric rather than failing. A part DigiKey
  does not carry at all has not been tried.

## Limits the next person will hit

- **Nexar has a lifetime allowance of 10 parts, of which 6 remain.** Not 10 per
  month: 10 ever, on this evaluation app. It is a recorded source, not a runtime
  one. Live calls are refused unless `NEXAR_LIVE_CALLS=true` is set for that
  single run, and the client defaults to one match per query. Before spending
  any of the remaining 6, decide what the recording is for.
- **The DigiKey sandbox is unusable.** The sandbox app answers HTTP 403,
  `"The supplied client credentials are not authorized to perform this request"`,
  on **every** Product Information V4 path, including ProductDetails, which W3
  uses. The same credentials on production returned HTTP 401
  `"clientId invalid for requested resource"` until the production app was
  approved. Everything verified live was verified against **production**, so a
  run costs real rate limit and returns real data. The task's "sandbox by
  default" is therefore not the default here; `--sandbox` and `--production`
  force either host and the smoke command always prints which one it used.
- **The shared model endpoint is optional and billed by the hour.** W3 and W4
  use `bom_scaffold.model_client.OpenAICompatibleClient` and the same four
  `VLLM_*` settings. With the Studio
  stopped the pipeline still returns candidates and evidence with template
  reasons and an `operational` issue, and the status is `partial`, not `failed`.
  Model answers are cached on an evidence digest plus `PROMPT_VERSION`, so
  re-explaining an already-explained part costs no GPU. Bump `PROMPT_VERSION`
  whenever a prompt, schema or validator changes.
- **Candidates found through crosses carry thin evidence.** A DigiKey
  substitute row publishes a part number, a manufacturer, a substitute type and
  a quantity, but no parameters, so those candidates arrive with one or two
  Evidence records while parametric candidates arrive with about twenty. The
  architecture calls for a ProductDetails fetch per candidate to close this;
  it is not implemented, because it costs up to 8 extra calls per part.
- **`AppliedParametricFiltersDto` is always empty**, even when a filter
  demonstrably applied. Confirm a filter landed by the `ProductsCount` drop.
- The **8-candidate cap** leaves the status `complete`: it is a designed bound,
  not a fault. The `w4_candidates_truncated` issue names what was found, kept
  and dropped.

## Questions for W3

1. **Candidate lifecycle.** W4 attaches DigiKey's `ProductStatus` as evidence
   for a candidate, but does not call `assess_lifecycle`. The interfaces say
   candidate lifecycle findings are yours (`assess_lifecycle` covers "originals
   and candidates") and `CandidateAssessment.lifecycle` expects an
   `Outcome[LifecycleResult]`. Who builds that for a W4 candidate: do you take
   my candidates and run your own lookup, or should W4 call into `lifecycle.py`
   itself? Nexar cannot help here either way — its lifecycle field sits behind
   `SupPart.extras`, which the schema marks internal use only, so W4 does not
   request it.
2. **PCN evidence shape.** The successor stage reads `lifecycle["evidence"]` and
   matches a proposed MPN verbatim against `claim`. If your PCN claims summarise
   or reformat the notice text rather than quoting it, a named successor will be
   rejected for not appearing verbatim. Confirm the claim text keeps the
   original wording.
3. Production-only DigiKey access affects your lookups too; the sandbox 403 is
   not a W4 problem.

## Questions for W5

1. **Does broker-only stock count as available?** `CC2400-RTB1`'s only
   authorised seller shows **0** units while non-authorised sellers show tens of
   thousands. W4 records `isAuthorized` alongside each offer and never decides;
   `availability_status` is yours. A rule that reads total quantity will call
   this part available.
2. **Requirement format.** `context["requirements"]` is free text today, which
   is what the model maps onto DigiKey filter values. Anything more structured
   from you makes that mapping better and the parametric search sharper.
3. **Package and unit aliases.** W4 keeps raw values: `VQFN` and
   `32-VFQFN Exposed Pad` stay as published. Normalising them for comparison is
   yours, and the model is explicitly forbidden from treating two spellings as
   equivalent.
4. **First-pass comparisons.** A first-pass explanation may quote a published
   value and compare it to a requirement ("Frequency = '142MHz ~ 1.05GHz',
   which does not match 2.4 GHz"). Your checks overrule it in either direction.
   In the near-miss pass the bar is higher: any agreement wording in a sentence
   naming a failed check is refused. If you want the first pass silent on
   comparisons too, say so and the gate moves.
5. **Missing is not a mismatch.** Absent attributes arrive in
   `missing_information`, never as a failed anything, and a placeholder `-` from
   DigiKey is dropped rather than recorded as a value.

## Tests

`python -m unittest discover -s tests -t .` — 280 tests, all offline. No test
reaches the network or the GPU: sources and the model are doubles, and the
payloads they return are the ones recorded from DigiKey production and Nexar in
`tests/fixtures/`.
