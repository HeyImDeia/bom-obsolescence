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

The classifier sends each group of at most 25 candidate sentences in a separate
quote request, with a `none` option. Earlier requests put every group's choices into
one schema. Python compares the group winners using the original notice state.
The [2026-10-16 baselines](benchmark.md#2026-10-16-classifier-improvement) measure
it live with the current weights.

The 2026-10-16 change adds four things. Quote options leave out headings, short
fragments, form rows and sentences that name an answer id. The quote subjects say
what each change is. The guard ignores an end-of-life word about a material, a site
or line, or another notice. When the guard's signal meets a change answer, Nimble is
asked whether the notice ends the supply; a yes raises it to end of life only if the
end-of-life quote holds Python's own end-of-life word. The
[improvement record](benchmark.md#2026-10-16-classifier-improvement) has the
experiments and the leads that were dropped.

Over two runs on the held-out sample, real acceptable went from 78/98 to 80/98 and
accepted quotes from 51/91 to 76/98. Synthetic acceptable went from 290/348 to
322/348, and parts from 65/70 to 70/70. Both absolute rules stayed at zero.

## Next improvements

The 2026-10-16 change addressed the former items on `PTN-SIL-015-2026-REV-0` and the
guard's false alarms on `054-21`, `CRP-19-11478`, `JAON-13YWCO205` and
`PCN20210720001.1`. The candidate filter fixed quote selection on `SYST-02AMFX809`
and `RAA-A-25-0001`.

1. Fix the four TI notices labelled design that Nimble answers routine with a
   rejected quote: `PCN20231114002.1`, `PCN20240529002.1`, `PCN20240613000.1` and
   `PCN20241119003.1`. They are the main remaining held-out real misses. Find a
   comparable case in the quarter sample to tune on.
2. Reconsider "marking" in the design quote subject and "last order or shipment
   dates" in the end-of-life subject. On held-out data, the first turned unclear
   marking notices labelled routine into confident design answers. The second makes
   Nimble prefer date lines that Python's end-of-life words do not match. See
   [which leads worked](benchmark.md#which-leads-worked-on-held-out-data).
3. Review the remaining quarter real failures. Quotes are rejected on
   `Ceramic_Capacitor` (NRND) and on `IPD-15-9234` and `IPG-14-9008`, where the pick
   runs into ST form table text. `PCN20221219006.1` flips between routine and design. Quote picking has a
   position bias: reversing the candidate order changes 26 of 75 quotes.
4. Measure whether quotes support the category, beyond verifying that they occur
   verbatim. An ERASER-style re-ask with only the quote flagged 5 of 8 bad quotes but
   also 3 of 66 good ones, so it was not adopted as a gate. Keep the existing labels
   fixed; the prior project decision reserves new labels for Opus 5.5.

Preserve both absolute rules in every change: a true EOL notice must not finish as a
change, and a notice whose labels forbid EOL must not finish as EOL.

Use the separate, untouched held-out set,
`tests/data/lifecycle/pcn/benchmark_holdout_sample.json`, to assess general
accuracy: score it only before and after a change, never tune on it. The diagnostic
cases above can reveal regressions but repeated tuning on them is not independent
validation. The two-run benchmark is sufficient to prioritize this development.
The stopped third run, full-set comparison and 14 unrecorded targeted parts are
outside the current development scope. Do not start a GPU session just to read or
maintain these docs.

## Files to open for a change

| Change | Relevant files |
| --- | --- |
| Category questions, splitter, quote filter and groups, guard and its scope, supply follow-up | `bom_scaffold/lifecycle/pcn_classifier.py`, `tests/lifecycle/test_pcn_classifier.py`, `test_notice_manifest.py` |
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
`python -m unittest discover -s tests -t . -v` and
`python -m mypy --explicit-package-bases bom_scaffold scripts`. Keep `-t .`:
without it, `tests/test_odoo.py` fails to import because it uses a relative import.
mypy needs `--explicit-package-bases`: `scripts/` has no `__init__.py`, so without
it mypy finds `scripts/lifecycle/digikey_login.py` under two module names and stops.
Install mypy and `types-openpyxl` separately.

Read only the files relevant to the change. Parse fixture manifests and result JSON
for the required rows rather than loading complete datasets into a chat.
Keep generated measurements in ignored `runs/lifecycle/`; update
[benchmark.md](benchmark.md) with decision-relevant findings.
[Historical recovery instructions](benchmark.md#recover-original-evidence) preserve
access to the original files without adding them to every checkout.
