# Workstream 3: lifecycle investigation

Owner: W3, branch `lifecycle-evidence`. Everything W3 owns lives in a `lifecycle`
folder, so it stays easy to find after the branches merge.

| Where | What |
|---|---|
| `bom_scaffold/lifecycle/` | Code. Other workstreams import only from `bom_scaffold.lifecycle` (see `__init__.py`). |
| `tests/lifecycle/` | Unit tests (offline). |
| `tests/data/lifecycle/` | Test data: W2 identity sample, YAGEO reference records, recorded PCN notices (`pcn/`, see below). |
| `requirements.txt` (repository root) | Pins `pypdf`, W3's only non-standard-library dependency (PCN PDFs), next to the spreadsheet readers. |
| `scripts/lifecycle/` | Opt-in live scripts (need DigiKey credentials and the Qwen endpoint): `smoke_evidence_researcher.py`, `live_e2e.py` (the end-to-end driver behind [live runs](live-runs.md)) with its part lists `parts20.json` (run 1) and `parts20_b.json` (run 2), `digikey_login.py`, `record_notices.py` (DigiKey only, no model) with the targeted list `parts20_c.json`, `recorded_set_summary.py` (offline). |
| `docs/lifecycle/` | This folder: [runtime guide](evidence-researcher.md), [PCN evidence PRD](prd-pcn-evidence.md), [live runs](live-runs.md), [open issues](open-issues.md), the [Nimble proposal](proposal-nimble-evidence-researcher.md) and the [record of its L4 benchmark session](nimble-benchmark-run.md) with the results files. |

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
# Record DigiKey's answers and notice texts as fixtures: one change-notice call per new part, no model.
python -m scripts.lifecycle.record_notices scripts/lifecycle/parts20.json [--max-calls N] [--reserve 5]
```

## Nimble benchmark

`scripts/lifecycle/nimble_benchmark.py` runs Nimble and Qwen as the Evidence Researcher on the
recorded notices (below) and scores them against `labels.json`. DigiKey is replayed, never
called. The runs are in `bom_scaffold/lifecycle/benchmark.py`, the scoring in
`benchmark_scoring.py`; production imports neither.

```bash
# Fake models, no endpoint; writes to a new temporary folder.
python -m scripts.lifecycle.nimble_benchmark --dry-run
# The real run: Nimble (Ollama) and Qwen (vLLM) on loopback forwards, three runs each.
python -m scripts.lifecycle.nimble_benchmark [--runs 3] [--models nimble,qwen] [--nimble-body KEY=JSON]
```

- Notice level: every labelled notice through each model's own classifier. Nimble gets one
  notice per request. Qwen gets each part's notices in groups of up to six, newest first; a
  notice that several parts list is asked in each of those groups, its result row is the
  first part's and the other answers are kept in the row's `other_groups`.
- Part level: every recorded part through the lookup, each researcher and `assess_lifecycle`.
  The runner `oracle` answers from the labels: the label and risk a perfect classifier gives.
- One model at a time: the oracle pass, one warm-up call and all of Nimble, then all of Qwen.
- The real run writes `docs/lifecycle/nimble-benchmark-results.json` (every raw answer with its
  probabilities, issues, seconds and model calls per part) and `nimble-benchmark-report.md`. It
  rewrites the results every `--save-every` seconds (default 30), at the end and when it is
  broken off, and refuses to replace an existing file without
  `--overwrite`. A notice or part that fails is a row with its `error`.

### Known splitter and guard gaps

`tests/lifecycle/test_notice_manifest.py` puts every labelled notice through the researcher hook
with the oracle as the model. It checks that an acceptable quote is among the sentences offered,
that every offered sentence is in the excerpt, and that the end-of-life guard overrules a model
that answers `routine_change` exactly when the label's `eol_mention` is `real`. A failure is a
`known_gaps` entry in `labels.json`, which the test asserts; a fix must remove the entry.

On the set of 2026-10-12 (90 real and 209 synthetic notices):

| Kind | Layout | Real | Synthetic |
|---|---|---|---|
| splitter | any | 0 | 0 |
| guard, false alarm | generic | 2 | 0 |
| guard, false alarm | microchip | 1 | 0 |
| guard, false alarm | ti_pcn | 1 | 0 |
| guard, false alarm | ti_pdn | 1 | 0 |
| guard, miss | generic | 0 | 3 |

The five false alarms read an end-of-life word that is about something other than the notice's
products (a mould compound, an assembly site, a fab line, the name of a notice tool, an earlier
EOL notice). The three misses are the synthetic notices written without any guard word. With a
correct model a false alarm ends as `unclear`, never as a wrong category.

## Recorded notices and replay

`scripts/lifecycle/record_notices.py` saves, for each part of a part list, DigiKey's answers and
the extracted text of every notice DigiKey lists on its document host (not only the ten the
adapter reads). It records through the adapter's two injection points (the client and the document
reader), so production code is unchanged. It reads DigiKey's `x-ratelimit-remaining` header and
stops before a change-notice call once `--reserve` calls or fewer are left (default 5); a second
run skips the parts already saved, so it resumes without a repeated call.

The set lives in `tests/data/lifecycle/pcn/`:

| File | What |
|---|---|
| `<part>_digikey.json` | DigiKey's answers for one part, in call order. The product answer keeps only the fields the lookup and the adapter read; no price, account or locale data. `/` in a part number becomes `_`. |
| `<part>_pcns.json` | DigiKey's change-notice list for the part. |
| `<document>.txt` | The extracted text of one notice, named after its link. A notice shared by several parts is saved once. |
| `documents.json` | Document address to `{"file": ...}`, or `{"unreadable": reason}` for a notice that could not be read. |

Replay (`bom_scaffold/lifecycle/notice_recording.py`, used by tests and benchmark scripts only)
stands in for the DigiKey client and the document reader, so the real lookup, adapter and notice
parser run on the saved data with no DigiKey call:

```python
fixtures = NoticeFixtures(Path("tests/data/lifecycle/pcn"))
source = DigiKeyLifecycleSources(fixtures.replay_client(), read_document=fixtures.read_document)
```

The set is recorded from three part lists: `parts20.json`, `parts20_b.json` and `parts20_c.json`
(targeted: parts DigiKey marks Obsolete or Last Time Buy from STMicroelectronics, onsemi, Analog
Devices, NXP, Infineon, Renesas and Vishay, most valuable first). What is in it, and which parts
still wait for a quota window, is in [recorded-set.md](recorded-set.md); regenerate that file with
`python -m scripts.lifecycle.recorded_set_summary` after every recording run (`--json` prints one
row per notice with its parts, layout and coverage).
