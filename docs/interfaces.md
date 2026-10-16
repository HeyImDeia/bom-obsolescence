# What each component exchanges

Use these handoffs while coding. [Contracts](contracts.md) define fields. Students 2 and 3 have implemented their functions on `integration`; some other linked functions remain **NotImplementedError** stubs.

**Shared rules:** validate inputs and agent replies; preserve original locations, exact identities, evidence references and source/retrieval dates. Carry operational failures, uncertainty, gaps and unanswered questions to the report. A completed investigation may conclude unknown. Python checks remain authoritative; AI explanations cannot reverse a failed required check. No assessment is engineering approval.

## coordinate_bom — [integration.py](../bom_scaffold/integration.py)
- **Purpose:** control the original-part Python workflow, one BOM line at a time.
- **Receives:** file reference and AssessmentContext collected by Student 1 using Student 5's requirements.
- **Returns:** RunResult.
- **Current path:** `ingest_bom` → `prepare_identity` → `lookup_subject` →
  `lookup_lifecycle(..., include_notices=False)` → `research_if_needed` →
  `assess_lifecycle` → `assemble_run`. The context scope is fixed to
  `replacement`; requirements and the user's source notes are retained.
- **Vendor product links (experimental):** a line that did not resolve but
  carries a product-URL cell goes to `_resolve_from_vendor_url` first. The page
  is fetched (`sources/fetch.py`: browser headers, robots, a per-host delay and
  a SQLite cache), the product name is read from its metadata
  (`sources/identify.py`), and the name is matched against DigiKey
  (`sources/resolve.py`), narrowing the search until something matches. A match
  sets `state: "resolved"` with a low `confidence` on the selected identity and
  a `vendor_name_match` issue, so the line is looked up but reads as proposed.
  No match leaves the line unresolved with the page's name and URL as evidence
  and a `vendor_page_no_mpn` issue. The keyword `vendor_sources` replaces the
  page reader and the catalogue client, for tests; by default one fetcher and
  W3's own DigiKey client are built on first use, so a run with no links builds
  neither.
