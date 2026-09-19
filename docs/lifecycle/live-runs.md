# Live runs (W3 lifecycle)

The 2026-09-18 run had no working change-notice login, so Qwen saw no notices; these are the
2026-09-19 runs. Both: `lookup_lifecycle` → `invoke_evidence_researcher` (Qwen3-8B-AWQ on the Lightning T4,
vLLM, one request at a time) → `assess_lifecycle`, one pass over 20 parts each, real DigiKey
data. The driver called the researcher on **every** part; the real flow skips it for a clean
Active part (see "How often Qwen runs"). The driver and part lists are now
`scripts/lifecycle/live_e2e.py`, `parts20.json` (run 1) and `parts20_b.json` (run 2); the raw
results stay outside the repository (`tmp/live_e2e_2026-09-18/results_2026-09-19.json`,
`results_b_2026-09-19.json`).

Open problems are in [open-issues.md](open-issues.md).

## Run 1 (2026-09-19 re-run of the 2026-09-18 parts, new DigiKey login)

| Result | Parts |
|---|---|
| Lookup, research and assessment complete | 8 |
| Research partial, assessment complete | 10 |
| Research failed: request over the size limit (ATMEGA168-20PU) | 1 |
| Everything failed: ambiguous part (AMS1117-3.3) | 1 |

9.5 minutes, no rate-limit retries. Qwen read real change notices for the first time and
classified 24: 14 end of life, 8 design or part change, 2 unclear.
NE555P: ACTIVE/Low with design changes dated 2026-03-27 and 2025-02-12.

## Run 2 (2026-09-19, 20 other parts)

LM358P, TL072CP, LM324N, NE5532P, SN74HC595N, L7805CV, LM2596S-5.0/NOPB, ATTINY85-20PU,
PIC16F877A-I/P, MAX232CPE, ULN2003AN, IRF9540NPBF, TL431ACLP, AD620ANZ, OP07CP, CD4017BE,
ADC0804LCN/NOPB, AT89S52-24PU, SN74LS00N, LM386N-1/NOPB.

16 fully complete, 4 with partial research (a notice could not be read); no crash or rejected
request. 11.6 minutes. Results: ACTIVE/Low 11, ACTIVE/Medium 6 (a notice was `unclear`),
OBSOLETE/High 2 (MAX232CPE, ADC0804LCN/NOPB), EOL/High 1 (LM386N-1/NOPB). Qwen classified 27
notices: 15 design or part change, 8 unclear, 4 end of life.

## Fixed because of these runs

- `Discontinued at DigiKey` spelling (LTC1050CN8): now UNKNOWN with the explanatory note.
- Change-notice calls: cached per client, one per part instead of two (endpoint quota: 50).
  Lookup and research must share one client (`_default_digikey_client`).
- ATMEGA168-20PU: the request-size limit counted each evidence record three times; it now
  counts what the model sees. Live: the part completes.
- AMS1117-3.3: Python builds `identity_mismatches`; Qwen no longer returns it. Live: 8 of 8
  tries complete (7 of 8 failed before).

## Classification checks

- **LM317T** (Active at DigiKey, EOL/High): correct. A 2023 TI discontinuance notice with a
  last-time-buy names LM317T (exact text match on the whole PDF, not the affected-parts
  table), plus an undocumented DigiKey "PCN Obsolescence/EOL" entry. The 2016 box-label notice
  was not the cause; it was skipped as over 40 pages.
- **LM386N-1/NOPB** (Active at DigiKey, EOL/High): likely a false alarm. The TI notice
  reinstates devices earlier announced as discontinued.
- The end-of-life word guard turned four model answers into `unclear`; two look like passing
  mentions of "discontinued".

## Why several notices are read, not only the newest

A newer notice does not cancel an older one, and the discontinuance is often not the latest
notice (LM317T: a 2023 discontinuance sits next to 2018 and 2016 routine notices). Up to 10
PDFs are fetched, newest first; up to 6 are classified. Routine ones are read and then dropped
from the evidence, which costs time.

## How often Qwen runs (real flow)

`research_if_needed` skips Qwen only for a lookup that is complete, has no issues, and holds
one clean Active status record (no end-of-life or discontinued flag, no last-buy date, no
change notice). Estimated from the saved results (upper bound on skips; a part with only
routine notices would still run Qwen): run 1 skips 3 of 20, run 2 skips 2 of 20, so Qwen
would run on about 35 of 40 parts. The sample is biased toward old parts; a BOM of newer parts
and passives would skip more.

## Timing and quota

About 25 to 40 seconds per part when Qwen runs, about 12 seconds without records. The
change-notice endpoint allows 50 calls per window; roughly 43 were used on 2026-09-19 (an
estimate), so little room is left before the window resets.
