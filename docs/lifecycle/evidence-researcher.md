# Evidence Researcher runtime

`lifecycle.invoke_evidence_researcher(request)` keeps the public
`Outcome[EvidenceResearchResult]` contract. `contracts.py` only gains the proposed
`pcn_classifications` field (see [coordination](../coordination.md)) and
`assess_lifecycle` remains a separate, unimplemented step.

## Configure once in the Python application

```python
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.lifecycle.digikey import DigiKeyClient
from bom_scaffold.lifecycle.evidence_researcher import EvidenceResearcher, OpenAICompatibleClient
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources, DIGIKEY_SOURCE_HOSTS

configure_evidence_researcher(EvidenceResearcher(
    transport=OpenAICompatibleClient("http://127.0.0.1:8000/v1"),
    search=DigiKeyLifecycleSources(DigiKeyClient.from_environment()),
    approved_hosts=DIGIKEY_SOURCE_HOSTS,
))
result = invoke_evidence_researcher(request)
```

Use an SSH-forwarded loopback address for Lightning; the model server need not be
public. `OpenAICompatibleClient` accepts an optional API key and request timeout.
It uses the standard library, rejects redirects, limits response size, and has no
hidden retries. A callable transport and source adapter can be injected for tests.
Clearing configuration with `configure_evidence_researcher(None)` makes invocation
fail explicitly. Invalid requests fail before any model or source call.

The first production adapter supports exact MPN identities and DigiKey's US
ProductDetails endpoint. It uses the existing private DigiKey configuration,
including `~/.bom-obsolescence.env`; credentials never enter a model prompt.
Product lookups always use the app login (`DIGIKEY_CLIENT_SECRET`,
`DIGIKEY_ACCOUNT_ID`). PCN lookups use the stored user login in
`~/.bom-obsolescence-digikey-tokens.json` (override with `DIGIKEY_TOKEN_FILE`;
never inside the repository), refreshed automatically with the rotated refresh
token saved atomically. `DIGIKEY_THREE_LEGGED_ACCESS_TOKEN` still works as a
static, non-refreshing override for manual tests. It extracts status and inventory into separate records. It does not search PCNs,
manufacturer notices, arbitrary pages, or PDFs. Those coverage limits are returned
in the result. The manufacturer/LCSC reference records below are evaluation data,
not additional production adapters.

## Trust boundary and budgets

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
of at most 2,000 characters and DigiKey's `PcnType`). The adapter that fills it
(PRD R1–R3, R7–R9, R12) is not written yet. The researcher then:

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
python -m scripts.smoke_evidence_researcher --base-url http://127.0.0.1:8000/v1 --repetitions 3

# Live Qwen with frozen YAGEO/DigiKey/LCSC records; no live source fetch.
python -m scripts.smoke_evidence_researcher --base-url http://127.0.0.1:8000/v1 --reference-case --repetitions 3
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
