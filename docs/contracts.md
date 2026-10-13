# Shared data reference

A contract is a dictionary shape teammates agree to exchange. [contracts.py](../bom_scaffold/contracts.py) is the field/type reference (v1, Python 3.11+); it implements no validation. Student numbers follow the [README](../README.md).

**Every field listed below is required unless labeled optional.** None means unknown. Empty lists do not prove absence; explain gaps through Issue/Outcome. Producers validate their output; consumers validate before use.

## Rules to preserve

- Keep raw BOM cells/locations separate from resolved identities. An MPN belongs to a manufacturer; a distributor identifier belongs to its distributor. Do not silently change suffixes or identities.
- Source publication/effective dates differ from retrieval time. Unknown source dates remain None; retrieved_at uses ISO 8601 with timezone.
- Preserve conflicting claims, limitations and unresolved questions. Network/tool/AI failures are operational issues, not lifecycle evidence.
- Missing specifications mean unknown checks, not confirmed mismatches. Technical suitability, availability and lifecycle stay separate. AI cannot override a failed required Python check. Assessments are never engineering approval.
- IDs link records within a run. Every evidence reference must resolve in carried evidence or PartResult.evidence; matching IDs must match content. Keep one part result per accepted line and one assessment outcome per candidate.

## Input and identity

### BomLine
Original line. Fields: line_id, source_file, source_location, raw_cells; **optional:** headers, column_roles. **2 → 1/2/5.** Headers and column_roles align with cells. Locate rejected input in issues; disclose when only a corpus row is known. Formats and location notation: [BOM ingestion notes](bom-ingestion-notes.md).

