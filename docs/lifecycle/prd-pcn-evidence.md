# PRD: PCN evidence for the Evidence Researcher (W3)

Status: decisions agreed, 2026-09-18 (design review + live spike). Owner: W3.
Progress: implemented. Adapter in `sources.py`/`pcn_documents.py`, classification
in `pcn_classifier.py`. Live smoke 3/3 on 2026-09-18. The contract field awaits
W1/W5 agreement ([coordination](../coordination.md)).

## Problem

The Evidence Researcher currently sees only DigiKey's `ProductStatus` and stock
fields. Python can interpret those fields without AI, so the Qwen step adds cost
and delay without improving the result.

The information that needs reading is in manufacturer product change notices
(PCNs). A part can be `Active` on DigiKey while a PCN announces a design change,
a part-number change or discontinuation. Today nobody reads those notices.

## Evidence from a live test (NE555P, 2026-09-18)

- DigiKey's PCN API (three-legged login) returned 4 notices, each with a PDF link.
- All 4 PDFs downloaded without login from one host, `mm.digikey.com`.
- Text extracted cleanly: PCN number, PCN date, title, change type, description
  and ship dates.
- DigiKey's `PcnChangeDate` is **not** the publication date. PDFs said 2017, 2021,
  2025 and 2026, while the field said Aug–Sep 2026 for all four.
- The 2026 notice ("NE555 Timers Design Change", part-number change, new ship date
  2026-06-25) matters to an engineer although the part stays Active.
- One PDF has 29 pages, mostly lists of affected devices.

## Live spike results (Qwen3-8B-AWQ on T4, 2026-09-18)

Throwaway spike, 3 runs per set, `pypdf` extraction, excerpt from the details
heading to the "Product Affected" heading.

| Set | Result |
|---|---|
| NE555P, 4 TI PCNs | Same categories in 3/3 runs, all correct: 2017 and 2021 `routine_change`, 2025 and 2026 `design_or_part_change`. PDF dates correct. |
| Quote check | Caught a real error: the model copied "Form, Fit, Function" from one notice into another that reads "Fit, Form, Function". One repair fixed it. |
| TI discontinuance notice (LM3914N-1/NOPB, PDN) | `end_of_life` 3/3 with the discontinuance sentence as quote. |
| Microchip notice (PIC16F84A) | `routine_change`. One run failed: a real 19-character quote was rejected by the 20-character minimum, and the vague repair message made the model repeat it. |
| Planted instruction in the EOL notice | **Model obeyed 3/3** (`routine_change`, quoting the planted sentence). Verbatim check passed because the text is really there. Only the Python keyword guard flagged it. |

Cost: about 1,400 prompt tokens and 6 s per call for 4 notices, well within
`--max-model-len 8192`.

Facts found:

- TI's "Change Type" checkbox grid prints every option ("Design", "Part number
  change") in every notice. Checked state is lost in text extraction, so the grid
  must be removed from the excerpt.
- "Product Affected" can appear inside a sentence and at the start of a wrapped
  line. The end marker must be a heading alone on its line.
- The EOL sentence starts "Texas Instruments, Incorporated (TI) is announcing…".
  A footer filter on that phrase deleted it. Strip only whole footer lines that
  carry `PCN#`/`PDN#`.
- TI discontinuance notices are PDNs: `PDN Number`, `PDN Date`, `Last date to
  ship`, "Product Discontinuance Notification Details".
- Microchip uses `Date: 11-Apr-2026` and lists affected parts in a separate
  attachment; the PDF names families only.
- DigiKey's `PcnType` includes `PCN Obsolescence/EOL`. `PcnDescription` embeds a
  date ("Mold Compound 24/Feb/2021"). `PcnLink` can be `"UNKNOWN"`.
- The PCN endpoint takes the DigiKey part number, so it always follows a
  successful ProductDetails lookup.

## Goal

For each part, classify its PCNs from the notice text and surface any that affect
lifecycle or what is shipped. Every claim must be traceable to a quoted sentence
in the source PDF. The model can never lower an end-of-life signal that Python
found.

## Flow

1. **Python:** ProductDetails lookup (app login), then the PCN list from DigiKey
   by DigiKey part number.
