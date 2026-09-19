# Replacement Checks and Reporting: Input / Output Contract

**Branch:** `user-workflow-reporting` · What Python hands you at each step, and what you hand back.

> Two linked boundaries, not one — unlike Student 4, who owns a single call, and unlike Student 3, who chains three. W5 owns two functions — `check_candidate` (`assessment.py`) and `render_report` (`reporting.py`) — that don't feed directly into each other: `check_candidate` runs once per candidate, during assessment; `render_report` runs once per run, at the very end, over the whole `RunResult` Student 1 assembles from everything else. That's the scaffold and the W5 brief's actual scope, not a mismatch with W3/W4's docs.

Function signatures, types, routing (missing specification data → unknown, not failed; near misses stay failed; technical status, availability and lifecycle stay separate; a failed required check cannot be reversed by an explanation) and status values come from `bom_scaffold/contracts.py`, `docs/contracts.md` and `docs/interfaces.md`. The pipeline diagram, examples and the Student 3/4 comparison are my own framing.

## Overview: two boundaries, one pipeline

Python calls two W5 functions, but at different times and a different scale. `check_candidate` runs once for **every candidate** Student 4's Alternative Finder proposes — a part with three candidates means three calls, each filed under its own candidate ID. `render_report` runs once for **the whole run** — after Student 1's `assemble_run` has folded every part, every candidate assessment and every issue into one `RunResult`.

```
invoke_alternative_finder ──▶ check_candidate   (once per candidate)
                                     │
                                     ▼
                              assemble_run        (owned by 1)
                                     │
                                     ▼
                              render_report        (once per run)
```

Neither function is a runtime AI role. Unlike Student 3's middle step (the Evidence Researcher) or Student 4's only step (the Alternative Finder), both `check_candidate` and `render_report` are plain Python — deterministic, no model call inside either one. The Alternative Finder may still add an explanation to a candidate afterward, by calling `invoke_alternative_finder` again with the existing `checks` attached — but that call cannot move anything out of `checks_failed`. Nothing overrides a failed required check.

## Boundary 1 — check_candidate

The exact/numeric comparison step. Called once per `ReplacementCandidate` Student 4 proposes, after Student 3 has already assessed that candidate's own lifecycle.

### Expected input

```python
check_candidate(
    candidate=ReplacementCandidate(
        candidate_id="cand-7",
        original=PartIdentity(kind="mpn", value="OPA2350UA", namespace="TI"),
        proposed=PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="TI"),
        reason="Same die, tape-and-reel packaging variant",
        specifications=[
            Evidence(
                evidence_id="ev-201",
                subject=PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="TI"),
                claim="Supply voltage 2.5V-5.5V, SOIC-8",
                source_locator="https://...",
                publisher="TI",
                retrieved_at="2026-09-17T10:05:00Z",
                published_on="2024-02-10",
                effective_on=None,
                limitations=[],
            ),
        ],
        evidence_ids=["ev-201"],
    ),
    context=AssessmentContext(
        scope="op-amps",
        requirements=["supply_voltage_range", "package", "temperature_range"],
        source_notes="Fields taken from the original line's declared package/voltage; user confirmed on intake.",
    ),
    evidence=[...],  # ev-201 and every other record either input above cites
    candidate_lifecycle=Outcome(
        status="complete",  # complete | partial | failed | unsupported | not_attempted
        value=LifecycleResult(
            subject=PartIdentity(kind="mpn", value="OPA2350UA/2K5", namespace="TI"),
            state="known",
            lifecycle_label="Active",
            risk_level="Low",  # required: Low | Medium | High | Unknown, decided by W3
            risk_summary="Low: no end-of-life signal found.",
            explanation="...",
            evidence_ids=["ev-202"],
        ),
        issues=[],
        evidence=[...],
    ),
)
```

**candidate** The proposal itself, straight from Student 4. `specifications` may be thin or empty — that's an expected shape to check against, not an error to reject before it reaches you.

**context** The requirement fields this category needs, and the scope they're judged within. W5 defines what strings appear in `requirements` and what each one means to the check logic; W1 only collects the values from the user. Since #21 the strings are the keys in `assessment.REQUIREMENTS` (`supply_voltage_range`, `temperature_range`, `package`), which the UI shows by label; any other string is listed in `checks_not_run` as not checked automatically and never passed or failed. A check outside the declared `scope` isn't meaningful.

**evidence** Every evidence record the comparison may cite, resolving the IDs referenced in `candidate.specifications` and `candidate.evidence_ids`. If an ID doesn't resolve here, that specification can't be used in a check.

**candidate_lifecycle** Student 3's outcome for the *proposed* part, not the original. You don't reinterpret it — you carry it into the output unchanged, reported next to the technical verdict rather than folded into it.

This is the boundary where near misses have to survive: a voltage rating that's close but out of range is a failed check here, and stays failed no matter what runs afterward.

### Expected output

