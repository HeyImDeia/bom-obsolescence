# Evidence Researcher runtime

The public hook returns `Outcome[EvidenceResearchResult]`. The UI installs
`NimbleResearcher`; Python owns source calls, evidence, guards and final assessment.
Qwen's `EvidenceResearcher` remains available for historical replay. The Alternative
Finder uses Qwen independently.

## Configuration

```python
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.clients.digikey import DigiKeyClient
from bom_scaffold.clients.model_client import DecisionModelClient
from bom_scaffold.lifecycle.nimble_researcher import NimbleResearcher
from bom_scaffold.lifecycle.sources import DigiKeyLifecycleSources, DIGIKEY_SOURCE_HOSTS

client = DigiKeyClient.from_environment()
configure_evidence_researcher(NimbleResearcher(
    ask=DecisionModelClient.from_environment(),
    search=DigiKeyLifecycleSources(client),
    approved_hosts=DIGIKEY_SOURCE_HOSTS,
))
```

Share the DigiKey client between lookup and research so the cached change-notice
answer avoids a second quota call. The UI does this through `_default_digikey_client`.
Calling `configure_evidence_researcher(None)` makes invocation fail explicitly.
Invalid requests fail before source or model calls.

Nimble reads `NIMBLE_BASE_URL`, `NIMBLE_MODEL` and `NIMBLE_TIMEOUT_SECONDS`.
The Alternative Finder retains `VLLM_*`. Use the loopback SSH forwards in
[model-tunnel.md](../model-tunnel.md); `scripts/model_tunnel.ps1` forwards both ports.
Clients reject redirects, bound response size and have no hidden retries.
Warm a cold model before using the default 60-second Nimble request timeout.

The shared loader reads `~/.bom-obsolescence.env`; environment variables take
precedence. ProductDetails uses the DigiKey app login. Change notices use the user
login in `~/.bom-obsolescence-digikey-tokens.json`, overridable with
`DIGIKEY_TOKEN_FILE`. Refresh tokens rotate and are saved atomically.
`DIGIKEY_THREE_LEGGED_ACCESS_TOKEN` is a static manual override. Credentials never
enter prompts or the repository.

## Source and document contract

The adapter supports exact MPNs and DigiKey's US ProductDetails and change-notice
endpoints. It does not search manufacturer websites, arbitrary pages or attachments.
Manufacturer/LCSC reference fixtures are evaluation data.

| Requirement | Current behavior |
| --- | --- |
| Identity | Resolve duplicate MPNs by manufacturer. No unique match produces a limitation. Recognized manufacturer aliases retain the requested identity with a note; a different manufacturer remains a mismatch. |
| Notice list | Use the DigiKey part number from ProductDetails. Missing login adds a PCN coverage limitation. Other list errors make research partial. |
| Fetch limits | Only `https://mm.digikey.com`; no redirects; 10 seconds, 5 MB and 40 pages per document. Fetch at most 10 notices, newest DigiKey description date first. Name failures and omissions; continue with surviving notices. |
| Extraction | Lazy `pypdf` import. Missing dependency retains DigiKey records with a limitation. Recognize TI PCN, TI PDN and Microchip details sections. Remove the Change Type grid and whole PCN/PDN footer lines; end at a heading alone on its line. |
| Generic layouts | First 2,000 characters, no extracted dates, explicit limitation. |
| Dates | Publication from `PCN Date`, `PDN Date` or `Date:`; effective date from labeled ship dates. Never infer either from DigiKey's `PcnChangeDate`. Missing dates are null with a limitation. |
| Part coverage | Search full text. Exact MPN match needs no note. An alphanumeric family prefix of at least five characters or no match gets a limitation. Do not discard a notice for missing exact coverage. |
| Evidence budget | Eight new source records, including at most six notices after status/stock records. Sort by PDF date, newest first, undated last. Name omitted notices. |
| Provenance | PDF records have manufacturer authority, the manufacturer as publisher and the PDF locator. An unreadable/document-less EOL list entry survives as distributor evidence. |

The recorder can save every linked notice, while the production adapter uses these
smaller budgets. A newer routine notice does not cancel an older discontinuance.

## Nimble classification and quote selection