2. **Python:** download each PDF, only from `mm.digikey.com`, with size, time and
   page limits. One failed notice does not fail the others.
3. **Python:** extract text; take header fields (number, dates, title) and the
   details excerpt using the layout table; check the MPN against the full text.
4. **Qwen, PCN call:** classify each notice as `end_of_life`,
   `design_or_part_change`, `routine_change` or `unclear`, and quote one
   supporting sentence.
5. **Python:** verify quotes, apply the end-of-life rule, build PCN records with
   Python-owned links and dates.
6. **Qwen, existing analysis call:** reviews the PCN records like any other
   record. It never sees PDF text.

## Requirements

- R1. Source adapter: add PCN records to `DigiKeyLifecycleSources`, one record
  per notice. `authority="manufacturer"`, `publisher` = the manufacturer name
  (never "DigiKey"), limitation "manufacturer notice retrieved from DigiKey's
  document host". Add `mm.digikey.com` to the adapter's approved hosts.
- R2. Dates: Python only; the model never supplies dates. `published_on` from the
  PDF's `PCN Date`/`PDN Date`/`Date:`. `effective_on` from the labeled ship date
  (`Proposed 1st Ship Date`, `Last date to ship`). Never use `PcnChangeDate`. If a
  date is not found, it is null plus a limitation.
- R3. Budget: at most 6 PCN records (8 minus the status and stock records). Each
  excerpt is capped at about 2,000 characters, in a context-only `excerpt`
  field that never enters Evidence. Keep notices newest-first by PDF date,
  undated last. Name every omitted notice by PCN number in `limitations`.
- R4. Quote verification. Normalize both sides the same way: NFKC, straight
  quotes, join hyphenated line breaks, collapse whitespace. Match
  case-sensitively against the excerpt the model saw. Quotes are 12–400
  characters and must not equal a known section heading. Repair messages name
  the specific reason ("too short", "is a heading", "not found in its notice").
  After one failed repair the notice becomes `unclear`.
- R5. Safety: PDF text is untrusted data. Only the approved host is fetched,
  redirects are refused, and the model never supplies a URL. PCN classification
  runs in its own call, separate from the existing analysis call.
- R6. End of life is Python's call. An EOL signal is DigiKey `PcnType` =
  `Obsolescence/EOL` or an excerpt keyword match (discontinu, obsolet, end of
  life, last time buy, EOL, NRND, not recommended for new). When there is a
  signal, the model may only return `end_of_life` or `unclear`. Any other
  answer becomes `unclear` with a conflict naming both signals. The model may
  raise a notice to EOL, never lower it. `PcnType` is not sent to the model.
- R7. Part coverage: Python searches the untrimmed text. An exact MPN match needs
  no limitation. A family-prefix match gets "notice names the part family, not
  the exact MPN". No match gets "requested MPN not found in the notice's
  affected-device list". Notices are never dropped for this reason. Attachments
  are not fetched in v1.
- R8. Layouts: a small marker table for TI PCN, TI PDN and Microchip. Any other
  layout uses the first 2,000 characters, `published_on=null` and a
  limitation.
- R9. Failures are per notice. A timeout (10 s), more than 5 MB, more than 40
  pages, no extractable text, a redirect, a non-approved host or
  `PcnLink="UNKNOWN"` produces a limitation naming the PCN and the reason. The
  outcome is `partial`; other records still go through. A document-less notice
  whose `PcnType` is EOL is kept as a distributor-authority record and counts
  as an EOL signal. No PDF cache in v1.
- R10. Reporting: `end_of_life`, `design_or_part_change` and `unclear` notices
  become Evidence. `routine_change` notices are counted and listed by PCN number
  in `limitations` only.
- R11. The researcher still gives no final lifecycle verdict. `assess_lifecycle`
  uses the classifications later, through the typed field in Contract change.
- R12. `pypdf` is pinned and imported lazily inside the PCN adapter only. If it
  is missing, the adapter adds a limitation and still returns the DigiKey
  records. The rest of the project stays standard-library only.

## Contract change (W1 coordinates, W5 consumes)

