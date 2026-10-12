# Evidence Researcher runtime

`lifecycle.invoke_evidence_researcher(request)` keeps the public
`Outcome[EvidenceResearchResult]` contract. The UI now installs `NimbleResearcher`.
Python owns source lookup, evidence assembly, safety guards and `assess_lifecycle`.
The previous Qwen runner remains available for historical benchmark replay;
Qwen still powers the Alternative Finder.

## Configure once in the Python application

```python
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.clients.digikey import DigiKeyClient
from bom_scaffold.lifecycle.nimble_researcher import NimbleResearcher
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources, DIGIKEY_SOURCE_HOSTS
from bom_scaffold.clients.model_client import DecisionModelClient

model = DecisionModelClient.from_environment()
configure_evidence_researcher(NimbleResearcher(
    ask=model,
    search=DigiKeyLifecycleSources(DigiKeyClient.from_environment()),
    approved_hosts=DIGIKEY_SOURCE_HOSTS,
))
result = invoke_evidence_researcher(request)
```

Use an SSH-forwarded loopback address for Lightning (`scripts/model_tunnel.ps1`,
see [starting the model](../model-tunnel.md)); the model server need not be
public. The researcher reads `NIMBLE_BASE_URL`, `NIMBLE_MODEL`, and
`NIMBLE_TIMEOUT_SECONDS`. The Alternative Finder retains its separate `VLLM_*`
settings and OpenAI-compatible client. Both use the standard library, reject redirects, limit response size,
and has no hidden retries. A callable transport and source adapter can be injected for tests.
Clearing configuration with `configure_evidence_researcher(None)` makes invocation
fail explicitly. Invalid requests fail before any model or source call.

The first production adapter supports exact MPN identities and DigiKey's US
ProductDetails endpoint. It reads DigiKey settings from `~/.bom-obsolescence.env`
through the shared loader (`bom_scaffold/settings.py`, real environment variables
win); credentials never enter a model prompt.
Product lookups always use the app login (`DIGIKEY_CLIENT_SECRET`,
`DIGIKEY_ACCOUNT_ID`). PCN lookups use the stored user login in
`~/.bom-obsolescence-digikey-tokens.json` (override with `DIGIKEY_TOKEN_FILE`;
never inside the repository), refreshed automatically with the rotated refresh
token saved atomically. `DIGIKEY_THREE_LEGGED_ACCESS_TOKEN` still works as a
static, non-refreshing override for manual tests. It extracts status and inventory into separate records,
then reads DigiKey's change-notice list and the notice PDFs it links (see below).
It does not search manufacturer websites, arbitrary pages, or notice attachments.
Those coverage limits are returned in the result. The manufacturer/LCSC reference
records below are evaluation data, not additional production adapters.

### Change-notice adapter (`sources.py`, `pcn_documents.py`)

- **Product:** a duplicate MPN ("Duplicate Products found") is resolved by
  manufacturer name exactly as in `lookup_lifecycle`; no single match is a
  limitation with no records, not a tool failure. When DigiKey's names are the
  same part and manufacturer (`Microchip` vs `Microchip Technology`), records carry
  the requested identity and a limitation quotes DigiKey's names; a different
  manufacturer stays an identity mismatch.
- **List:** the DigiKey part number from ProductDetails goes to the PCN endpoint
  (user login). No login, or an expired one, adds "PCNs were not searched" and
  nothing else changes. Other list errors make the outcome `partial`.
- **Download (R5, R9):** only `https://mm.digikey.com`, redirects refused, 10 s,
  5 MB, 40 pages. `PcnLink="UNKNOWN"`, another host, a timeout or an unreadable
  PDF is named in one limitation line and makes the outcome `partial`; the other
  notices still go through. At most 10 notices are fetched, newest DigiKey
  description date first; the rest are named as omitted.
- **Text (R12):** `pypdf` (pinned in `requirements.txt`) is imported lazily in
  `pcn_documents.py` only. Without it the adapter adds a limitation and returns
  the DigiKey records.
- **Layouts (R8):** TI PCN, TI PDN and Microchip (including older extractions
  and the `Description of Changes` variant). The excerpt runs from the details
  heading to the next heading alone on its line; the Change Type grid is before
  it, and only whole `PCN#`/`PDN#` footer lines are removed. Other layouts use
  the first 2,000 characters, no dates, and a limitation.
- **Dates (R2):** `published_on` from `PCN Date`/`PDN Date`/`Date:`,
  `effective_on` from `Proposed 1st Ship Date`/`Last date to ship`/`Estimated
  First Ship Date`. Never `PcnChangeDate`. A missing date is null plus a limitation.
- **Coverage (R7):** the full text is searched. An exact MPN needs no note; a
  family name the MPN starts with (letters and digits, at least 5 characters),
  or no match, gets a limitation. Notices are never dropped for this.