### ColumnRole
*Agreed and merged into the shared contracts ([notes](bom-ingestion-notes.md#1-contract-change-proposal)).* What one column holds, as decided by the column mapper for the whole file. Fields: field, confidence, status, method, reason. **2 → 2 (prepare_identity), 1 (display).** Status: accepted (confidence ≥ 0.80) or maybe (0.60–0.79); below 0.60 the column_roles entry is None. Only accepted roles may support identities; maybe roles are shown in explanations only.

### PartIdentity
One identifier, not a resolution verdict. Fields: kind (mpn/distributor/other), value, namespace (nullable issuer); **optional:** confidence. **2 originals / 4 candidates → all.** Competing identities stay separate; no invented identifier for a blank input. *Proposed (experimental, W1):* confidence is set only by the vendor-link path, where a retail page's name was matched against DigiKey's catalogue rather than a part number observed; 0.3-0.6, and absent for every identity that came from the BOM or a lookup ([decisions](decisions.md)). It describes the identity record, not the part, so `lookup_subject_for` strips it before the identity reaches a lookup or a model request. Open: naming conventions.

### IdentityResult
Resolution of an original line. Fields: line_id, observed, candidates, selected (nullable), state, explanation, evidence_ids; **optional:** approved_alternates. **2 → 1/3/4/5.** State: resolved/ambiguous/unresolved/unsupported. Only resolved selects a justified candidate. *Proposed by Student 2, pending Students 1 and 3:* an ambiguous identity whose only doubt is the missing manufacturer may be looked up by MPN alone and resolved from the manufacturer in the lookup evidence ([I/O contract](bom-ingestion-io-contract.md#5-helpers)). *Proposed (W2 → W1/W5):* approved_alternates lists the part numbers the BOM itself gives as accepted substitutes for the line (kind mpn, namespace the canonical paired manufacturer or null); they never change state or selected, are never looked up, and the report shows them as one line without a lifecycle verdict ([decisions](decisions.md)). Agents report mismatches to 2 for originals or 4 for candidates. Open: resolution evidence/method.

## Evidence and conclusions

### Evidence
One source-backed claim. Fields: evidence_id, subject, claim, source_locator, publisher (nullable), retrieved_at, published_on (nullable), effective_on (nullable), limitations. **2/3/4 → all.** Locator identifies a URL/document/page. Explain uncertain subject matches and missing dates; keep conflicts as separate claims. Open: sources/freshness/structured specifications.

### LifecycleResult
Python's lifecycle interpretation. Fields: subject, state, lifecycle_label (nullable), risk_level, risk_summary, explanation, evidence_ids; **optional:** ai_evidence_ids, pcn_classifications. **3 → 1/4/5.** State: known/unknown/conflicting/unsupported. Known labels need evidence; risk can remain unassessed. *Agreed (W3 → W1/W5):* risk_level is required and is Low/Medium/High/Unknown, decided by Python in `assess_lifecycle` from the evidence, never by an agent; risk_summary keeps its `"<Level>: <sentence>"` prefix for readability, but consumers read risk_level. *Proposed (#22, W3 → W1/W5):* ai_evidence_ids lists the cited evidence the Evidence Researcher found, and pcn_classifications the change-notice classifications that fed risk_level, so reports can mark what the AI contributed ([decisions](decisions.md)). Preserve lookup/research problems in enclosing issues. Open: labels/risk rules.

### AssessmentContext
Application requirements and scope. Fields: scope, requirements, source_notes. **5 defines; 1 collects from user → 4/5/1.** Identify supplied requirements and assumptions. Missing/conflicting requirements limit conclusions. *Agreed (#21, W5 → W1):* requirements holds W5's keys from `assessment.REQUIREMENTS` — `supply_voltage_range`, `temperature_range`, `package` — each with a label the UI shows (served by the UI server's `GET /api/config`); the UI sends the keys. Any other text (typed by hand, or a phrase saved by an earlier run) is carried and reported as not checked automatically, never passed or failed. Availability is not a requirement: it is always checked and reported as availability_status. Open: category-specific requirements.

### ReplacementCandidate
A possible replacement. Fields: candidate_id, original, proposed, reason, specifications, evidence_ids. **4 → 1/3/5.** Specifications are Evidence records with correct subjects; missing ones stay absent. This is not approval. Open: sources/categories/discovery.

### CandidateAssessment
Python checks plus supported explanation. Fields: candidate_id, technical_status, availability_status, checks_passed, checks_failed, checks_unknown, explanation, missing_information, limitations, evidence_ids, lifecycle; **optional:** checks_not_run. **5 → 1/4/5.** *Agreed (#21):* checks_not_run holds one `"<requirement>: not checked automatically"` note per requirement with no rule; these never affect technical_status, which comes from the ruled checks only (no ruled requirement means undetermined). Absent in runs saved before #21. Technical: compatible/incompatible/undetermined/unsupported. Availability: available/unavailable/unknown/not_checked. Check notes identify comparison/result. Lifecycle carries 3's outcome, including not_attempted if appropriate. Availability needs dated evidence. Alternative Finder may explain but cannot reverse checks. Open: exact rules/units/conditions; compatibility applies only within declared scope.

## Problems and completion

### Issue
A visible problem. Fields: kind, code, message, scope; **optional:** source_location, evidence_ids. **All → all.** Kind: input/uncertainty/unsupported/operational. Scope identifies step and line/candidate/run. Explain impact; several issues can coexist. Open: codes/location syntax.

### Outcome
A step's answer and problems. Fields: status, value (nullable), issues, evidence. **All → all.** New evidence belongs here, including evidence from agents; repeated records must agree.

| Status | Value and meaning |
|---|---|
| complete | Non-null; work finished, but conclusion can still be unknown. |
| partial | Non-null; useful but incomplete, explained in issues. |
| failed | None; no usable answer, with issues. |
| unsupported | None; outside coverage, with an issue. |
| not_attempted | None; did not run, with a reason. |

Open: wrapper detail. These names do not prescribe retries or scheduling.

## Two runtime agent exchanges

### EvidenceResearchRequest
Python's lifecycle research question. Fields: subject, lookup, known_evidence, questions. **1/3 → Evidence Researcher (3).** Subject is resolved; lookup is Outcome[list[Evidence]], including failures. Missing/conflicting information becomes explicit questions. Open: prompts/tools/research limits.

### EvidenceResearchResult
Researcher's structured reply. Fields: findings, conflicts, missing_information, limitations, unresolved_questions, identity_mismatches; **optional:** pcn_classifications. **Evidence Researcher (3) → Python 3/1 → reporting 5.** Findings are Evidence records. Python validates and carries every meaningful gap/conflict/mismatch/question into final issues/explanations. No silent identity edits. Open: detail of questions/conflicts.

### PcnClassification
One reported manufacturer change notice, in typed form rather than buried in a claim string. Fields: evidence_id, category, quote (nullable); **optional:** reason. **3 → 1/5.** *Agreed (W3 → W1).* Category: end_of_life/design_or_part_change/unclear. evidence_id points at the matching finding; quote is None when it could not be verified or the notice had no document. Routine changes are not listed, only named in limitations. reason is set only when category is `unclear` and says why: eol_signal (Python found an end-of-life word, and it wins over the other two), quote_unverified (the quote failed its check after one repair) or model_unclear (the model itself answered unclear with a verified quote). The category classifies one notice; it is not a lifecycle verdict for the part.

### AlternativeSearchRequest
Python's candidate research request. Fields: original, lifecycle, context, known_specifications, questions; **optional:** candidates, checks. **1 from 3/4/5 data → Alternative Finder (4).** Missing requirements/specs remain questions. Existing candidates/checks allow the same role to explain Student 5's results afterward. Open: tools/prompts/search limits.

### AlternativeSearchResult
Candidate research and explanations. Fields: candidates, explanations, missing_information, unresolved_questions. **Alternative Finder (4) → Python 1/5.** Explanation/gap maps use candidate IDs, with entries for all returned candidates. Search-wide gaps remain visible even with no candidates. Preserve check failures; newly suggested candidates need checks. Open: explanation/specification detail.

## Collected results

### PartResult
One line's collected findings. Fields: line, identity, lifecycle, context, candidates, assessments, evidence. **1 assembles all contributions → 5 reports.** Candidates is an Outcome; assessments maps each candidate ID to an Outcome, even failed/not_attempted. Preserve agent explanations/questions and lookup failures. Unresolved identity blocks dependent conclusions with a reason. Open: packaging.

### RunResult
Whole submitted BOM. Fields: run_id, input_source, ingestion, parts, status, issues. **1 → 5.** Status: complete/partial/failed/unsupported; complete does not mean every part is safe. Unsupported or failed ingestion determines the run directly. A mixture of completed and incomplete original-part paths is partial; all attempted original-part paths failing is failed. Rejected positions are copied from ingestion into run issues, nested failures stay visible, and missing evidence references become an `evidence_reference_missing` issue rather than a dangling ID. Open: multiple-file support.

**Illustrative only:** {"kind":"distributor","value":"EXAMPLE-SKU","namespace":"Example distributor"} is a PartIdentity shape, not a real result or demo. Record contract changes in [decisions](decisions.md); no old-name aliases or implementations are supplied.