- **Alternatives (#20):** a line whose identity is resolved, has no reported
  identity mismatch and whose `risk_level` is High or Medium goes to
  `invoke_alternative_finder`; at most 3 candidates are kept (more give
  `alternatives_capped`). The top-ranked candidate gets the full lifecycle
  check (`include_notices=True`, research if needed); the others get the light
  check (no PCN call, no Evidence Researcher). `check_candidate` checks each.
  A candidate passes when it is technically `compatible`, not `unavailable`
  and not itself High risk. When none passes, a candidate with no check
  passed or failed (an Unchecked Candidate: no requirements, or no published
  data) is kept as found but not checked, with one `alternatives_unchecked`
  issue on the line saying why. For the candidates that went through checks,
  the Alternative Finder's near-miss pass runs once and each explanation is
  carried as a candidate-scoped `alternatives_near_miss` issue (with
  `alternatives_none_passed` on the line); finder questions and gaps become
  `alternatives_question` / `alternatives_missing_information` issues.
  Unknown risk gives `alternatives_flagged_unknown_risk` and no search; Low
  and unresolved lines give `alternatives_not_attempted`. The keyword
  `alternative_finder` replaces W4's entry point, for tests.
- **Stopped services (#23):** each run has its own `ServiceGuard`. A guarded
  call (manufacturer lookup, lifecycle lookup, research run, one Alternative
  Finder pass) counts at most one failure per service, read from its issue
  codes: unreachable, timed out, login refused or out of quota
  (`digikey_rate_limited`, `nexar_quota_exceeded`, `model_unavailable`,
  `evidence_researcher_transport_failed`, ...). Answers such as `digikey_no_record`
  or an invalid model reply, and missing configuration, do not count. After
  two failures the service is not called again in that run; each line that
  needed it gets a `service_unavailable` issue naming the service and its last
  error, and the run gets a `service_stopped` issue and ends `partial`. The
  services are DigiKey, DigiKey change notices (a failing PCN call turns later
  full checks into light checks, product lookups continue), Nexar, the model,
  and each retail host read for a product link -- a host that refuses us stops
  being asked without stopping the other hosts. Without DigiKey a line gets no
  lookup (`not_attempted`) and no replacement search; without the model research
  is skipped (the lifecycle becomes `partial`) and the Alternative Finder is not
  called. The default finder is still called without Nexar; an injected
  `alternative_finder` cannot have a source withheld. The next run starts with
  no failures.
- **Must preserve:** every handoff, evidence and partial result; validate agent output and control tool/API calls.
- **Can fail when:** a component/tool/AI reply is unusable.
- **Owner:** 1, application and integration.
- **Next component:** steps below, then reporting and the application interface.

## ingest_bom — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** read a supported BOM.
- **Receives:** file reference.
- **Returns:** Outcome[list[BomLine]].
- **Must preserve:** raw cells, headers, column roles with confidence and locations; locate rejected input.
- **Can fail when:** input is unreadable, malformed or unsupported.
- **Owner:** 2.
- **Next component:** identity preparation; Student 1 displays input issues.

## prepare_identity — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** identify an original line's part.
- **Receives:** BomLine (with column_roles when available) and known evidence.
- **Returns:** Outcome[IdentityResult].
- **Must preserve:** observed values, alternatives and reasons; select only justified identities; use only accepted column roles and explain maybe roles. Part numbers the BOM lists as approved alternates go in the optional approved_alternates, never in selected.
- **Can fail when:** identifiers are ambiguous, missing or unsupported.
- **Owner:** 2; candidate identities belong to 4.
- **Next component:** lifecycle lookup for resolved parts; explain blocked work otherwise.

## apply_identity_mismatches — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** record identity mismatches the Evidence Researcher reports for an original part.
- **Receives:** Outcome[IdentityResult], mismatches (list of text) and a reporter label.
- **Returns:** a new Outcome[IdentityResult]; a resolved identity becomes ambiguous with its candidate kept.
- **Must preserve:** the input outcome unchanged; every mismatch as an issue.
- **Can fail when:** the identity outcome is malformed.
- **Owner:** 2; Student 1 calls it after Student 3. Candidate mismatches go to 4.
- **Next component:** assembly; no lifecycle lookup without a selection.

## lookup_subject — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** say what Student 3 may look up for a line.
- **Receives:** Outcome[IdentityResult].
- **Returns:** PartIdentity or None: the selected MPN for resolved lines; the MPN with namespace None for lines ambiguous only because the manufacturer is not observed, or the part number was found in the description, value or product-URL cell.
- **Owner:** 2; used by 1. MPN-only lookup is proposed by Student 2, pending Student 3's agreement.

## confirm_manufacturer — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** use the manufacturer named in Student 3's lookup evidence after an MPN-only lookup.
- **Receives:** Outcome[IdentityResult], Student 3's Outcome[list[Evidence]] (manufacturer in subject.namespace) and, optionally, the BomLine.
- **Returns:** a new Outcome[IdentityResult]: resolved for exactly one manufacturer of the exact MPN, or for several when exactly one matches a manufacturer named in the line or hinted by an MPN prefix rule; otherwise ambiguous.
- **Must preserve:** the input outcome unchanged; the source evidence of the manufacturer.
- **Owner:** 2; Student 1 calls it after Student 3's lookup.

## declared_fields — [ingestion.py](../bom_scaffold/bom/ingestion.py)
- **Purpose:** give the original line's declared values (package, value, description…) by accepted column role.
- **Receives:** BomLine.
- **Returns:** dict of field → raw cell text (None for an empty cell; absent when no accepted column).
- **Must preserve:** raw text; nothing parsed or guessed.
- **Owner:** 2; used by 1/5 for AssessmentContext.
- **Details:** [BOM ingestion I/O contract](bom-ingestion-io-contract.md).

## DigiKeyClient — [digikey.py](../bom_scaffold/clients/digikey.py)

- **Purpose:** one provider client shared by lifecycle lookup and alternative discovery.
- **Owns:** product details, duplicate-product handling, substitutions, keyword search and filter options; change notices use the adjacent stored-login support in `digikey_tokens.py`.
- **Must preserve:** simple keyword search is the default call shape, and provider errors keep their stable issue codes.

## OpenAICompatibleClient — [model_client.py](../bom_scaffold/clients/model_client.py)

- **Purpose:** Qwen/vLLM HTTP client for the Alternative Finder. The historical Qwen Evidence Researcher remains available to benchmark scripts.
- **Configuration:** `VLLM_BASE_URL`, `VLLM_MODEL`, `VLLM_API_KEY`, and `VLLM_TIMEOUT_SECONDS`; `from_environment()` reads this set once for either role. Like the DigiKey and Nexar clients and the W4 cache path, it gets them from `~/.bom-obsolescence.env` through the one loader in [settings.py](../bom_scaffold/settings.py); real environment variables win.
- **Receives:** an OpenAI-compatible chat payload, or messages plus a strict JSON schema through `complete_json`.
- **Returns:** the raw response envelope for the Evidence Researcher, or decoded JSON for the Alternative Finder.
- **Must preserve:** one request at a time, no automatic retries, non-thinking mode for structured calls, bounded responses, loopback-only plain HTTP, and credentials excluded from errors and representations.
- **Owner:** shared infrastructure; prompts, repair, validation, and caching remain in their role modules.

## DecisionModelClient — [model_client.py](../bom_scaffold/clients/model_client.py)

- **Purpose:** Nimble/Ollama HTTP client for the runtime Evidence Researcher.
- **Configuration:** `NIMBLE_BASE_URL`, `NIMBLE_MODEL`, and `NIMBLE_TIMEOUT_SECONDS`; the same settings loader reads these independently of `VLLM_*`. Defaults are loopback port 11434, model `nimble`, and 60 seconds per request.
- **Receives:** a notice state and named choice questions through `/v1/systemone`.
- **Returns:** answers by question name. Invalid envelopes and transport failures produce operational errors.
- **Must preserve:** loopback-only plain HTTP, bounded responses and typed choices. Python owns sources, sentence candidates, the end-of-life guard and final lifecycle risk. Quote selection sends one group of at most 25 sentences per request, plus a `none` choice, then compares the group winners.
- **Next component:** `NimbleResearcher`, installed by `ui_server.configure_research`. No automatic fallback to Qwen.

## lookup_lifecycle — [lifecycle/](../bom_scaffold/lifecycle/__init__.py)
- **Purpose:** Python performs standard provider lookup.
- **Receives:** resolved PartIdentity; optional keyword `include_notices` (a `bool`, default `True`).
- **Returns:** Outcome[list[Evidence]].
- **Light check:** `lookup_lifecycle(subject, include_notices=False)` makes no change-notice (PCN) request, so it spends none of the 50-per-window notice quota and needs no DigiKey user login. It records the issue `digikey_pcn_skipped` (which makes the outcome `partial`), `research_if_needed` then skips the Evidence Researcher, and `assess_lifecycle` ends the result's explanation with "change notices not checked". The default (`True`) behaves exactly as before.
- **Must preserve:** exact subject correspondence and dated sources.
- **Can fail when:** access fails or coverage is absent; distinguish those cases.
- **Owner:** 3.
- **Next component:** Evidence Researcher for gaps/conflicts, otherwise lifecycle assessment.

## invoke_evidence_researcher — [lifecycle/](../bom_scaffold/lifecycle/__init__.py)
- **Runtime:** [configuration, validation, limits and live checks](lifecycle/evidence-researcher.md).
- **Purpose:** investigate what credible sources establish about this component.
- **Receives:** EvidenceResearchRequest: identity, lookup, evidence and questions.
- **Returns:** Outcome[EvidenceResearchResult].
- **Must preserve:** sources, conflicts, missing information, limitations and identity mismatches; never invent facts.
- **Can fail when:** tools/model fail or output is invalid.
- **Owner:** 3; Python coordination by 1.
- **Next component:** lifecycle assessment; mismatches return to 2 for originals or 4 for candidates.

## needs_research / research_if_needed — [lifecycle/](../bom_scaffold/lifecycle/__init__.py)
- **Purpose:** run the model only when Python cannot already answer.
- **needs_research(lookup):** returns the researcher's questions, or `[]` when the lookup is complete, has no issues and holds a single clean Active status (no end-of-life or discontinued flag, no last-buy date, change notices checked and none listed). Any other status, no record, a failed or partial lookup, or a listed notice returns the questions.
- **research_if_needed(subject, lookup):** calls `invoke_evidence_researcher` when there are questions; otherwise returns `not_attempted` with the issue `research_not_needed`, which `assess_lifecycle` treats as complete when the lookup was complete.
- **Light check:** a lookup carrying `digikey_pcn_skipped` gets no questions at all — its unchecked notices would otherwise send every part to the model — and `research_if_needed` returns `not_attempted` with the issue `research_light_check`.

## assess_lifecycle — [lifecycle/](../bom_scaffold/lifecycle/__init__.py)
- **Purpose:** Python interprets and retains lifecycle findings.
- **Receives:** subject, lookup outcome and research outcome; optional keyword `today` (a `date`, default today's UTC date) against which last buy/ship dates are checked.
- **Returns:** Outcome[LifecycleResult]; an EOL part whose last buy or last ship date has passed is OBSOLETE, and the date appears in the risk summary. Status is `complete` only when both inputs are complete (or the lookup is complete and research was skipped as `not_attempted`); any failed or `partial` input makes it `partial`, both failed `failed`.
- **Must preserve:** research questions/limitations and lookup errors in final issues/explanations. Bare field names the model lists as gaps (`lifecycle_status`) and gaps that repeat a lookup issue's message are dropped; the lookup issue itself is kept.
- **Can fail when:** evidence conflicts, is insufficient or unsupported; unknown can be a completed conclusion.
- **Owner:** 3, for originals and candidates.
- **Next component:** replacement research when needed, or assembly; candidate findings go to 5.

## invoke_alternative_finder — [alternatives.py](../bom_scaffold/alternatives/finder.py)
- **Purpose:** research candidates, specifications, availability and explanations.
- **Receives:** AlternativeSearchRequest; optional existing candidates/checks for later explanation.
- **Returns:** Outcome[AlternativeSearchResult].
- **Must preserve:** candidate IDs, sources, differences, missing information and near misses; no overridden checks.
- **Can fail when:** sources/model fail or scope lacks coverage. Empty completed search differs from failure.
- **Owner:** 4.
- **Next component:** Student 5's checks. The same role may explain results afterward; new candidates require checks.

## check_candidate — [assessment.py](../bom_scaffold/assessment.py)
- **Purpose:** Python performs agreed exact/numeric comparisons on reliable data.
- **Receives:** candidate, context, evidence and Student 3's candidate lifecycle outcome.
- **Returns:** Outcome[CandidateAssessment].
- **Must preserve:** passed/failed/unknown checks; separate technical fit, availability and lifecycle.
- **Requirements (#21):** W5 owns the keys in `REQUIREMENTS` (`requirement_options()` gives the UI `{key, label}` pairs). `supply_voltage_range` and `temperature_range` compare ranges (DigiKey's `~` form included); `package` compares the package W4's specification records list (`<publisher> lists Supplier Device Package = "8-SOIC"`, `Package / Case`, Octopart's `Case/Package`) or a free-text `package SOIC-8` claim. Equal packages pass; different values fail only when one source lists both parts under the same field; anything else, including a missing value, is unknown. Any other requirement goes to `checks_not_run` as not checked automatically.
- **Can fail when:** requirements/data are missing or category unsupported. Missing is not a confirmed mismatch.
- **Owner:** 5 defines rules and checks units/conditions/scope.
- **Next component:** Alternative Finder explanation if useful, then assembly. Only Student 5 can justify a recheck from new evidence.

## assemble_run — [integration.py](../bom_scaffold/integration.py)
- **Purpose:** combine results.
- **Receives:** run ID, input reference, ingestion outcome and PartResults.
- **Returns:** RunResult.
- **Must preserve:** each accepted line and candidate outcome, rejected positions, evidence and all issues; no dangling IDs.
- **Status:** unsupported/failed ingestion determines the run directly; all
  original-part paths failing makes the run failed; a mixture of completed and
  incomplete paths, an unresolved identity, partial ingestion, an assembly
  inconsistency, or a `run_issues` entry (a stopped service) makes it
  partial; otherwise it is complete.
- **Evidence integrity:** missing evidence references are removed and recorded
  as the run-level `evidence_reference_missing` issue rather than left dangling.
- **Can fail when:** component data disagrees or is missing.
- **Owner:** 1.
- **Next component:** report generation.

## render_report — [reporting.py](../bom_scaffold/reporting.py)
- **Purpose:** Python creates the report.
- **Receives:** RunResult and chosen format name.
- **Returns:** Outcome[str | bytes].
- **Must preserve:** line/source links, findings, uncertainty, near misses, failures and limits.
- **Can fail when:** format is unsupported or rendering fails; no successful blank report.
- **Owner:** 5.
- **Next component:** Student 1's application displays/delivers it.

Exactly two runtime roles exist: Evidence Researcher and Alternative Finder. Student AI coding help is separate. Everyone tests their component and connects real handoffs. This scaffold implements no UI, agent, call, orchestration, storage or business logic. D10 ERP and D11 formal approval/audit remain deferred.
