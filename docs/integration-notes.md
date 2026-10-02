# Integration notes

This log records integration-owned changes to workstream code and why they were
needed. Feature details remain in their linked GitHub issues and commits.

## Wave 0

- Moved `lifecycle/digikey.py` and `lifecycle/digikey_tokens.py` to the package
  root. The client combines W3 lifecycle operations with W4 search and
  substitution operations, so its location now reflects shared ownership.
- Updated W3, W4, tests, the login helper and interface documentation to use the
  shared import path. Behaviour is unchanged; the 613-test suite still passes
  with the same seven environment-dependent skips.

## Wave 1

- Rewired W3's Evidence Researcher and W4's Alternative Finder/model wrapper to
  one `model_client.py`. Their prompts, validation, repair, fallback and caching
  remain role-owned; only duplicate vLLM transport and settings code moved to
  shared infrastructure. The required Lightning probe could not authenticate
  non-interactively (`Permission denied (publickey)`), so compatibility is
  covered by offline response-shape tests pending the live integration run.
- Added the adapter-layer `coordinate_bom` and `assemble_run` path plus shared
  interface/contract documentation. This does not alter a workstream's internal
  behaviour: it sequences the existing W2 identity, W3 lifecycle and W5 report
  interfaces and converts boundary failures into reportable issues.

## Settings (#16)

- Replaced DigiKey's private `_load_environment_file` and W4's `w4_env.py` with
  one loader, `bom_scaffold/settings.py`, used by the DigiKey, Nexar and model
  clients, the W4 cache path and the DigiKey login helper. Each client still
  reports a failure to read the file under its own `*_configuration_invalid`
  code. The loader only reads `~/.bom-obsolescence.env`; refreshed DigiKey user
  tokens stay in their own machine-written file. `W4_LIVE_CALLS` stays a per-run
  switch and is not read from the file.
- Folded `requirements-pcn.txt` into `requirements.txt` and added
  `scripts/model_tunnel.ps1` plus [starting the model](model-tunnel.md).

## Local UI server (#24)

- `coordinate_bom` takes an optional keyword `progress(step, line, lines)`
  callback: `reading` before ingestion, then `identity`, `lifecycle` and
  `research` for each line. Without it the behaviour is unchanged.
- `bom_scaffold/ui_server.py` serves `ui/` on 127.0.0.1, runs each upload
  through `coordinate_bom` on one background thread and saves every run under
  `runs/` (git-ignored). The accepted file types come from W2's
  `bom/reading.py`; the UI's scope selector is gone, since the coordinator sets
  the replacement scope itself.

## Follow-on workstream merges

- **#13 (PCN skip):** original BOM-line lifecycle checks are deliberately
  light (`include_notices=False`). This keeps UI and batch assessment within the
  PCN-login boundary; only the top replacement candidate may receive the
  existing full check.
- **#14 (shared DigiKey):** lifecycle lookups and alternative discovery use
  the same root DigiKey client and token/settings boundary. This avoids two
  incompatible transports and lets cross-workstream calls share cache and
  failure semantics.
- **#15 (shared Qwen):** evidence research and alternative explanation share
  `model_client.py`, while retaining their role-specific prompts and output
  validation. A model outage can therefore be reported consistently instead
  of breaking unrelated lookup work.
- **#17 (BOM-to-report):** the coordinator turns W2 lines, W3 lifecycle
  outcomes and W5 checks into one `RunResult`. It is the integration seam that
  preserves each workstream's contracts while attaching line location and
  reportable boundary failures.
- **#18 (missing manufacturer):** unresolved manufacturer cells can use
  DigiKey exact-MPN keyword results, with source provenance and ambiguity kept
  in the result. The shared lookup does not make PCN calls.
- **#19 (identity mismatch):** a researcher-reported identity conflict leaves
  already-gathered lifecycle evidence visible but marks the line partial and
  prevents replacement search. That prevents a wrong-part alternative from
  looking authoritative.
- **#20 (alternatives):** High and Medium original parts enter W4 discovery,
  are capped at three candidates, and have one full lifecycle check plus any
  warranted near-miss explanation. This required coordinator progress events
  and report merging without changing Low-risk behaviour.
- **#21 (requirements):** the UI receives W5-owned requirement keys and
  labels, submits keys to assessment, and displays arbitrary free text as not
  automatically checked. This avoids duplicating labels or silently treating
  prose as a supported check.
- **#22 (risk and evidence):** lifecycle risk ordering and explanation appear
  in both the report and the UI. Evidence found or classified by the Evidence
  Researcher is marked as AI contribution, while its source record and any
  classification remain inspectable.
- **#23 (service breaker):** each run stops using an individual service after
  two failures, records affected-line and run-level limitations, and continues
  independent services. DigiKey product lookup, PCN lookup, Qwen and Nexar are
  deliberately separate breaker keys.
- **#24 follow-up:** the local-server entry point now opts into W4 live
  DigiKey/Nexar sources when no `W4_LIVE_CALLS` value was supplied. Normal
  imports/tests remain offline, and `W4_LIVE_CALLS=0` remains an explicit
  operator opt-out. The server also retains the furthest progress stage, so
  candidate checking cannot move the UI backwards.
- **Partial alternative display:** a partial W4 outcome that contains
  candidates is rendered as a partial search with those candidates and its
  limitations, rather than being mislabelled as not attempted.

## Issue #25 live evidence and current blocker

- Preserved UI runs `20260919-165550-879936-e474` and
  `20260919-165656-787453-fe79` are intentionally retained under ignored
  `runs/`. DigiKey was available; PCN calls were skipped. The latter reached
  High-risk alternatives but was partial because Qwen at `127.0.0.1:8000` was
  unavailable and the pre-follow-up UI-server process had W4 live sources
  disabled. Nexar credentials were unavailable.
- Those runs demonstrate graceful degradation, not #25's required genuine
  Qwen + DigiKey + Nexar end-to-end run. No tunnel or credential recovery is
  attempted by this integration work.
- UI-server smoke `20260919-172649-267706-f0e1` was launched through
  `python -m bom_scaffold.ui_server` and persisted a report, but is also
  partial: its one-row CSV used `Part Number`, which W2 did not recognise as
  an identifier column. Lifecycle and alternatives were therefore not
  attempted, and no PCN call was made. Its run-folder `smoke-result.md` records
  the same limitation. It validates the local UI upload/persistence and
  graceful-degradation path only, not any live-service acceptance criterion.
