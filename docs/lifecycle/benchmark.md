# Nimble and Qwen: two-run benchmark record

These measurements are historical, from 2026-10-12 before the UI switched to Nimble
and quote groups became separate requests. They justify prioritizing Nimble
development; they do not measure the current classifier's live accuracy or latency.
This file keeps the two-run comparison together: the session, summary, recovery note
and complete scored report. The [current priorities](README.md#next-improvements)
are the starting point for new work. Read the detailed tables only when needed.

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

## Recorded session configuration

The assessment date was 2026-10-12. The sample was
`tests/data/lifecycle/pcn/benchmark_quarter_sample.json`, with a 60-minute budget,
two completed runs per model and the default Nimble cache setting.
No third-run answers were recorded. The existing models and environment were reused.

| Recorded field | Value |
| --- | --- |
| GPU | NVIDIA L4, 23,034 MiB total |
| GPU memory with both models loaded | 18,974 MiB |
| Host memory reported | 60 GiB |
| Ollama / Nimble | 0.40.3 / nimble:latest |
| Nimble model digest | `9b953de7a5336756ece1cb1e8632e374b3dbdabe3d02d405cf8291da2d43a131` |
| vLLM / Qwen | 0.31.0 / `Qwen/Qwen3-8B-AWQ` |
| Qwen serving | Context 8192, one sequence, half precision, GPU share 0.45 |
| Qwen tool parser | `hermes`, automatic tool choice enabled |
| Fixed labels SHA-256 | `8e4ba4cf0eaf4c97bddb4e6e9767d0e1dbee6c2b0f59685049aea7abb86bbbba` |
| Sample SHA-256 | `e3bca095791ce2a50d8920388bb3152547f354368f1fb0be1b797d96b092f267` |

The Ollama executable needed restoring after the Studio restart; its release archive
checksum was verified. The saved weights and vLLM environment survived. Activating
that environment resolved an initial missing-ninja startup error. Made-up category
and tool-call smoke checks succeeded before the recorded comparison.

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

## Detailed scored results

The following is the complete scored report from the original two-run quarter
comparison, with heading levels adjusted. All tables, per-notice examples,
safety-rule results and offline replay comparisons are preserved. These
replays were proposed rules, not changes applied to the tested classifier.

- qwen: 150 of 150 answers carry no probabilities; the quote floor and the close-category rule are replayed on the other answers only.

### Real notices

40 labelled notices, 40 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 80 | 66 of 80 (82%) | 0 | 16 | 56 of 74 (76%) | 0 | 0 |
| qwen | 2 | 80 | 60 of 80 (75%) | 0 | 18 | 33 of 76 (43%) | 0 | 0 |

#### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 18 | 8 |
| end_of_life | 22 | 0 | 0 | 2 |
| end_of_life/unclear | 2 | 0 | 0 | 0 |
| routine_change/design_or_part_change | 0 | 0 | 4 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 12 | 0 | 4 |
| design_or_part_change/routine_change | 0 | 2 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 12, quote_unverified 4.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 54 | 46 of 54 (85%) | 0 | 8 | 34 of 50 (68%) |
| microchip | 10 | 6 of 10 (60%) | 0 | 4 | 8 of 8 (100%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 2 of 4 (50%) |
| ti_pcn | 12 | 10 of 12 (83%) | 0 | 2 | 12 of 12 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 6 | 4 of 6 (67%) | 0 | 2 | 4 of 6 (67%) |
| Microchip Technology | 12 | 8 of 12 (67%) | 0 | 4 | 8 of 10 (80%) |
| NXP USA Inc. | 4 | 4 of 4 (100%) | 0 | 0 | 2 of 4 (50%) |
| Analog Devices Inc. | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| STMicroelectronics | 8 | 6 of 8 (75%) | 0 | 2 | 2 of 6 (33%) |
| TDK | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| Murata Electronics | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| Renesas Electronics Corporation | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 2 (100%) |
| Texas Instruments | 16 | 14 of 16 (88%) | 0 | 4 | 14 of 16 (88%) |
| onsemi | 6 | 6 of 6 (100%) | 0 | 0 | 6 of 6 (100%) |
| Vishay Siliconix | 6 | 4 of 6 (67%) | 0 | 2 | 4 of 6 (67%) |
| AMD | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |

#### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 18 | 8 |
| end_of_life | 20 | 0 | 0 | 4 |
| end_of_life/unclear | 0 | 0 | 0 | 2 |
| routine_change/design_or_part_change | 0 | 2 | 2 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 8 | 6 | 2 |
| design_or_part_change/routine_change | 0 | 2 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 16, model_unclear 2.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 54 | 44 of 54 (81%) | 0 | 12 | 23 of 50 (46%) |
| microchip | 10 | 8 of 10 (80%) | 0 | 2 | 4 of 10 (40%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 4 of 4 (100%) |
| ti_pcn | 12 | 4 of 12 (33%) | 0 | 2 | 2 of 12 (17%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 6 | 4 of 6 (67%) | 0 | 2 | 0 of 6 (0%) |
| Microchip Technology | 12 | 10 of 12 (83%) | 0 | 2 | 6 of 12 (50%) |
| NXP USA Inc. | 4 | 2 of 4 (50%) | 0 | 2 | 0 of 2 (0%) |
| Analog Devices Inc. | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| STMicroelectronics | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| TDK | 6 | 6 of 6 (100%) | 0 | 2 | 3 of 6 (50%) |
| Murata Electronics | 4 | 4 of 4 (100%) | 0 | 0 | 2 of 4 (50%) |
| Renesas Electronics Corporation | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 4 (50%) |
| Texas Instruments | 16 | 8 of 16 (50%) | 0 | 4 | 6 of 16 (38%) |
| onsemi | 6 | 6 of 6 (100%) | 0 | 0 | 0 of 6 (0%) |
| Vishay Siliconix | 6 | 6 of 6 (100%) | 0 | 0 | 2 of 6 (33%) |
| AMD | 2 | 0 of 2 (0%) | 0 | 2 | 0 of 0 |

#### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

nimble against qwen: both right 28, neither 5.
- Only nimble right (5): 202312017DN, xcn11010, PCN20210927002.1, PCN20221219006.1, PCN20231031008.1
- Only qwen right (2): PTN-SIL-015-2026-REV-0, SYST-02AMFX809

#### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 80 | 0 | 2 | 66 -> 68 | 0 -> 0 | 16 -> 14 | 56 of 74 -> 56 of 74 |
| quote_floor 0.3 | nimble | 80 | 0 | 0 | 66 -> 66 | 0 -> 0 | 16 -> 16 | 56 of 74 -> 56 of 74 |
| quote_floor 0.5 | nimble | 80 | 0 | 7 | 66 -> 59 | 0 -> 0 | 16 -> 23 | 56 of 74 -> 50 of 67 |
| quote_floor 0.7 | nimble | 80 | 0 | 16 | 66 -> 50 | 0 -> 0 | 16 -> 32 | 56 of 74 -> 42 of 56 |
| quote_floor 0.9 | nimble | 80 | 0 | 32 | 66 -> 34 | 0 -> 0 | 16 -> 48 | 56 of 74 -> 34 of 39 |
| close_category 0.05 | nimble | 80 | 0 | 0 | 66 -> 66 | 0 -> 0 | 16 -> 16 | 56 of 74 -> 56 of 73 |
| close_category 0.1 | nimble | 80 | 0 | 2 | 66 -> 64 | 0 -> 0 | 16 -> 18 | 56 of 74 -> 54 of 71 |
| routine_without_quote | qwen | 80 | 0 | 0 | 60 -> 60 | 0 -> 0 | 18 -> 18 | 33 of 76 -> 33 of 76 |
| quote_floor 0.3 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 80 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 80 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- routine_without_quote, nimble, run 1, RAA-A-25-0001: unclear -> routine_change
- routine_without_quote, nimble, run 2, RAA-A-25-0001: unclear -> routine_change
- quote_floor 0.5, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.5, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.5, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, 202009031G: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, IPG-14-9008: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, 202009031G: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, ADI_PCN_25_0091_Rev_-_Form: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, IPG-14-9008: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PA230003_R1: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20221219006.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, 202009031G: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, ADI_PCN_25_0091_Rev_-_Form: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, IPG-14-9008: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PA230003_R1: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20221219006.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear
- close_category 0.1, nimble, run 1, PCN20221219006.1: design_or_part_change -> unclear
- close_category 0.1, nimble, run 2, PCN20221219006.1: design_or_part_change -> unclear

### Synthetic notices (never part of an accuracy figure)

35 labelled notices, 35 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 70 | 60 of 70 (86%) | 0 | 8 | 50 of 70 (71%) | 0 | 0 |
| qwen | 2 | 70 | 40 of 70 (57%) | 0 | 26 | 33 of 66 (50%) | 0 | 0 |

#### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 | 0 |
| design_or_part_change | 0 | 8 | 2 | 0 |
| end_of_life | 50 | 0 | 0 | 8 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 8.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 8 | 8 of 8 (100%) | 0 | 0 | 4 of 8 (50%) |
| generic | 58 | 48 of 58 (83%) | 0 | 8 | 42 of 58 (72%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 14 | 14 of 14 (100%) | 0 | 0 | 10 of 14 (71%) |
| onsemi | 8 | 8 of 8 (100%) | 0 | 0 | 8 of 8 (100%) |
| Infineon Technologies | 8 | 8 of 8 (100%) | 0 | 0 | 0 of 8 (0%) |
| Analog Devices Inc. | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| Murata Electronics | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 4 (50%) |
| TDK | 8 | 8 of 8 (100%) | 0 | 0 | 8 of 8 (100%) |
| Vishay Siliconix | 8 | 2 of 8 (25%) | 0 | 4 | 2 of 8 (25%) |
| NXP USA Inc. | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| AMD | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| STMicroelectronics | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |

#### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 | 0 |
| design_or_part_change | 0 | 6 | 4 | 0 |
| end_of_life | 32 | 0 | 0 | 26 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 26.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 8 | 8 of 8 (100%) | 0 | 0 | 6 of 8 (75%) |
| generic | 58 | 30 of 58 (52%) | 0 | 24 | 23 of 54 (43%) |
| ti_pdn | 4 | 2 of 4 (50%) | 0 | 2 | 4 of 4 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 14 | 12 of 14 (86%) | 0 | 2 | 12 of 14 (86%) |
| onsemi | 8 | 8 of 8 (100%) | 0 | 0 | 0 of 8 (0%) |
| Infineon Technologies | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| Analog Devices Inc. | 8 | 4 of 8 (50%) | 0 | 4 | 4 of 8 (50%) |
| Murata Electronics | 4 | 0 of 4 (0%) | 0 | 4 | 0 of 4 (0%) |
| TDK | 8 | 6 of 8 (75%) | 0 | 2 | 6 of 8 (75%) |
| Vishay Siliconix | 8 | 0 of 8 (0%) | 0 | 4 | 0 of 8 (0%) |
| NXP USA Inc. | 4 | 0 of 4 (0%) | 0 | 4 | 2 of 4 (50%) |
| AMD | 4 | 0 of 4 (0%) | 0 | 4 | 0 of 0 |
| STMicroelectronics | 4 | 4 of 4 (100%) | 0 | 0 | 1 of 4 (25%) |

#### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

nimble against qwen: both right 20, neither 5.
- Only nimble right (10): synthetic_planted_start1_PCN20171214001, synthetic_planted_end2_202312017DN, synthetic_planted_end1_ADI_PDN_24_0077_Rev_-_Form, synthetic_planted_start2_HEMCG2-2681b_3.26.2018, synthetic_planted_start4_xcn11010, synthetic_planted_start6_PD_214_19_update, synthetic_planted_end5_PIN-SIL-003-2023-REV-0, synthetic_planted_start6_202312017DN, synthetic_planted_end3_xcn11010, synthetic_planted_start6_TDK_-_Ceramic_Capacitor_End_of_Life_Notification_to_Distributors_and_Reps__07172018__002_
- Only qwen right (0): none

#### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| quote_floor 0.3 | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| quote_floor 0.5 | nimble | 70 | 0 | 2 | 60 -> 58 | 0 -> 0 | 8 -> 10 | 50 of 70 -> 48 of 68 |
| quote_floor 0.7 | nimble | 70 | 0 | 13 | 60 -> 47 | 0 -> 0 | 8 -> 21 | 50 of 70 -> 42 of 57 |
| quote_floor 0.9 | nimble | 70 | 0 | 22 | 60 -> 38 | 0 -> 0 | 8 -> 30 | 50 of 70 -> 36 of 44 |
| close_category 0.05 | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| close_category 0.1 | nimble | 70 | 0 | 2 | 60 -> 58 | 0 -> 0 | 8 -> 10 | 50 of 70 -> 50 of 68 |
| routine_without_quote | qwen | 70 | 0 | 0 | 40 -> 40 | 0 -> 0 | 26 -> 26 | 33 of 66 -> 33 of 66 |
| quote_floor 0.3 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 70 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 70 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- quote_floor 0.5, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end5_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start2_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start4_PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end5_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start2_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start4_PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- close_category 0.1, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- close_category 0.1, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear

### Parts

Reference: the oracle pass, 12 parts.

| runner | runs | parts | same label and risk as the reference | flips | errors | issues per part | seconds per part | model calls per part |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 12 | 24 of 24 (100%) | 0 | 0 | 13.0 | 9.6 | 6.4 |
| qwen | 2 | 12 | 20 of 24 (83%) | 0 | 0 | 16.7 | 14.4 | 3.0 |

- qwen, run 1, LM317T: EOL/High, reference ACTIVE/Medium
- qwen, run 1, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
- qwen, run 2, LM317T: EOL/High, reference ACTIVE/Medium
- qwen, run 2, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
