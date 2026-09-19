# What each component exchanges

Use these handoffs while coding. [Contracts](contracts.md) define fields. Student 2's functions are implemented on `bom-ingestion`; the other linked functions currently raise **NotImplementedError**.

**Shared rules:** validate inputs and agent replies; preserve original locations, exact identities, evidence references and source/retrieval dates. Carry operational failures, uncertainty, gaps and unanswered questions to the report. A completed investigation may conclude unknown. Python checks remain authoritative; AI explanations cannot reverse a failed required check. No assessment is engineering approval.

## coordinate_bom — [integration.py](../bom_scaffold/integration.py)
- **Purpose:** control the future Python workflow.
- **Receives:** file reference and AssessmentContext collected by Student 1 using Student 5's requirements.
- **Returns:** RunResult.
- **Must preserve:** every handoff, evidence and partial result; validate agent output and control tool/API calls.
- **Can fail when:** a component/tool/AI reply is unusable.
- **Owner:** 1, application and integration.
- **Next component:** steps below, then reporting and the application interface.

## ingest_bom — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** read a supported BOM.
- **Receives:** file reference.
- **Returns:** Outcome[list[BomLine]].
- **Must preserve:** raw cells, headers, column roles with confidence and locations; locate rejected input.
- **Can fail when:** input is unreadable, malformed or unsupported.
- **Owner:** 2.
- **Next component:** identity preparation; Student 1 displays input issues.

## prepare_identity — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** identify an original line's part.
- **Receives:** BomLine (with column_roles when available) and known evidence.
- **Returns:** Outcome[IdentityResult].
- **Must preserve:** observed values, alternatives and reasons; select only justified identities; use only accepted column roles and explain maybe roles.
- **Can fail when:** identifiers are ambiguous, missing or unsupported.
- **Owner:** 2; candidate identities belong to 4.
- **Next component:** lifecycle lookup for resolved parts; explain blocked work otherwise.

## apply_identity_mismatches — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** record identity mismatches the Evidence Researcher reports for an original part.
- **Receives:** Outcome[IdentityResult], mismatches (list of text) and a reporter label.
- **Returns:** a new Outcome[IdentityResult]; a resolved identity becomes ambiguous with its candidate kept.
- **Must preserve:** the input outcome unchanged; every mismatch as an issue.
- **Can fail when:** the identity outcome is malformed.
- **Owner:** 2; Student 1 calls it after Student 3. Candidate mismatches go to 4.
- **Next component:** assembly; no lifecycle lookup without a selection.

## lookup_subject — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** say what Student 3 may look up for a line.
- **Receives:** Outcome[IdentityResult].
- **Returns:** PartIdentity or None: the selected MPN for resolved lines; the MPN with namespace None for lines ambiguous only because the manufacturer is not observed.
- **Owner:** 2; used by 1. MPN-only lookup is proposed by Student 2, pending Student 3's agreement.

## confirm_manufacturer — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** use the manufacturer named in Student 3's lookup evidence after an MPN-only lookup.
- **Receives:** Outcome[IdentityResult] and Student 3's Outcome[list[Evidence]] (manufacturer in subject.namespace).
- **Returns:** a new Outcome[IdentityResult]: resolved for exactly one manufacturer of the exact MPN; ambiguous for several or none.
- **Must preserve:** the input outcome unchanged; the source evidence of the manufacturer.
- **Owner:** 2; Student 1 calls it after Student 3's lookup.

## declared_fields — [ingestion.py](../bom_scaffold/ingestion.py)
- **Purpose:** give the original line's declared values (package, value, description…) by accepted column role.
- **Receives:** BomLine.
- **Returns:** dict of field → raw cell text (None for an empty cell; absent when no accepted column).
- **Must preserve:** raw text; nothing parsed or guessed.
- **Owner:** 2; used by 1/5 for AssessmentContext.
- **Details:** [BOM ingestion I/O contract](bom-ingestion-io-contract.md).

## lookup_lifecycle — [lifecycle.py](../bom_scaffold/lifecycle.py)
- **Purpose:** Python performs standard provider lookup.
- **Receives:** resolved PartIdentity.
- **Returns:** Outcome[list[Evidence]].
- **Must preserve:** exact subject correspondence and dated sources.
- **Can fail when:** access fails or coverage is absent; distinguish those cases.
- **Owner:** 3.
- **Next component:** Evidence Researcher for gaps/conflicts, otherwise lifecycle assessment.

## invoke_evidence_researcher — [lifecycle.py](../bom_scaffold/lifecycle.py)
- **Purpose:** investigate what credible sources establish about this component.
- **Receives:** EvidenceResearchRequest: identity, lookup, evidence and questions.
- **Returns:** Outcome[EvidenceResearchResult].
- **Must preserve:** sources, conflicts, missing information, limitations and identity mismatches; never invent facts.
- **Can fail when:** tools/model fail or output is invalid.
- **Owner:** 3; Python coordination by 1.
- **Next component:** lifecycle assessment; mismatches return to 2 for originals or 4 for candidates.

## assess_lifecycle — [lifecycle.py](../bom_scaffold/lifecycle.py)
- **Purpose:** Python interprets and retains lifecycle findings.
- **Receives:** subject, lookup outcome and research outcome.
- **Returns:** Outcome[LifecycleResult].
- **Must preserve:** research questions/limitations and lookup errors in final issues/explanations.
- **Can fail when:** evidence conflicts, is insufficient or unsupported; unknown can be a completed conclusion.
- **Owner:** 3, for originals and candidates.
- **Next component:** replacement research when needed, or assembly; candidate findings go to 5.

## invoke_alternative_finder — [alternatives.py](../bom_scaffold/alternatives.py)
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
- **Can fail when:** requirements/data are missing or category unsupported. Missing is not a confirmed mismatch.
- **Owner:** 5 defines rules and checks units/conditions/scope.
- **Next component:** Alternative Finder explanation if useful, then assembly. Only Student 5 can justify a recheck from new evidence.

## assemble_run — [integration.py](../bom_scaffold/integration.py)
- **Purpose:** combine results.
- **Receives:** run ID, input reference, ingestion outcome and PartResults.
- **Returns:** RunResult.
- **Must preserve:** each accepted line and candidate outcome, rejected positions, evidence and all issues; no dangling IDs.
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