- **Budget (R3):** notices are sorted newest first by PDF date, undated last, and
  cut to `8 - DigiKey records` (at most 6); omitted ones are named.
- **Records (R1):** `authority="manufacturer"`, publisher = DigiKey's manufacturer
  name, locator = the PDF link. A notice without a document is kept only when its
  `PcnType` signals end of life, as a DigiKey distributor record.
- **Live check (2026-09-18):** NE555P, LM3914N-1/NOPB and PIC16F84A-04/P read
  correctly; one Microchip PDF took over 10 s once and was reported, not retried.

## Nimble trust boundary and budgets

Python validates the request, calls the approved source adapter directly and validates
its records. Nimble sees only each notice's title and excerpt. It chooses a category,
then selects a supporting sentence supplied by Python. Each quote request contains
one group of at most 25 sentences and a `none` choice. When several groups return a
sentence, another request compares those winners. Long notices therefore take more
than two requests; unrelated groups no longer share the same question schema.

Python checks every quote against the excerpt and applies the existing end-of-life
guard. No supporting sentence leaves the notice unclear. The runner does not ask
Nimble to select tools, write explanations or generate evidence metadata. Python
assembles findings and preserves conflicts, limitations, mismatches and open questions.
Transport failures fail the research explicitly. There is no fallback to Qwen.

The source and evidence budgets below still apply. There is one source call, at most
six classified notices and eight new source records. Each model request has the
configured timeout, default 60 seconds. Warm a cold model first as described in the
setup guide. The quote-request change has offline regression coverage; its effect on
live accuracy and latency has not been measured.

## Historical Qwen trust boundary and budgets

The following describes the retained `EvidenceResearcher` used by benchmark scripts,
not the UI's runtime researcher.

1. Python validates the complete request, including lookup/prior evidence shapes,
   identities, dates and duplicate evidence IDs.
2. Qwen must request `search_approved_lifecycle_sources` with a strict named tool
   choice. Python accepts exactly one call and exact, unchanged identity arguments.
   No final JSON schema is attached to this phase.
3. Python executes its configured adapter once. `SourceRecord` validation checks
   bounded fields, unique record IDs, exact HTTPS host allowlists, source dates,
   timezone-aware retrieval time, and tool-extracted fact categories/statuses.
   Different source identities remain available for analysis, but cannot become
   findings. No URL provided by the model is fetched.
4. A separate generation receives normalized records and prior evidence, with no
   tools. Its bounded JSON schema contains reviewed IDs, conflict ID pairs, gaps,
   limitations, mismatch IDs, and a review of every input question. Each question
   has either an answer with supporting IDs or a specific remaining gap.
5. Python parses and validates the JSON again. Missing/duplicate/unknown reviewed
   IDs, fabricated mismatch IDs, invalid conflict references, unsupported answers,
   explicit final-decision fields, and model URLs/ISO dates in analysis are rejected.
   Availability/specification records cannot establish lifecycle conflicts.
6. One repair may use the original validated context plus a concise validation
   error. The rejected answer is not fed back as evidence. A second invalid answer
   fails closed, without evidence. Timeouts and transport failures are not retried.
7. Python creates every public `Evidence` field from the exact-subject source
   record, with a fresh Python evidence ID. It copies source metadata unchanged,
   including retrieval time and separate publication/effective dates. All valid
   exact-subject records survive a successful analysis. Public conflicts link to
   new or supplied evidence IDs; mismatches include the actual source identity and
   locator. Prior evidence is reviewed but not reissued as a new finding.

Python derives public unresolved questions from the validated remaining gaps.
There is deliberately no separate model-written unresolved-question list: live
Qwen testing showed it could contradict its own answered-question reviews.
Additional research gaps belong in `missing_information`. Empty searches receive
deterministic missing-information and unresolved-question messages even if the
model omits them. Tool/source limitations and differing explicit source lifecycle
statuses are preserved independently of the model's summaries.

Current budgets: 8 new records, 8 distinct prior records, 4 questions, 800 characters
per source claim, 240 per analysis note, 18,000 serialized context characters, one
source call, and at most three model calls (tool request, analysis, repair), plus
at most two PCN classification calls (classification, repair) when notices exist.
Oversized inputs or source batches fail explicitly; records are never silently
truncated. Qwen uses non-thinking mode, temperature 0.7, top-p 0.8, top-k 20,
repetition penalty 1.05, 1,000 tool-phase tokens and 1,600 final-phase tokens.
List uniqueness is checked in Python; the schema does not use `uniqueItems`.

Source adapters are trusted Python code, not plugins the model can register. Their
field extraction must be tested against provider responses before being approved.
The runtime validates structure, provenance and specified semantic invariants;
free-text analysis can still be mistaken. It is not a lifecycle verdict. Differing
status strings remain source disagreements for later assessment, not a Python
mapping to ACTIVE/NRND/EOL.