```python
Outcome(
    status="complete",  # complete | partial | failed | unsupported | not_attempted
    value=CandidateAssessment(
        candidate_id="cand-7",
        technical_status="undetermined",   # compatible | incompatible | undetermined | unsupported
        availability_status="not_checked",  # available | unavailable | unknown | not_checked
        checks_passed=["Same or wider voltage range: 2.5V-5.5V within required 3V-5.5V"],
        checks_failed=[],
        checks_unknown=[
            "Same package: no package data for candidate",
            "Same or wider temperature range: no C-range data for candidate",
        ],
        checks_not_run=[],  # optional (#21): "<requirement>: not checked automatically"
        explanation="1 of 3 requirements checked; 2 unknown for lack of specification data.",
        missing_information=["package", "temperature_range"],
        limitations=["Voltage range taken at typical, not worst-case, per source"],
        evidence_ids=["ev-201"],
        lifecycle=Outcome(status="complete", value=LifecycleResult(...), issues=[], evidence=[]),
    ),
    issues=[],
    evidence=[],
)
```

**status** `failed`/`unsupported` mean the comparison itself couldn't run — bad input data, or a category outside what's implemented. That's not the same as "checked, and it failed." A candidate that fails every requirement is still `status="complete"`, with `technical_status="incompatible"`.

**value.technical_status** Derived only from `checks_passed`/`checks_failed`/`checks_unknown`. Two unknowns and zero failures is `undetermined`, never `incompatible` — missing data is not a confirmed mismatch. `checks_not_run` never counts; with no ruled requirement at all the status is `undetermined`.

**value.availability_status** Deliberately independent of `technical_status`. A candidate can be `incompatible` and `available`, or `compatible` and `unavailable`; this function never lets one answer stand in for the other.

**value.checks_failed** Whatever lands here has to stay here. A later Alternative Finder explanation pass can add prose to `explanation`; it cannot move an entry out of this list.

**value.lifecycle** The input `candidate_lifecycle`, unchanged — reported, not re-decided.

This is the boundary that feeds `assemble_run`: each `CandidateAssessment` gets filed under its candidate ID inside the owning `PartResult.assessments`, one outcome per candidate, none dropped even if `failed` or `not_attempted`.

## Boundary 2 — render_report

The single reporting step. Called once, after Student 1's `assemble_run` has produced the complete `RunResult` for the whole submitted BOM.

### Expected input

```python
render_report(
    run=RunResult(
        run_id="run-2026-09-17-001",
        input_source="sami_bom.csv",
        ingestion=Outcome(status="complete", value=[BomLine(...), ...], issues=[], evidence=[]),
        parts=[
            PartResult(
                line=BomLine(...),
                identity=Outcome(...),
                lifecycle=Outcome(...),
                context=AssessmentContext(...),
                candidates=Outcome(status="complete", value=[ReplacementCandidate(...)], issues=[], evidence=[]),
                assessments={"cand-7": Outcome(status="complete", value=CandidateAssessment(...), issues=[], evidence=[])},
                evidence=[...],
            ),
            ...
        ],
        status="partial",  # complete | partial | failed | unsupported
        issues=[Issue(kind="input", code="row-unreadable", message="...", scope="line:L-014")],
    ),
    format_name="html",  # whatever the team agrees on Day 1; open per docs/interfaces.md
)
```

**run** The whole submitted BOM's result, not one part. `parts` is a list; each `PartResult.assessments` maps every candidate ID to its own `Outcome[CandidateAssessment]`, including ones that are `failed` or `not_attempted` — those still have to render, not disappear.

**run.status** `complete` at the run level does **not** mean every part is safe — a run can be `complete` while individual candidates inside it are `incompatible` or `undetermined`. `render_report` reads the run-level status and each part's finer status separately; it must never collapse one into the other.

**format_name** Names the output format the team agreed on. `render_report` decides what it supports and reports `unsupported` for anything else — it doesn't guess at an unfamiliar format.

This is the boundary where everything upstream either shows up or gets lost for good — there's no later step to catch what the report drops.

### Expected output

```python
Outcome(
    status="complete",  # complete | partial | failed | unsupported | not_attempted
    value="<html>...one section per part, one per candidate...</html>",
    issues=[],
    evidence=[],
)
```

**status** `failed` when rendering itself breaks — bad template, unsupported format — and `value` is `None`. There's no successful blank report: a `RunResult` with zero parts, or all-`failed` parts, still renders something that says so, under `partial` or `complete`, never silently empty.

**value** The rendered report, `str` (HTML, Markdown) or `bytes` (PDF) depending on `format_name`. Must surface, per part: a link back to the original line/source, every check's pass/fail/unknown, missing information, near misses, source references for evidence used, and any operational failure carried in `issues` — none of it summarized away.

**issues / evidence** Describe problems with *rendering*, not with the underlying findings — those already live inside `run` and must appear inside `value` itself, not merely be replaced by these.

---

Related: [Student 5 brief](../briefs/05-user-workflow-reporting.html) · [Data contracts](contracts.md) · [Types](../bom_scaffold/contracts.py) · [Interfaces](interfaces.md) · [assessment.py](../bom_scaffold/assessment.py) · [reporting.py](../bom_scaffold/reporting.py)
