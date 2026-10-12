# Lifecycle and Nimble development

Read this page first. Use [runtime details](evidence-researcher.md) when changing
source handling or validation, and [the two-run Nimble/Qwen record](benchmark.md) when measuring
a classifier change. These three files replace the overlapping proposals, plans,
handoffs, generated reports and raw result files formerly in this directory.

## Current implementation

The UI installs `NimbleResearcher`. Nimble classifies notices and chooses supporting
sentences; Python calls DigiKey, owns evidence metadata, preserves gaps and conflicts,
applies the end-of-life guard and makes the final lifecycle assessment. The Alternative
Finder still uses Qwen with its existing prompts, search, explanations and cache.
The researcher has no Qwen fallback.

The latest change sends each group of at most 25 candidate sentences in a separate
quote request, with a `none` option. Earlier requests put every group's choices into
one schema. Python compares the group winners using the original notice state.
Offline regression tests cover this change. Its live accuracy and latency remain
unmeasured; extra requests may increase latency. The saved benchmark predates it.

## Next improvements

1. Measure quote selection on `SYST-02AMFX809` and `RAA-A-25-0001`, with successful
   long notices as controls. Record candidate coverage, quote acceptance, serialized
   request size, call count and time using Nimble's existing weights before changing
   prompts again.
2. Diagnose `PTN-SIL-015-2026-REV-0`. Nimble calls this termination notice routine
   before the guard makes it unclear. Evaluate a separate typed discontinuance
   question against genuine EOL, reinstatement and planted-instruction cases.
3. Review the guard's false alarms on `054-21`, `CRP-19-11478`, `JAON-13YWCO205`
   and `PCN20210720001.1`. Preserve both absolute rules: a true EOL notice must not
   finish as a change, and a notice whose labels forbid EOL must not finish as EOL.
4. Measure whether quotes support the category, beyond verifying that they occur
   verbatim. Keep the existing labels fixed; the prior project decision reserves new
   labels for Opus 5.5.

Use a separate, untouched evaluation set to assess general accuracy. The diagnostic
cases above can reveal regressions but repeated tuning on them is not independent
validation. The two-run benchmark is sufficient to prioritize this development.
The stopped third run, full-set comparison and 14 unrecorded targeted parts are
outside the current development scope. Do not start a GPU session just to read or
maintain these docs.

## Files to open for a change

| Change | Relevant files |
| --- | --- |
| Category questions, splitter, quote groups, guard | `bom_scaffold/lifecycle/pcn_classifier.py`, `tests/lifecycle/test_pcn_classifier.py`, `test_notice_manifest.py` |
| Research assembly and unresolved questions | `nimble_researcher.py`, `research_steps.py`, `evidence_records.py`; `tests/lifecycle/test_nimble_researcher.py` |
| DigiKey retrieval, excerpts and dates | `sources.py`, `pcn_documents.py`; corresponding files in `tests/lifecycle/` |
| UI installation and model settings | `bom_scaffold/ui_server.py`, `bom_scaffold/clients/model_client.py`, `.bom-obsolescence.env.example` |
| Final status and risk | `bom_scaffold/lifecycle/service.py`, `tests/lifecycle/test_assess_lifecycle.py` |
| Measurement | `benchmark.py`, `benchmark_scoring.py`, `benchmark_sample.py`; `scripts/lifecycle/nimble_benchmark.py` |

Bare Python filenames in the table are under `bom_scaffold/lifecycle/`.
Other workstreams import the public functions from `bom_scaffold.lifecycle`.
The contracts are in [interfaces](../interfaces.md) and `bom_scaffold/contracts.py`.

## Checks and context budget

Run focused offline tests from the repository root:

```powershell
python -m unittest tests.lifecycle.test_pcn_classifier tests.lifecycle.test_notice_manifest tests.lifecycle.test_nimble_researcher -v
git diff --check
```

For changes across source handling or assessment, use
`python -m unittest discover -s tests/lifecycle -t . -v`. Repository checks are
`python -m unittest discover -s tests -v` and
`python -m mypy bom_scaffold scripts`, with mypy installed separately.

Read only the files relevant to the change. Parse fixture manifests and result JSON
for the required rows rather than loading complete datasets into a chat.
Keep generated measurements in ignored `runs/lifecycle/`; update
[benchmark.md](benchmark.md) with decision-relevant findings.
[Historical recovery instructions](benchmark.md#recover-original-evidence) preserve
access to the original files without adding them to every checkout.
