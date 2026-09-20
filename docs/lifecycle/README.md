# Workstream 3: lifecycle investigation

Owner: W3, branch `lifecycle-evidence`. Everything W3 owns lives in a `lifecycle`
folder, so it stays easy to find after the branches merge.

| Where | What |
|---|---|
| `bom_scaffold/lifecycle/` | Code. Other workstreams import only from `bom_scaffold.lifecycle` (see `__init__.py`). |
| `tests/lifecycle/` | Unit tests (offline). |
| `tests/data/lifecycle/` | Test data: W2 identity sample, YAGEO reference records, recorded PCN notices (`pcn/`). |
| `requirements.txt` (repository root) | Pins `pypdf`, W3's only non-standard-library dependency (PCN PDFs), next to the spreadsheet readers. |
| `scripts/lifecycle/` | Opt-in live scripts (need DigiKey credentials and the Qwen endpoint): `smoke_evidence_researcher.py`, `live_e2e.py` (the end-to-end driver behind [live runs](live-runs.md)) with its part lists `parts20.json` (run 1) and `parts20_b.json` (run 2), `digikey_login.py`. |
| `docs/lifecycle/` | This folder: [runtime guide](evidence-researcher.md), [PCN evidence PRD](prd-pcn-evidence.md), [live runs](live-runs.md), [open issues](open-issues.md). |

Public interface (names unchanged, see [interfaces](../interfaces.md)):
`lookup_lifecycle`, `needs_research`, `research_if_needed`, `invoke_evidence_researcher`,
`configure_evidence_researcher`, `assess_lifecycle`. Since 2026-09-19 `assess_lifecycle` is
`partial` whenever the lookup or research is `partial` (it used to say `complete`), and
`lookup_lifecycle` takes one optional keyword, `include_notices` (default `True`, the
behaviour above). `include_notices=False` is a **light check**: no change-notice call, so
none of the 50-per-window quota and no DigiKey user login; it is `partial` with the issue
`digikey_pcn_skipped`, the Evidence Researcher is skipped too (`research_light_check`), and
the assessed result's explanation ends with "change notices not checked".

Run from the repository root:

```bash
pip install -r requirements.txt   # includes pypdf, only for reading PCN PDFs
python -m unittest discover -s tests -v
python -m mypy bom_scaffold scripts
python -m scripts.lifecycle.smoke_evidence_researcher --base-url http://127.0.0.1:8000/v1 --repetitions 3
python -m scripts.lifecycle.smoke_evidence_researcher --pcn-case --repetitions 3
# One change-notice call per part (quota: 50 per window); --gate skips research like the real flow.
python -m scripts.lifecycle.live_e2e scripts/lifecycle/parts20_b.json results.json [--gate]
```