## PCN classification (`pcn_classifier.py`)

A source adapter may return change notices in `SourceBatch.notices`
(`PcnNotice`: a Python-owned `SourceRecord`, PCN number, title, details excerpt
of at most 2,000 characters and DigiKey's `PcnType`). The adapter above fills
it. The researcher then:

1. Validates the notices (at most 6, unique IDs, approved hosts) before any call.
2. Makes one separate classification call: `end_of_life`,
   `design_or_part_change`, `routine_change` or `unclear`, plus one quote.
   The model sees titles and excerpts only, never `PcnType`, links or dates.
3. Verifies each quote (R4): both sides normalized (NFKC, straight quotes, joined
   hyphenated line breaks, collapsed whitespace), 12–400 characters, not a known
   section heading, found case-sensitively in that notice's excerpt. One repair
   names each failing notice and its reason; answers already verified are kept.
   A notice still failing becomes `unclear` without a quote.
4. Applies the end-of-life guard (R6): a signal from `PcnType` or an excerpt
   keyword allows only `end_of_life` or `unclear`; any other answer becomes
   `unclear` with a conflict naming both sides. The model may raise to EOL.
   Keywords in a sentence that reinstates devices ("reinstate select devices
   originally notified as discontinued") are not a signal; the prompt asks for
   `unclear` on such notices.
   A notice without a document is kept only when `PcnType` signals EOL, and is
   `end_of_life` without a model call.
5. Reports (R10): EOL, design-change and unclear notices become records with a
   Python-written claim and then Evidence; routine ones are named in
   `limitations`. `pcn_classifications` links each one to its evidence ID.
   The analysis call reviews these records like any other and never sees
   notice text.

The notice title is load-bearing: in a live run without titles, Qwen called the
2025 NE555P die/datasheet change `routine_change` 3/3; with titles it was
correct 3/3.

## Outcomes

| Situation | Status | Result |
|---|---|---|
| Valid analysis, including an empty investigation | `complete` | Findings and explicit gaps |
| Valid analysis with a source failure | `partial` | Surviving findings, gaps and operational issue |
| Invalid required tool call or source record | `failed` | `value=None`, no evidence |
| Model timeout/transport error or failed repair | `failed` | `value=None`, no evidence |

Operational codes use the `evidence_researcher_` prefix: `timeout`,
`transport_failed`, `tool_call_invalid`, `source_invalid`, `output_invalid`,
`tool_failed`, `tool_timeout`, `not_configured`, or `failed`.
Input errors use `evidence_research_request_invalid`. Messages are fixed, never
raw exception text. A later model failure preserves earlier source failure issues.
The caller still carries the original lookup outcome separately to assessment.

## Repeatable checks

```powershell
python -m unittest discover -s tests -v
python -m mypy bom_scaffold scripts
git diff --check

# Opt-in: requires live Qwen and the local DigiKey configuration.
python -m scripts.lifecycle.smoke_evidence_researcher --base-url http://127.0.0.1:8000/v1 --repetitions 3

# Live Qwen with frozen YAGEO/DigiKey/LCSC records; no live source fetch.
python -m scripts.lifecycle.smoke_evidence_researcher --base-url http://127.0.0.1:8000/v1 --reference-case --repetitions 3

# Live NE555P with change notices (needs the DigiKey user login): at least 4 notices,
# the 2026 notice a verified design_or_part_change.
python -m scripts.lifecycle.smoke_evidence_researcher --pcn-case --repetitions 3
```

The reference fixture's timestamp is explicitly test data. It covers an exact
manufacturer specification, a distributor Active claim, and an unavailable
distributor listing. It must yield three findings, no false lifecycle conflict,
no identity mismatch, and a missing manufacturer declaration. The live source
case checks every returned evidence metadata field against the actual adapter
records, and verifies that the answered DigiKey-status question is not unresolved.
Optional `--output path.json` saves results and final analysis attempts, excluding
credentials and model reasoning traces.

Protocol references: [Qwen function calling](https://qwen.readthedocs.io/en/latest/framework/function_call.html),
[Qwen non-thinking mode](https://qwen.readthedocs.io/en/v3.0/getting_started/quickstart.html),
[vLLM strict tools](https://docs.vllm.ai/en/latest/features/tool_calling/), and
[vLLM structured output](https://docs.vllm.ai/en/stable/examples/features/structured_outputs/).
Reference sources: [YAGEO specification](https://www.yageogroup.com/download/specsheet/CC0402ZRY5V7BB104),
[DigiKey product](https://www.digikey.com/en/products/detail/yageo/CC0402ZRY5V7BB104/302781), and
[LCSC listing](https://www.lcsc.com/product-detail/C106209.html).
