# Nimble benchmark evidence

These measurements are historical, from 2026-10-12 before the UI switched to Nimble
and quote groups became separate requests. They justify prioritizing Nimble
development; they do not measure the current classifier's live accuracy or latency.
The [current priorities](README.md#next-improvements) are the starting point for new work.

## Latest diagnostic comparison

The quarter sample contains 75 notices, 40 real and 35 synthetic, and 12 parts.
It retains the earlier difficult cases and covers 12 manufacturers at notice level.
Two runs per model plus one oracle pass produced 300 notice answers and 60 part rows,
including 12 oracle rows. Every requested row is present with zero errors. No third
run was recorded. Benchmark time was 23.25 minutes, or 24.19 including recovery,
excluding startup and idle time.

| Measurement | Nimble | Qwen |
| --- | --- | --- |
| Acceptable category on real notices | 66/80 | 60/80 |
| Accepted supporting quote on real answers with a quote | 56/74 | 33/76 |
| Real answers ending unclear | 16/80 | 18/80 |
| Acceptable category on synthetic notices | 60/70 | 40/70 |
| Accepted synthetic quote | 50/70 | 33/66 |
| Absolute safety-rule violations | 0 | 0 |
| Final-category changes between runs | 0 | 0 |
| Notices with supporting-quote changes between runs | 0 | 3 |
| Part label and risk matching oracle | 24/24 | 20/24 |
| Mean seconds per part | 9.57 | 14.38 |

These are selected diagnostic cases. Forty real notices repeated twice are 40
distinct cases, not 80 independent cases. Synthetic results stay separate.
The part oracle uses fixed labels with the existing extraction and assessment rules;
it is not independent human ground truth. No general accuracy claim follows.

The process stopped just after Qwen completed `TDA8037TT/C1J` in run two, before
the row reached its 30-second checkpoint. Only that part was rerun once with the same
configuration and assessment date, then merged with explicit recovery metadata.
The raw recovery includes its oracle row. Original metadata still requests three
runs; the final scope is two with the recorded stop reason.

## Findings that affect the next change

- A 0.5 quote-probability floor reduces Nimble's acceptable real answers from 66
  to 59. Do not adopt it as an improvement based on these results.
- Allowing routine answers without a quote improves two answers for one notice,
  `RAA-A-25-0001`. This single diagnostic case does not justify relaxing evidence.
- Eighteen of Nimble's 74 real quotes fail the fixed acceptance labels despite
  occurring in the excerpt. Verbatim matching alone does not establish support.
- On the full manifest, the oracle hook found zero splitter gaps, five real guard
  false alarms and three synthetic keyword-free EOL misses. Known gaps live in
  `tests/data/lifecycle/pcn/labels.json` and are asserted by
  `tests/lifecycle/test_notice_manifest.py`; remove an entry when its fix passes.

The earlier smart sample had 34 notices, 23 real and 11 synthetic, and six parts.
Nimble's real categories were acceptable in 34/46 answers, versus Qwen's 38/46;
accepted quotes were 30/42 versus 22/45. All 12 initial Qwen part rows failed
because vLLM lacked a tool parser. After adding
`--enable-auto-tool-choice --tool-call-parser hermes`, the Qwen-only rerun had
37/46 acceptable real categories, 21/45 accepted quotes and 10/12 oracle-matching
part rows. Keep those initial failures separate from classification performance.

A 120-request drift experiment on ten real notices found no flips or probability
differences to four decimals across default and two attempted cache-disabling
settings. This did not establish that either field disabled caching. In the
longer smart benchmark, Nimble probabilities changed on 31/34 notices, up to
0.0456 for category and 0.0603 for quote, with no final category or quote changes.
Use the default cache settings; the short experiment does not prove no drift.

The October runs used one L4, Ollama 0.40.3 and vLLM 0.31.0 with
`Qwen/Qwen3-8B-AWQ`, context 8192 and GPU share 0.45.
Both models fit on the L4; they did not fit together on the earlier T4.
September live Qwen tests took about 25 to 40 seconds per part and are not directly
comparable with the L4 replay.

## Fixtures and offline measurement

Keep `tests/data/lifecycle/pcn/` as reproducible test inputs: 47 recorded parts,
90 real and 209 synthetic labeled notices. The quarter and smart sample manifests
are `benchmark_quarter_sample.json` and `benchmark_sample.json`.
Fourteen parts from `parts20_c.json` remain unrecorded and outside the accepted scope.

`NoticeFixtures` replays saved DigiKey responses and document text through the real
source adapter, without live DigiKey calls. `documents.json` maps addresses to files
or unreadable reasons. Part-specific `*_digikey.json` and `*_pcns.json` preserve
lookup responses and notice lists. Shared document text is saved once.

```powershell
# Fake models, no endpoint; defaults to a temporary directory.
python -m scripts.lifecycle.nimble_benchmark --dry-run --sample tests/data/lifecycle/pcn/benchmark_quarter_sample.json --runs 2

# Generate detailed corpus inventory into ignored runs/lifecycle/.
python -m scripts.lifecycle.recorded_set_summary
```

For an explicitly requested live Nimble measurement, use the same manifest with
`--models nimble --runs 2 --name nimble-quotes`. Live commands require a model
endpoint. No live session is needed for documentation maintenance.
Benchmark and drift outputs default to ignored `runs/lifecycle/`; `--out` overrides
the directory. A benchmark refuses to replace results without `--overwrite` and
checkpoints every `--save-every` seconds, default 30. Failed or interrupted rows
must remain visible in any summary. A budget stops new requests, not an in-flight call.

The corpus inventory script regenerates detailed part/layout/coverage tables.
`record_notices.py` resumes by skipping saved parts and stops at the configured
DigiKey quota reserve, default five. Recording is a separate live source operation.
Benchmark/scoring/recording modules are development tools, not production imports.

## Recover original evidence

The original 21 lifecycle documents and result files remain in Git at:

`7a8fa9e1db3d63528e65985d5902b1525dcbef8a`

Inspect one historical file only when needed:

```powershell
git show 7a8fa9e1db3d63528e65985d5902b1525dcbef8a:docs/lifecycle/nimble-benchmark-quarter-run.md
```

To export raw JSON without restoring it to active docs, run this from the repository
root. It writes the exact original bytes into the ignored output directory:

```powershell
python -c "from pathlib import Path; import subprocess; p=Path('runs/lifecycle'); p.mkdir(parents=True, exist_ok=True); (p/'quarter-original-results.json').write_bytes(subprocess.check_output(['git','show','7a8fa9e1db3d63528e65985d5902b1525dcbef8a:docs/lifecycle/nimble-benchmark-quarter-results.json']))"
```

That snapshot also holds the quarter recovery/session JSON, detailed scored reports,
smart-run/rerun JSON, drift JSON, old proposal, PCN PRD and September live-run notes.
Use the snapshot for detailed per-notice analysis or original hardware/label hashes.
Do not load or restore the entire historical directory as routine context.
