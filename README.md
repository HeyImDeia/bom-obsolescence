# BOM Obsolescence

> Built for the **AgentX Sharqia** hackathon in collaboration with **SAMI Advanced Electronics Company**.

Local tool for checking electronics bills of materials against DigiKey, spotting end-of-life risk, and gathering candidate replacements for engineering review. It never auto-approves parts for production.

<img src="docs/assets/bom-workflow.png" alt="BOM workflow from upload to report" width="480">

## Pipeline

1. **Parse exports** (`.csv`, `.tsv`, `.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods`, up to 10 MB) and map columns deterministically.
2. **Identify parts**, separating real MPNs from distributor SKUs, generic values, placeholders, and DNP rows.
3. **Score risk** via DigiKey (`Active` -> Low, `NRND` -> Medium, `EOL`/`Obsolete` -> High). With `--full-checks`, Nimble classifies manufacturer PCNs while Python verifies quotes and dates.
4. **Search replacements** for High/Medium risk parts using DigiKey cross-references, parametric search, and optional Nexar lookups. Qwen picks filters and writes explanations; Python checks supply voltage, temperature range, and package.
5. **Save runs** (`run.json` and `report.html`) to `runs/`, with optional write-back to Odoo Manufacturing.

## Quick start

Needs Python 3.11+.

```bash
python -m pip install -r requirements.txt
```

Copy [`.bom-obsolescence.env.example`](.bom-obsolescence.env.example) to `~/.bom-obsolescence.env` and fill in your keys (shell env vars take precedence):

| Service | Used for | Required |
|---|---|---|
| DigiKey app credentials | Lifecycle status, manufacturer matching, cross-references, parametric search | Yes (live runs) |
| DigiKey user login | Reading PCN documents (`--full-checks` and full candidate checks) | Optional |
| Nimble (Ollama) + Qwen3-8B-AWQ (vLLM) | PCN classification and replacement explanations ([setup guide](docs/model-tunnel.md)) | Yes (AI steps) |
| Nexar | Additional cross-references (off by default via `NEXAR_LIVE_CALLS`) | Optional |

Check setup and start the app:

```bash
python -m scripts.start_app --check   # verify packages, credentials, and model endpoints
python -m scripts.start_app           # check setup and launch the web UI
```

Or start the server directly:

```bash
python -m bom_scaffold.ui_server                 # default light checks
python -m bom_scaffold.ui_server --full-checks   # include PCN research on original BOM parts
```

Open <http://127.0.0.1:8765/>. Opening `ui/index.html` directly runs in mock mode without a backend.

On Windows with a Lightning AI L4 Studio, double-click `start-bom-ops.cmd` and paste the Studio SSH command (`ssh s_...@ssh.lightning.ai`). It starts both models, opens the loopback tunnel, warms up Nimble, and launches the UI.

## Odoo sync

Set `ODOO_URL`, `ODOO_DB`, `ODOO_USER`, and `ODOO_API_KEY` in `~/.bom-obsolescence.env`:

```bash
python -m scripts.odoo_sync --setup     # add custom fields and views (needs Settings rights once)
python -m scripts.odoo_sync --list      # list Odoo BOM IDs
python -m scripts.odoo_sync --bom 7     # check BOM 7 and write findings back
python -m scripts.odoo_sync --flagged   # check BOMs flagged from inside Odoo
```

Uses Odoo's external JSON-RPC API, so it works with Odoo Online, Odoo.sh, and self-hosted servers without a custom module. For a local dev instance, run `docker compose -f scripts/odoo/docker-compose.yml up -d` and `python -m scripts.odoo.seed`. Scheduled re-checks are documented in [scripts/odoo/SCHEDULE.md](scripts/odoo/SCHEDULE.md).

## Layout

```text
bom_scaffold/
  ui_server.py        Local HTTP server (127.0.0.1), job queue, saved runs
  integration.py      Pipeline coordinator (coordinate_bom)
  contracts.py        Shared TypedDict schemas
  settings.py         Env/config loader (~/.bom-obsolescence.env)
  bom/                Spreadsheet/CSV reader, column mapper, identity rules
  lifecycle/          DigiKey lookup, PCN PDF parser, Nimble researcher
  alternatives/       Replacement discovery, SQLite cache, Qwen helper
  assessment.py       Automated compatibility checks (voltage, temperature, package)
  reporting.py        HTML and Markdown report renderer
  clients/            DigiKey, Nexar, and model HTTP clients
  odoo/               Odoo JSON-RPC client, schema setup, sync, and write-back
ui/                   Web frontend and Three.js animation
scripts/              Launcher, SSH tunnel, Odoo sync, and benchmarks
tests/                Offline unit tests, sample BOMs, and recorded fixtures
docs/                 Contracts, architecture notes, and benchmark logs
```

Deeper specs live in [`docs/`](docs/): [ingestion notes](docs/bom-ingestion-notes.md), [I/O contract](docs/bom-ingestion-io-contract.md), [data contracts](docs/contracts.md), [lifecycle guide](docs/lifecycle/README.md), [Evidence Researcher](docs/lifecycle/evidence-researcher.md), [benchmarks](docs/lifecycle/benchmark.md), [Alternative Finder](docs/alternative-finder-architecture.md), [assessment contract](docs/replacement-checks-reporting-contract.md), [model tunnel](docs/model-tunnel.md), and [UI guide](ui/README.md).

## Running tests

```bash
python -m unittest discover -s tests -t .
```

Everything in `tests/` uses stubbed HTTP transports and recorded JSON fixtures, so no API keys or GPU endpoints are needed.

Keep `~/.bom-obsolescence.env` and OAuth token files out of Git. Deleting `*.sqlite3` clears the SQLite cache.