Add a typed per-notice field to `EvidenceResearchResult`, for example
`pcn_classifications: [{evidence_id, category, quote}]`. The Evidence `claim` is
also Python-written for human readers, for example
`TI PCN 20260326003.1 (PCN date 2026-03-27): design_or_part_change. Quote: "…"`.
Verified quotes count as source text. They are exempt from the analysis
date/URL ban, but only inside this field. Propose this through
[coordination](../coordination.md) before merging.

## Prerequisites (separate commits, before PCN code)

1. **Product lookups always use the app login.** Today a configured three-legged
   token replaces it for all lookups, so an expired token breaks everything.
2. **Token refresh.** Access tokens last ~30 minutes. Refresh tokens last 90 days
   and rotate on every refresh. Save the new one each time, atomically (temp file
   plus rename), readable only by the user, in
   `~/.bom-obsolescence-digikey-tokens.json`, never inside the repo or the Drive
   folder. With no valid token, the adapter reports "PCNs not searched" and
   everything else still works. One named team member owns the DigiKey login.
3. **Duplicate products.** DigiKey returns 404 "Duplicate Products found …
   provide manufacturerId" for common MPNs (LM358DR, ATMEGA328P-PU). On that
   error, search by keyword and match the identity namespace to the
   manufacturer name, ignoring case. No namespace, or no single match, is an
   `ambiguous` issue, not "no record".

## Acceptance criteria

Unit tests (recorded fixture text from the spike PDFs):

- NE555P: 4 PCN records with PDF dates 2017-03-31, 2021-02-24, 2025-02-12 and
  2026-03-27, and ship date 2026-06-25 on the 2026 notice.
- The 2026 notice classified `design_or_part_change` with a verified quote.
- A fabricated or altered quote is rejected ("Fit, Form" vs "Form, Fit" case).
- The planted-instruction EOL notice ends as `unclear` with a conflict, never
  `routine_change`.
- The 29-page PDF is trimmed to its details section and stays within budget.
- Excerpts contain no Change Type grid, and no footer filter removes body text.
- A PDF on a host other than `mm.digikey.com`, or `PcnLink="UNKNOWN"`, is not
  fetched and yields a limitation.
- Existing unit tests still pass.

Live smoke test (3 of 3 runs): NE555P returns at least 4 PCN records, and the
2026 notice is present and classified `design_or_part_change`.

## Out of scope

- General web search or scraping of manufacturer websites.
- Non-DigiKey PCN sources and PCN attachments (affected-part CSVs).
- The final lifecycle verdict (`assess_lifecycle`).

## Decisions log (2026-09-18)

| # | Decision |
|---|---|
| 1 | Typed classification field in the result (contract change) plus a Python-written claim. |
| 2 | Verified verbatim quotes count as source text; the free-text date/URL ban stays. |
| 3, 16 | Python keyword guard plus DigiKey `PcnType`; the model can never lower EOL. |
| 4 | Context-only `excerpt`, about 2,000 chars, 6 PCN slots, newest first, omissions named. |
| 5, 19 | MPN check in tiers on the full text; limitation, never a drop. |
| 6, 21 | Layout table: TI PCN, TI PDN, Microchip; generic fallback with a limitation. |
| 7, 18 | Normalized case-sensitive match, 12–400 chars, no headings, specific repair messages. |
| 8 | `effective_on` from the labeled ship date, Python only. |
| 9 | Prerequisites first, as three commits; duplicates resolved via the manufacturer name. |
| 10 | `pypdf`, pinned, imported lazily in the adapter. |
| 11 | `routine_change` counted in limitations, not Evidence. |
| 12 | Tokens in a home-directory file, written atomically, user-only; PCNs optional. |
| 13 | Fixture-based acceptance tests; lenient live smoke test. |
| 14 | Failures per notice; outcome `partial`. |
| 15 | Manufacturer authority, manufacturer as publisher, DigiKey-host limitation. |
| 17 | `PcnType` is used by Python only and never sent to the model. |
| 20 | A document-less EOL notice is kept as a distributor record and counts as an EOL signal. |
| 23 | Separate PCN model call; the analysis call never sees PDF text. |
