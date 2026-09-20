# Working together

**Every student writes code, tests and integrates it.** Start coding on Day 1. AI development help is allowed; students must understand and check its output.

## Who builds what?

| Owner | Builds | Branch |
|---|---|---|
| W1 Application and integration | Submission/results UI, Python coordinator, shared integration | `core-integration` |
| W2 BOM input and identity | File reading, original rows, part identities and ambiguity | `bom-ingestion` |
| W3 Lifecycle investigation | Normal lookups, Evidence Researcher, lifecycle findings for original parts and candidates | `lifecycle-evidence` |
| W4 Replacement research | Alternative Finder; candidate identities, specifications, sources and availability | `alternative-assessment` |
| W5 Replacement checks and reporting | Exact/numeric checks, assessments, explanations and reports | `user-workflow-reporting` |

Branch names stay. W5 defines application requirements; W1 collects them. W4 supplies candidates to W5. W1 coordinates integration and changes, without choosing everyone's implementation.

Python coordinates exactly two runtime roles: **Evidence Researcher** (W3) and **Alternative Finder** (W4). Development AI adds no runtime roles. Agents cannot override failed Python checks; assessments are not engineering approval.

## Start and integrate

No baseline commit existed when inspected. Commit this scaffold before branching. From the agreed baseline, run `git switch -c <their-branch>`. Preserve local changes; agree reviews with W1.

- **Day 1:** compare options, narrow scope, confirm contracts, begin coding.
- **Day 2:** implement, test and connect components.
- **Day 3:** demonstrate the runnable prototype and document limitations.
- **Next twenty days:** improve coverage and quality. D10–D11 remain deferred.

## Revise a contract

1. Explain the research finding.
2. Identify affected producers and consumers.
3. Propose the smallest change with an illustrative example.
4. Agree with affected owners; W1 coordinates.
5. Update [contracts](contracts.md), [interfaces](interfaces.md) and affected branches together.

Handoff: branch, supported scope, checked outcomes, sources, uncertainty and remaining limitations.

## Open conventions

### Manufacturer names (W2 → W3; W1 to settle)

- **Finding (W3, 2026-09-18):** DigiKey answers some common MPNs (LM358DR,
  ATMEGA328P-PU) with 404 "Duplicate Products found … provide manufacturerId".
  W3 then picks the manufacturer by name. W2 sends its canonical name as
  `namespace` (`Microchip`, `TDK`, `Rohm`), while DigiKey writes `Microchip
  Technology`, `TDK Corporation`, `Rohm Semiconductor`, so an exact match fails
  for most major vendors.
- **Affected:** W2 produces `PartIdentity.namespace`; W3 consumes it for DigiKey
  matching and returns DigiKey's name in `Evidence.subject.namespace`, which W2's
  `confirm_manufacturer` canonicalizes again.
- **Interim (W3):** `bom_scaffold/lifecycle/manufacturers.py` vendors W2's
  `canonical_manufacturer` (`bom-ingestion` a8478c6) and compares canonical
  forms on both sides, as W2's `_link_evidence` already does. Only the closest
  names count: exact name, then the canonical name as a word in DigiKey's name,
  then an acquired brand. Live ATMEGA328P-PU lists both `Microchip Technology`
  and `Atmel` (Rochester Electronics stock); `Microchip` picks the former. No
  match, or several DigiKey IDs in the closest tier → `digikey_product_ambiguous`.
  A raw `Atmel` namespace would pick the Rochester listing, so W3 relies on W2
  sending the canonical name.
  The Evidence Researcher's DigiKey adapter applies the same rule (2026-09-18).
- **Proposal:** the namespace stays W2's canonical name; `canonical_manufacturer`
  becomes the single shared name table and W3 imports it after `bom-ingestion`
  merges, deleting the copy. Table changes go to W2.
- **Known table issues:** `\bti\b` and `\bst\b` are loose; `Rohm` relies on
  suffix stripping rather than an alias entry.
- **Related gap:** W2 sends `namespace: None` for MPN-only rows and expects W3 to
  report the distributor's manufacturer. W3 currently rejects these with
  `lifecycle_manufacturer_required`; a duplicate MPN would stay ambiguous.
  Needs W2/W3 agreement.

### PCN classifications in `EvidenceResearchResult` (W3 → W1, W5)

- **Finding (W3, 2026-09-18):** manufacturer change notices (PCNs) are read by a
  separate Qwen call. Each reported notice has a category and a verified quote
  that W5 needs in typed form, not buried in a claim string.
- **Affected:** W3 produces `EvidenceResearchResult`; W1 carries it; W5 (and
  later `assess_lifecycle`) consumes it.
