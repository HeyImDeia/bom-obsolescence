# Lifecycle and Nimble Guide

Overview of the lifecycle research pipeline. See [evidence-researcher.md](evidence-researcher.md) for runtime validation rules and [benchmark.md](benchmark.md) for Nimble vs. Qwen measurements.

## How it works

`NimbleResearcher` runs on Ollama for PCN classification and quote selection. Python owns DigiKey lookups, evidence metadata, gap/conflict tracking, end-of-life keyword guards, and final risk scoring. There is no Qwen fallback in the researcher (Qwen is used only by the Alternative Finder).

Candidate sentences from each notice are batched in groups of up to 25 (plus a `none` option) to avoid schema bloat, filtering out headings, short fragments, and form rows. When an EOL keyword guard overlaps with a routine/design change answer, Nimble gets a targeted follow-up asking whether supply is ending, and Python only upgrades to EOL when the chosen quote contains a verified EOL keyword.

On the two-run held-out benchmark (2026-10-16):
- Real notices acceptable: 78/98 → 80/98 (accepted quotes: 51/91 → 76/98)
- Synthetic notices acceptable: 290/348 → 322/348 (parts: 65/70 → 70/70)
- Hard safety rule violations (true EOL misclassified as change, or non-EOL forced to EOL): 0

## Where to edit

| Area | Files (under `bom_scaffold/lifecycle/` unless noted) |
|---|---|
| PCN classification, sentence filtering, EOL guard | `pcn_classifier.py`, `tests/lifecycle/test_pcn_classifier.py`, `tests/lifecycle/test_notice_manifest.py` |
| Researcher assembly and unresolved gaps | `nimble_researcher.py`, `research_steps.py`, `evidence_records.py`, `tests/lifecycle/test_nimble_researcher.py` |
| DigiKey lookups, PCN PDF parsing, dates | `sources.py`, `pcn_documents.py` |
| UI wiring and model client settings | `bom_scaffold/ui_server.py`, `bom_scaffold/clients/model_client.py`, `.bom-obsolescence.env.example` |
| Final lifecycle status and risk level | `service.py`, `tests/lifecycle/test_assess_lifecycle.py` |
| Benchmarking and scoring | `benchmark.py`, `benchmark_scoring.py`, `benchmark_sample.py`, `scripts/lifecycle/nimble_benchmark.py` |

## Open classifier issues

1. Four Texas Instruments notices labelled as design changes are still misclassified as routine (`PCN20231114002.1`, `PCN20240529002.1`, `PCN20240613000.1`, `PCN20241119003.1`).
2. Revisit `"marking"` in the design prompt (causes false design classifications on routine marking notices) and `"last order or shipment dates"` in the EOL prompt (pulls quotes toward date lines that lack Python's EOL keywords).
3. Clean up ST form table noise in `IPD-15-9234` and `IPG-14-9008`, NRND quote misses on `Ceramic_Capacitor`, and quote position bias (reversing sentence order changes 26/75 picks).

Always keep `tests/data/lifecycle/pcn/benchmark_holdout_sample.json` strictly for before/after evaluation; do not tune prompts against it.

## Running checks

```bash
python -m unittest discover -s tests/lifecycle -t . -v
python -m unittest discover -s tests -t .
python -m mypy --explicit-package-bases bom_scaffold scripts
```

Keep `-t .` so relative imports in `tests/test_odoo.py` resolve, and keep `--explicit-package-bases` because `scripts/` has no `__init__.py`.
