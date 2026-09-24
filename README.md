This is a shared scaffold. The team will implement the runnable prototype over three days.

# BOM obsolescence project

We are building a tool that reads a bill of materials (BOM), investigates part lifecycle risks, finds possible replacements and explains the evidence.

**Every student delivers working code, tests it and connects it to the team’s prototype.** Research helps you choose an approach. The files here are only starting contracts and empty functions.

## Five pieces to build

| Student | Build | Day 3 contribution |
|---|---|---|
| [1. Application and integration](briefs/01-core-integration.html) | Submission/results interface and Python coordinator | A user can run the connected workflow and see the report. |
| [2. BOM input and identity](briefs/02-bom-ingestion.html) | File reader and identity preparation | Original rows stay traceable; ambiguous identities stay visible. |
| [3. Lifecycle investigation](briefs/03-lifecycle-evidence.html) | Normal lookups, Evidence Researcher and lifecycle interpretation | Findings include sources, conflicts and unknowns. |
| [4. Replacement research](briefs/04-alternative-assessment.html) | Alternative Finder and candidate/specification research | Candidates arrive with reasons, specifications, sources and availability evidence. |
| [5. Replacement checks and reporting](briefs/05-user-workflow-reporting.html) | Python comparisons and report generation | Checks explain matches, mismatches and missing data in a readable report. |

Student 5 defines the requirements Student 1’s interface collects. Students 4 and 5 agree the candidate handoff. Everyone tests their component; Student 1 coordinates integration.

## How the application works

**BOM → Python input/identity → normal lifecycle lookup → Evidence Researcher when needed → Python lifecycle result → Alternative Finder when replacements are needed → Python checks → candidate explanations → report.**

Python controls calls, validates results and keeps sources, errors and uncertainty. Exactly two runtime AI roles exist: Evidence Researcher investigates lifecycle gaps/conflicts; Alternative Finder discovers and explains candidates. They may share a model. AI explanations cannot override failed Python checks. Missing specifications are not confirmed mismatches; stock is not compatibility; an assessment is not engineering approval.

Students may use ChatGPT/Codex to learn, research, draft code, debug, review and test. Check their output and own your code. This development help is separate from the two runtime agents.

## Three days, then twenty

- **Day 1:** inspect examples, compare options, agree a narrow scope and start coding.
- **Day 2:** build, test and connect real handoffs.
- **Day 3:** demonstrate the complete prototype, including failures, and document limits.
- **Following twenty days:** improve coverage, evidence quality, reliability and usability.

D10 ERP and D11 formal approval/audit workflows remain deferred.

## Start here

Setup: `pip install -r requirements.txt`, then copy [`.bom-obsolescence.env.example`](.bom-obsolescence.env.example) to `~/.bom-obsolescence.env` and fill it in (real environment variables still win). To use the model, see [starting the model](docs/model-tunnel.md).

To check that everything is ready and start the full application in one step: `python -m scripts.start_app` (add `--full-checks` to read change notices for every BOM line, `--check` to only check). It installs missing packages, creates the settings file, tests the DigiKey login, offers the one-time DigiKey user login that change notices need, and checks the model on the T4.

To run a BOM in the browser: `python -m bom_scaffold.ui_server`, then open <http://127.0.0.1:8765/>. Runs are saved under `runs/`; see [the UI README](ui/README.md).

Read your brief, then use the short [interfaces](docs/interfaces.md), [contracts](docs/contracts.md) and [coordination guide](docs/coordination.md). Code stubs are in **bom_scaffold/**; **assessment.py** belongs to Student 5. On the `bom-ingestion` branch, Student 2's functions are implemented ([notes](docs/bom-ingestion-notes.md), [I/O contract](docs/bom-ingestion-io-contract.md)); the other students' functions still raise NotImplementedError.


Day 1 choices include models/providers, tools/prompts, formats/categories, comparison rules, UI/report format and any needed supporting storage/retry design. D1–D2 remains open. The missing parser and unverified source claims are recorded in [references](docs/reference-review.md). [Preparation checks](docs/preparation-checks.md) cover these documents and stubs only.