- **Proposal:** add `pcn_classifications: NotRequired[list[PcnClassification]]`,
  already in `contracts.py` on `lifecycle-evidence`. `NotRequired` keeps existing
  consumers working; W3 always sends it, empty when there are no notices.

  ```python
  {"evidence_id": "ev_…", "category": "design_or_part_change",   # or end_of_life / unclear
   "quote": "The datasheets will be changing as a result of the above mentioned changes."}
  ```

  `evidence_id` points at the matching finding, whose `claim` is Python-written
  (`Texas Instruments PCN 20260326003.1 (PCN date 2026-03-27): design_or_part_change. Quote: "…"`).
  `quote` is `None` when it could not be verified or the notice had no document.
  Routine changes are not listed; they are named in `limitations`. The category
  is a classification of one notice, not a lifecycle verdict for the part.
- **Status:** agreed and merged into the shared contracts.

### Why a PCN notice is `unclear` (W3 → W1)

- **Finding (W3, 2026-09-18):** `PcnClassification.category == "unclear"` has
  two very different causes. Either the model's quote could not be checked
  (usually harmless), or Python's end-of-life guard overruled the model because
  the notice mentions EOL words (the part may really be ending). Python can
  only tell them apart by reading the free-text `conflicts` list.
- **Affected:** W3 produces `PcnClassification`; W1 owns the contract;
  `assess_lifecycle` and W5 consume it.
- **Interim (`assess_lifecycle`):** every `unclear` notice counts as at least
  Medium risk, with "check this notice by hand".
- **Proposal:** add `reason`, set only when `category` is `unclear`:

  ```python
  class PcnClassification(TypedDict):
      evidence_id: str
      category: Literal["end_of_life", "design_or_part_change", "unclear"]
      quote: str | None
      reason: NotRequired[Literal["eol_signal", "quote_unverified", "model_unclear"] | None]
  ```

  - `eol_signal`: Python found an EOL word (DigiKey PcnType or notice text).
    Takes precedence over the other two, since it is the one that matters.
  - `quote_unverified`: the quote failed the check after one repair.
  - `model_unclear`: the model itself answered `unclear` with a verified quote.

  With this, `assess_lifecycle` can keep Medium for `eol_signal` only.
- **Status:** agreed and merged into the shared contracts. `reason` is set by
  `pcn_classifier.unclear_reason` and absent for the other categories. Narrowing
  `assess_lifecycle` to keep Medium for `eol_signal` only is a behaviour change
  and is not done yet; every `unclear` notice still counts as at least Medium.

### `risk_level` in `LifecycleResult` (W3 → W1, W5)

- **Finding (W3, 2026-09-18):** the risk level (Low, Medium, High, Unknown) is
  only inside the text of `risk_summary`, so W5 has to parse a string to sort
  or colour parts by risk.
- **Affected:** W3 produces `LifecycleResult`; W1 owns the contract; W5 shows it.
- **Interim (`assess_lifecycle`):** `risk_summary` always has the fixed format
  `"<Level>: <sentence>"`, e.g. `"High: DigiKey lists this part as Obsolete."`.
  W5 can split on the first colon.
- **Proposal:** add a typed field and keep `risk_summary` as the sentence:

  ```python
  risk_level: Literal["Low", "Medium", "High", "Unknown"]
  ```

  Once added, the level prefix in `risk_summary` can stay for readability, but
  consumers should read `risk_level`.
- **Status:** agreed and merged into the shared contracts, as a **required**
  field. `assess_lifecycle` fills it on every result it returns; the two
  failure paths return no `LifecycleResult` at all. The `"<Level>: <sentence>"`
  prefix in `risk_summary` stays, and `RiskLevelTests` checks the two agree.

### What the AI contributed to `risk_level` (W3 → W1, W5)

- **Finding (#22, 2026-09-19):** the report must mark AI-sourced evidence, but
  `PartResult` does not say which records the Evidence Researcher found, and
  the `PcnClassification`s stay inside `EvidenceResearchResult`, which
  `PartResult` does not carry.
- **Affected:** W3 produces `LifecycleResult`; W1 owns the contract; W5 and the
  UI show it.
- **Proposal:** two optional fields on `LifecycleResult`, filled by
  `assess_lifecycle` on every result it returns:

  ```python
  ai_evidence_ids: NotRequired[list[str]]
  pcn_classifications: NotRequired[list["PcnClassification"]]
  ```

  - `ai_evidence_ids`: the IDs in `evidence_ids` that are Evidence Researcher
    findings. Lookup records are never listed; mismatched sources never are.
  - `pcn_classifications`: the classified change notices that fed the level,
    the same ones `assess_lifecycle` cites.

  Absent means none were recorded, so older results still read correctly.
- **Status:** added on `feat/22-report-risk-level`; W1 to confirm on merge.
  `render_report` and the UI read both fields.
