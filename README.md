# BOM obsolescence

> Built as an **AgentX Sharqia** hackathon submission in collaboration with **SAMI Advanced Electronics Company**.

A local web application that reads an electronics bill of materials, checks each part's lifecycle risk, researches possible replacements, and reports the evidence.

A bill of materials, or BOM, lists the parts used in a product. This tool helps the team find parts that may become hard to obtain and decide which alternatives need engineering review. **It does not approve replacements for use in a design.**

This README covers setup, the full workflow, and where each piece of code lives. The easiest way to understand the code is to follow one BOM row from upload to report, which is what [How a BOM moves through the application](#how-a-bom-moves-through-the-application) does.

## Run the application

Use Python 3.11 or newer. Run commands from this directory in an activated virtual environment. Substitute `python3` if your machine does not provide `python`.

```bash
python -m pip install -r requirements.txt
```

Copy [`.bom-obsolescence.env.example`](.bom-obsolescence.env.example) to `~/.bom-obsolescence.env` and fill in the settings. Environment variables that are already set take precedence over the file.

What you need for a live run:

| Service | Needed for | Required? |
|---|---|---|
| DigiKey application credentials | Lifecycle lookups, manufacturer checks, cross-references, parametric search | Yes, for live results |
| DigiKey user login | Reading change notices | Only for `--full-checks` and full candidate checks |
| Model endpoint | Evidence Researcher and Alternative Finder | Yes, for research and explanations |
| Nexar | Extra cross-references | Optional, with its own live-call setting |

The Evidence Researcher uses Nimble on Ollama. The Alternative Finder uses Qwen3-8B-AWQ through its OpenAI-compatible endpoint. Follow [the model setup guide](docs/model-tunnel.md) to reach both.

On Windows with the Lightning L4 Studio, one launcher does all of it: start the Studio on lightning.ai, double-click `start-bom-ops.cmd`, and paste the Studio's SSH command (`ssh s_...@ssh.lightning.ai`). It starts Nimble and Qwen on the Studio with the settings in [the model setup guide](docs/model-tunnel.md) (stopping a vLLM the Studio started with other settings), opens the tunnel, warms up Nimble, runs the setup check below, and opens the app. On a computer without the Lightning SSH key, paste Lightning's Windows setup command (`iwr "https://lightning.ai/setup/ssh-windows?..." -useb | iex`) instead; the launcher installs the key and finds the Studio from it. Ctrl+C stops the app and closes the tunnel; stop the Studio on lightning.ai yourself.

The setup helper checks dependencies, credentials, and model access. It can install missing packages, create the settings file, and offer the DigiKey user login before it launches the app:

```bash
python -m scripts.start_app
# Only check the setup; do not start the app:
python -m scripts.start_app --check
```

After setup, you can launch the server directly:

```bash
python -m bom_scaffold.ui_server
# Read change notices for the original BOM parts too:
python -m bom_scaffold.ui_server --full-checks
```

Open <http://127.0.0.1:8765/>. Upload a CSV, TSV, XLSX, XLSM, XLS, XLSB, or ODS file of up to 10 MB.

The server enables live replacement-source calls unless the operator opts out. A missing service shows up as an issue in the results rather than stopping the run. Opening `ui/index.html` without a working backend shows mock data, not a real investigation of your file.

## How a BOM moves through the application

<img src="docs/assets/bom-workflow.png" alt="An uploaded BOM is read and its parts identified. Unresolved identities skip investigation. Resolved parts get a lifecycle risk. High and Medium risk trigger replacement discovery and candidate checks. Every path keeps its findings and issues in the saved results and report." width="480">

Paths below are relative to `bom_scaffold/` unless they start with `ui/`, `scripts/`, `tests/`, or `docs/`.

### 1. The user uploads a file

The browser interface is `ui/index.html`, `ui/app.js`, and `ui/styles.css`. The user uploads a BOM, picks the replacement requirements to check, and can add notes.

The browser sends the submission to `ui_server.py`. The server validates the upload, saves it, and queues a background job. The browser polls for progress every two seconds.

The server runs one BOM job at a time and listens on `127.0.0.1`, so it runs on the user's own computer, not as a shared web service.

For each job, the server calls `coordinate_bom()` in `integration.py`. This is the coordinator. It decides which steps run for each row and in what order. Every later step is called from here.

### 2. Python reads the file

The input code lives in `bom/`:

| File | Job |
|---|---|
| `bom/ingestion.py` | Public entry points: `ingest_bom()`, `prepare_identity()`, and the identity helpers the coordinator calls |
| `bom/reading.py` | Opens each file format, reads every worksheet, detects the table structure, and reports every skipped row |
| `bom/column_mapping.py` | Works out which column holds which field, with a confidence level for each |

BOM exports differ. They use different column names, delimiters, worksheets, and title rows. This code turns all of those layouts into one row structure called `BomLine`.

Each `BomLine` keeps the original cells, the headers, the interpreted column roles, and the source location. That way any finding can be traced back to a cell in the submitted file.

Column roles come from header aliases and from patterns in the cell contents. The code assigns confidence levels and settles competing interpretations. No language model is involved in this step.

### 3. Python identifies the part

The identity rules live in `bom/identity_rules.py`, and `bom/ingestion.py` exposes them through `prepare_identity()`.

A string in a part-number column does not always identify a manufacturer part. It might be a distributor code, a placeholder, a description, or an incomplete identifier. The code returns one of four identity states:

| State | Meaning |
|---|---|
| Resolved | The code has selected one part identity |
| Ambiguous | More than one interpretation remains, or a needed fact is uncertain |
| Unresolved | The code cannot establish a usable identity |
| Unsupported | The row falls outside the supported identity rules |

If the manufacturer is the only missing fact, the coordinator asks DigiKey which manufacturers match that exact manufacturer part number. One confirmed manufacturer resolves the identity. Several matches leave it ambiguous.

The prefix rules in `bom/data/mpn_prefix_rules.json` give hints about the manufacturer. A prefix hint on its own never establishes it.

Lifecycle lookup needs a resolved identity. If the application can't tell which part a row refers to, it records the problem and skips the lookup. Otherwise a result about one component could end up describing another.

### 4. Python checks lifecycle information

The lifecycle functions live in `lifecycle/service.py`. They call DigiKey through the shared client in `clients/digikey.py`. `lifecycle/manufacturers.py` matches manufacturer names when DigiKey returns more than one product for a part number, since DigiKey spells names its own way ("Microchip Technology" rather than "Microchip").

The lookup gathers source information. Python then turns it into a lifecycle label and a risk level:

| Lifecycle label | Base risk |
|---|---|
| Active | Low |
| Not recommended for new designs | Medium |
| End of life | High |
| Obsolete | High |
| Unknown | Unknown |

Change notices and relevant dates, such as a last-buy date, can change the result.

There are two investigation depths, and the difference matters:

| Mode | Original BOM parts | Replacement candidates |
|---|---|---|
| Default | Light lookup, without change notices or the Evidence Researcher | Full check for the top-ranked candidate, light checks for the others |
| `--full-checks` | Full lookup, with research when needed | The same candidate-check policy |

A light lookup records that it did not read change notices. It can still produce a useful lifecycle finding, but the investigation is marked partial. **A default run does not search for manufacturer change or discontinuance notices on your BOM parts.** Change-notice access needs a DigiKey user login and uses a separate API quota.

### 5. The Evidence Researcher reviews open questions

The research code lives in `lifecycle/`:

| File | Job |
|---|---|
| `evidence_researcher.py` | The historical Qwen runner retained for benchmark replay |
| `research_steps.py` | The steps of the review that need no model: request and source checks, source failures, building the result |
| `nimble_researcher.py` | The runtime Evidence Researcher. Nimble chooses notice categories and supporting sentences; Python builds the result |
| `sources.py` | The source adapter that fetches records for the researcher |
| `evidence_records.py` | Internal source records and the JSON shape checks for model output |
| `pcn_documents.py` | Downloads change-notice PDFs from DigiKey's document host and extracts header fields and a details excerpt |
| `pcn_classifier.py` | Sorts each change notice into a category, asks about technical facts behind a routine or unclear answer, then verifies the model's quote |

After a full lookup, the Evidence Researcher reviews gaps, conflicts, and change notices. The current source adapter uses DigiKey product information and the change notices DigiKey lists. The model has no open web access.

Python controls which sources are read and validates every record and model response. Nimble classifies notices and selects supporting sentences. Python preserves research gaps, builds the evidence records and computes the final lifecycle result.

Research can also find that a source describes the wrong part. When that happens, the coordinator marks the original identity as uncertain, keeps the gathered evidence for review, and blocks the replacement search. Without that check, the application could recommend a replacement for a component that was never in the BOM.

### 6. The application searches for replacements

Replacement research lives in `alternatives/`:

| File | Job |
|---|---|
| `alternatives/finder.py` | Entry point: validates the request, verifies successors, runs discovery, and assembles the result |
| `alternatives/discovery.py` | Calls the sources, merges duplicates, ranks candidates, and builds evidence records. No model calls |
| `alternatives/model.py` | The only place the model is used in this step: successor names, filter choice, and explanations |
| `alternatives/cache.py` | SQLite cache of raw DigiKey and Nexar responses, so a repeated part costs no API call |
| `alternatives/smoke.py` | Command-line diagnostics for one part |

The coordinator starts a replacement search for High and Medium risk parts. It does not search for Low risk parts. It flags Unknown risk parts for manual lifecycle review instead. It also skips parts whose identity is unresolved or has been withdrawn by research.

For an eligible part, the finder:

1. Tries to verify a successor named in the lifecycle evidence.
2. If there is no verified successor, gets cross-references from DigiKey and, if enabled, Nexar.
3. Adds a DigiKey parametric search when suitable filters are available.
4. Merges the results, removes duplicates, and ranks them.
5. Attaches specification and availability evidence.
6. Writes an explanation for each candidate.

The model helps pull out successor names, choose search filters, and write explanations. Python runs the searches and the validation. The coordinator keeps at most three candidates per original part.

### 7. Python checks each candidate

`assessment.py` compares each candidate against the selected requirements. It has automated rules for three things:

- The same or a wider supply-voltage range.
- The same or a wider temperature range.
- The same package.

Each check passes, fails, or stays unknown. A failed check means comparable evidence shows a mismatch. An unknown check means the information is missing or can't be compared reliably. Any other requirement text the user selected stays in the result as "not checked automatically". The application does not invent a rule for it.

Availability and lifecycle are reported separately from technical compatibility. Being in stock says nothing about whether a part fits the design.

If no candidate passes the coordinator's acceptance test, the finder can explain why the candidates fell short. It cannot overturn a failed Python check.

A candidate marked "compatible" has passed the selected automated checks. That is all. It does not establish function, pinout, timing, or any requirement that was not checked.

### 8. The application saves the results and report

`integration.py` collects everything into a `RunResult`: each original row, its identity, lifecycle findings, replacement candidates, assessments, evidence, and issues.

`reporting.py` renders the result as Markdown or HTML. The server writes the HTML report and saves the run in a folder under `runs/`:

| File | Contents |
|---|---|
| Uploaded BOM | The submitted file |
| `request.json` | Requirements, notes, and submission details |
| `status.json` | The background job's state |
| `run.json` | The structured investigation result |
| `report.html` | The readable report, if rendering succeeded |

The browser shows the findings and lets users reopen saved runs.

## Where the model is used

There are two runtime AI roles, the Nimble Evidence Researcher (step 5) and the Qwen Alternative Finder (step 6). Their separate transports live in `clients/model_client.py` and use independent `NIMBLE_*` and `VLLM_*` settings.

In both roles the model reads evidence that Python has already fetched. Python decides which sources are read, checks the shape of every model answer, and computes the risk and check results. A model explanation cannot override a failed check.

## Check BOMs from Odoo

The Odoo sync reads a bill of materials from Odoo Manufacturing, runs the same investigation as an upload, and writes the findings back. It talks to Odoo's external JSON-RPC API, so it works with Odoo Online, Odoo.sh, and self-hosted Odoo without installing an Odoo module.

Add `ODOO_URL`, `ODOO_DB`, `ODOO_USER`, and `ODOO_API_KEY` to `~/.bom-obsolescence.env`. Create the API key in Odoo under Preferences > Account Security. Then:

```bash
python -m scripts.odoo_sync --setup     # adds the custom fields and screens (needs Settings rights)
python -m scripts.odoo_sync --list      # BOM ids
python -m scripts.odoo_sync --bom 7     # check BOM 7 and write back
python -m scripts.odoo_sync --flagged   # check every BOM someone requested from inside Odoo
```

Setup adds these to Odoo's screens. Run it again after pulling changes; it updates them in place.

- **Product form**: an **Obsolescence** tab with the manufacturer part number, manufacturer, risk badge, lifecycle status, last buy date, and summary.
- **Product list and search**: part number and risk columns, plus **At obsolescence risk**, **Obsolescence unknown**, and group-by-risk filters.
- **BOM form**: when the BOM was last checked, and a risk badge on every component line.
- **Manufacturing > Obsolescence**: every component at High or Medium risk.
- **BOM Action menu > Request obsolescence check**: marks the BOM for the next `--flagged` run.

The sync reads each component's manufacturer part number from the new **Manufacturer Part Number** field (`x_mpn`) on the product. It never uses the internal reference, because that is often a company code. A component without `x_mpn` is written back as `Unknown`.

After a check:

- Each component's product shows its lifecycle status, obsolescence risk, summary, last buy date, and when it was checked.
- The BOM has the HTML report and `run.json` attached, plus a note in its chatter.
- The run is saved under `runs/` like an upload, so it also appears in the web UI.

A BOM uploaded in the web UI can go to Odoo too: **Send to Odoo** on its results page makes an Odoo BOM named after the file. Each row is matched to a product by `x_mpn` (the manufacturer decides when several share it), and a product is created for a part Odoo does not have. The findings are then written as above. Rows without a manufacturer part number are left out. The button appears when the `ODOO_*` settings are filled in.

Checking the same run twice creates nothing new. The sync never confirms a purchase or applies a change; replacements still need engineering review.

For development, `scripts/odoo/docker-compose.yml` starts a local Odoo 18 Community, and `python -m scripts.odoo.seed` loads a demo BOM into it.

## Repository layout

```text
bom_scaffold/
  ui_server.py          Local web server, job queue, saved runs
  integration.py        coordinate_bom(): runs every step for every row
  contracts.py          Shared data shapes (BomLine, Outcome, Evidence, RunResult, ...)
  settings.py           Reads ~/.bom-obsolescence.env and environment variables
  bom/                  File reading, column mapping, part identity (steps 2-3)
  lifecycle/            Lifecycle lookup, Evidence Researcher, change notices (steps 4-5)
  alternatives/         Replacement discovery, ranking, explanations (step 6)
  assessment.py         Requirement checks on candidates (step 7)
  reporting.py          Markdown and HTML reports (step 8)
  clients/              DigiKey, DigiKey login tokens, Nexar, model transport
  odoo/                 Odoo client, custom fields and screens, BOM export, write-back
ui/                     Browser interface, fonts, vendored three.js for the progress scene
scripts/                Setup helper, model tunnel, diagnostics
tests/                  Regression suite, sample BOMs, recorded source responses
docs/                   Design notes and contracts for each step
```

The lifecycle and replacement code share the DigiKey client. Each role uses its own model transport from `clients/`.

`contracts.py` defines the data that passes between steps. Read [interfaces](docs/interfaces.md), [contracts](docs/contracts.md), and [decisions](docs/decisions.md) before you change what one step hands to the next. The requirement keys offered in the browser come from `assessment.py`, and the candidate format is shared between `alternatives/` and `assessment.py`, so changes there touch both sides.

## Reading the results

Most operations return an `Outcome` with `status`, `value`, `issues`, and `evidence`. An operation can be partial and still carry useful findings.

Keep these distinctions in mind when you read a report or change the code:

- A completed background job can hold a partial or failed investigation.
- Overall run status mainly reflects reading the file and the original parts' identity and lifecycle. A complete run does not mean every replacement search succeeded.
- Missing specification data gives an unknown check, not a confirmed mismatch.
- Stock availability does not prove technical compatibility.
- The `TypedDict` definitions in `contracts.py` describe expected fields. They do not validate anything at runtime.

If a service fails twice in a recognized way during one run, the coordinator stops calling it for the rest of that run. It records the limitation and carries on with the work that doesn't depend on it.

## Tests and diagnostic tools

Run the regression suite after installing the requirements:

```bash
python -m unittest discover -s tests -t .
```

The tests use stand-ins for DigiKey, Nexar, and the model, not the live services. Passing them does not prove your credentials, connectivity, or a fully live run work. `tests/data/`, `tests/fixtures/`, and `tests/support.py` hold the sample BOMs, recorded responses, and helpers the tests depend on.

For narrower investigations:

- `python scripts/run_student2.py <bom-file> <output-folder>` runs only file reading and identity (steps 2 and 3) and saves the results as JSON and a CSV summary.
- `python -m bom_scaffold.alternatives.smoke --help` lists replacement diagnostics for a single part.
- `scripts/lifecycle/` has the DigiKey user login helper and lifecycle diagnostics.

## Further reading

| Topic | Document |
|---|---|
| File reading and identity | [Input notes](docs/bom-ingestion-notes.md), [input/output contract](docs/bom-ingestion-io-contract.md) |
| Lifecycle and research | [Current implementation and next improvements](docs/lifecycle/README.md), [runtime contract](docs/lifecycle/evidence-researcher.md), [benchmark evidence](docs/lifecycle/benchmark.md) |
| Replacements | [Alternative Finder architecture](docs/alternative-finder-architecture.md) |
| Checks and reports | [Checks and reporting contract](docs/replacement-checks-reporting-contract.md) |
| Browser interface | [UI guide](ui/README.md) |
| Model access | [Model setup](docs/model-tunnel.md) |
| Past integration checks | [Integration notes](docs/integration-notes.md), with their limitations |

## Saved data and private files

Deleting a folder under `runs/` deletes that investigation's history. Runs, generated `output/` files, and SQLite caches are Git-ignored. Deleting a cache can trigger fresh API calls and use up quota. Keep your settings file and login tokens out of Git.

The workflow diagram's editable source is [bom-workflow.mmd](docs/assets/bom-workflow.mmd).