Python validates the request, source batch and notice identities, then calls the
approved adapter once. Each notice exposes only its title and excerpt to Nimble.
The four categories remain `end_of_life`, `design_or_part_change`,
`routine_change` and `unclear`. Links, dates and DigiKey's `PcnType` are
Python-owned and are excluded from the model state.

For each notice, Nimble chooses a category, then a supporting sentence from Python's
candidates. A `routine_change` or `unclear` answer is followed by one request with
four questions, `NIMBLE_TECHNICAL_FACTS`. Three are yes/no/unknown questions:
die or design change, specification change, and part-number or marking change.
The fourth asks what impact the notice states. A yes to any of the three makes the
notice `design_or_part_change`, because a "no form, fit or function impact"
statement does not cancel a real technical change. Impact is recorded nowhere and
cannot cancel a fact. The upgraded notice still needs its own design-change
quote and still meets the end-of-life guard below. Its note names the facts and
the original answer. Each quote request includes at most 25 sentences plus `none`.
Further requests compare group winners until one remains. Long notices can need
more than two calls. No quote leaves the notice unclear.

Normalize quotes and excerpts identically: NFKC, straight quotes, joined hyphenated
line breaks and collapsed whitespace. A quote must contain 12 to 400 characters,
match its own excerpt case-sensitively and differ from a known section heading.

The shared guard treats an EOL `PcnType` or excerpt keyword as a signal. Relevant
words include discontinuance, obsolete, end of life, last time buy and NRND.
A sentence reinstating discontinued devices is excluded from the keyword signal.
With a signal, only EOL or unclear survives; a change answer becomes unclear with a
conflict. The model can raise to EOL. A document-less EOL record requires no model
call. Preserve this guard when changing category or quote questions.

EOL, design-change and unclear notices become evidence with Python-written claims.
Routine notices appear in limitations. `pcn_classifications` links categories and
quotes to evidence IDs. Excerpts never enter public Evidence. Python preserves
source conflicts, identity mismatches, limitations and open questions; it does not
ask Nimble for tools, free-text analysis, metadata or a final lifecycle verdict.
Transport failures fail research explicitly; there is no Qwen fallback.

## Outcomes and assessment

| Situation | Outcome |
| --- | --- |
| Valid research, including an empty search | Complete, with findings and explicit gaps |
| Valid research with source failures | Partial, with surviving findings and operational issues |
| Invalid category choice or no usable supporting sentence | Notice becomes unclear |
| Invalid request/source record or model transport failure | Failed, no research value |

Input errors use `evidence_research_request_invalid`. Runtime issues use the
`evidence_researcher_` prefix and fixed messages, without raw exception text.
Earlier source failures survive a later model failure.

`assess_lifecycle` returns partial if lookup or research is partial. Deliberately
skipped research after a complete lookup can still yield a complete assessment.
`research_if_needed` skips only a complete, issue-free lookup with one clean Active
record and no EOL/discontinued flag, last-buy date or change notice.
`lookup_lifecycle(include_notices=False)` is a light check: no PCN quota call or
user login; it is partial with `digikey_pcn_skipped`, skips research with
`research_light_check` and states that change notices were not checked.

## Retained Qwen runner

Historical Qwen replay requires one strict approved-source tool request with exact
identity arguments, one separate JSON analysis and at most one repair. Python
executes the adapter and rejects invented IDs, unsupported answers, invalid conflict
pairs, mismatches, final-decision fields and model URLs/dates in analysis.
Prior evidence is reviewed rather than reissued. PCN classification has a separate
call and one possible quote repair; verified notices survive another notice's failure.

Its budgets are eight new records, eight distinct prior records, four questions,
800 characters per source claim, 240 per analysis note and 18,000 serialized context
characters. There are at most three tool/analysis calls plus two PCN calls.
Oversized inputs fail rather than silently truncate. Qwen uses non-thinking mode,
temperature 0.7, top-p 0.8, top-k 20, repetition penalty 1.05, and tool/final token
limits of 1,000/1,600. These are historical replay details, not Nimble settings.

The September live tests found a reinstatement false alarm on `LM386N-1/NOPB`,
broad guard matches and request-size issues. Python's fixes have offline coverage.
Reinstatement remains a regression case; the October Qwen replay still disagreed
with the oracle on it. Issue wording and incomplete generic-layout coverage remain
limitations. Source calls consume DigiKey's 50-call change-notice window.
