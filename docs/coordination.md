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
- **Status:** awaiting W1/W5 agreement before merge.
