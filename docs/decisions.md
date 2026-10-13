# Decisions

Agreed and open conventions between the parts of the pipeline: what was found,
who it affects, and what was decided. Contract changes also update
[contracts](contracts.md) and [interfaces](interfaces.md).

## Manufacturer names (W2 → W3; W1 to settle)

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

## PCN classifications in `EvidenceResearchResult` (W3 → W1, W5)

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

## Why a PCN notice is `unclear` (W3 → W1)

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

## `risk_level` in `LifecycleResult` (W3 → W1, W5)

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

## What the AI contributed to `risk_level` (W3 → W1, W5)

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

## `approved_alternates` in `IdentityResult` (W2 → W1, W5)

- **Finding (W2, 2026-10-10):** many BOMs list a second manufacturer part
  number for the same line (`MPN 2` / `Manufacturer 2`, or `LM358DR / LM358DT`
  in one cell). Ingestion drops them today, although an alternate the BOM
  already approves lowers the obsolescence risk of that line.
- **Affected:** W2 produces `IdentityResult`; W1 owns the contract; W5 and the
  UI show it.
- **Proposal:** one optional field:

  ```python
  approved_alternates: NotRequired[list[PartIdentity]]   # kind "mpn"; namespace = paired manufacturer or None
  ```

  Alternates never change `state` or `selected`, and are never looked up. The
  report shows them as one line under the part. See
  `.scratch/flexible-ingestion/spec.md` (D6–D8, D11).
- **Status:** added on `main` (flexible-ingestion ticket 04); W1 to confirm.
  `prepare_identity` fills it from alternate columns; `render_report` and the
  UI show it.

## Reading a retail product link for an identity (W1, experimental)

- **Finding:** a BOM whose rows are retail listings (`Pi Zero 2 W`, `USB Sound
  Card`, a bare Amazon or AliExpress link) has no manufacturer part number
  anywhere, so `prepare_identity` leaves the line unresolved and lifecycle
  lookup never runs. On the CubeSatSim "By Board" BOM, 0 of 112 lines resolve
  from the BOM's own data.
- **Decision:** the pipeline reads the product link in three Python layers, not
  with an LLM scraper: fetch the page (`sources/fetch.py`), read the product
  name out of the page's own metadata (`sources/identify.py`), then match that
  name against DigiKey's catalogue (`sources/resolve.py`). An LLM scraper would
  make the model the extractor, which is the one thing this codebase avoids.
- **Retail pages supply a name and never a part number.** `identify.py` has no
  MPN field to put one in, deliberately: an Amazon ASIN is ten characters of
  letters and digits and passes `mpn_shaped`, so it would otherwise arrive at
  lifecycle lookup dressed as a distributor-confirmed part number. The
  marketplace's own identifier travels as evidence with `kind: "other"`.
- **Proposal:** one optional field on `PartIdentity`:

  ```python
  confidence: NotRequired[float]   # set only by the vendor-link path
  ```

  A name match sets `state: "resolved"` with a confidence of 0.3-0.6, so the
  line resolves and lifecycle runs, but the identity reads as *proposed*: the
  report and the run carry a `vendor_name_match` issue saying so. Absent means
  the identity came from the BOM or from a DigiKey lookup, which is how a
  consumer tells a proposal from an established identity.
- **Constraint found while wiring:** `confidence` must not leave the identity
  record. `lookup_subject_for` projects a selected identity down to the
  contract's three fields, because a subject is validated with
  `additionalProperties: False` and compared by exact dict equality on the way
  to the Evidence Researcher (`lifecycle/evidence_records.py`). Passing the
  confidence through would fail `--full-checks` for every vendor-resolved line.
- **Status:** experimental, on `feat/flexible-ingestion`, not merged. Live
  fetching of Amazon and AliExpress per run is a terms-of-service decision that
  has not been made; the operator accepts it for the experiment.
