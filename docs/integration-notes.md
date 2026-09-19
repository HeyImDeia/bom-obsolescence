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
