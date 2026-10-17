# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Delegated: the user left the choice to me. Plain static HTML/CSS/JS in `ui/`, with no build step, so it opens directly in a browser, and can be wired to the Python coordinator later. The UI is front-end only for now and is not connected to `bom_scaffold/`.

## Users

- **Hardware/component engineers** and **procurement / supply-chain staff** who check a bill of materials (BOM) for parts at risk of going obsolete and decide what to do about them. Both read the evidence, so the interface has to let them judge it.
- **The class demo audience** on Day 3, who must be able to follow a complete run, including its failures.

The job: submit a BOM, say what a replacement must satisfy, then see what was found, what is uncertain and what failed.

## Product Purpose

The tool reads a BOM, investigates lifecycle risk for each part, finds possible replacements and explains the evidence. The UI is the submission and results surface: users submit a BOM file and the assessment context (requirements that Student 5 defines and Student 1's interface collects), then read a per-part report. Success is a user who can trace every claim back to its source and see where the tool does not know.

## Positioning

Every finding carries its evidence, sources, conflicts and unknowns, and Python checks decide compatibility, not the AI. A neighbouring tool could not truthfully claim that AI explanations cannot overturn a failed check, or that original BOM rows stay traceable through to the report.

## Operating Context

- Workflow: BOM → input/identity preparation → lifecycle lookup → Evidence Researcher when needed → lifecycle result → Alternative Finder when replacements are needed → Python checks → candidate explanations → report.
- Two runtime AI roles exist, Evidence Researcher and Alternative Finder. Python controls the calls, validates results and keeps sources, errors and uncertainty.
- Team prototype built over three days by five students, followed by twenty days of improvement. The UI belongs to Student 1 (application and integration); Student 5 defines the requirements it collects and the report format.

## Capabilities and Constraints

- Data shapes are fixed in `bom_scaffold/contracts.py` and `docs/contracts.md`: `RunResult` → `PartResult` (line, identity, lifecycle, context, candidates, assessments, evidence), `Outcome` (status, value, issues, evidence) and `Issue`.
- States the UI must be able to show:
  - Identity: resolved, ambiguous, unresolved, unsupported. The UI shows them under a "Part number"
    column as Identified, Ambiguous, Not identified and Unsupported.
  - Lifecycle: known, unknown, conflicting, unsupported.
  - Technical status: compatible, incompatible, undetermined, unsupported.
  - Availability: available, unavailable, unknown, not_checked.
  - Outcome: complete, partial, failed, unsupported, not_attempted.
- Truth rules the UI must not violate: missing specifications are not confirmed mismatches, stock is not compatibility, an assessment is not engineering approval, and an AI explanation cannot override a failed Python check.
- A completed investigation may conclude unknown. An empty completed search differs from a failed one. A successful blank report is not allowed.
- Original lines, locations and raw cells stay visible and traceable, including rejected input and ambiguous identities.
- Undecided (recorded, not invented): the requirement fields collected from the user, the report format, supported file formats, and the models/providers.
- Deferred: D10 ERP integration and D11 formal approval/audit workflows.

## Evidence on Hand

The repo holds the scaffold, briefs and docs only. There are no sample BOM files, real lifecycle data, mock `RunResult` fixtures, logos, screenshots or brand assets. Do not fabricate real part numbers, manufacturers, lifecycle claims or sources; any demo data must be clearly labelled as mock.

## Product Principles

1. **Show the evidence.** Every claim links to its source, retrieval date and limits.
2. **Uncertainty is a result, not an error.** Unknown, conflicting, ambiguous and failed are first-class states that stay visible.
3. **The checks decide.** AI explanations sit beside the Python results and never soften or override them.
4. **Stay traceable to the BOM.** Every finding leads back to the original row and location.
5. **Assist judgment, don't grant approval.** Nothing is presented as engineering sign-off.

## Accessibility & Inclusion

No product-specific requirement established. The UI should still work for keyboard and screen-reader users, and must not rely on colour alone to carry status, since the meaning of unknown / failed / incompatible is critical.
