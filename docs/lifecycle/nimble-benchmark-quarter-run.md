# Quarter-size benchmark results, 2026-10-12

The user reduced the next benchmark to 75 notices and 12 parts, then requested stopping
after the second completed run per model. The saved set contains 40 real notices and
35 synthetic notices, two runs each of Nimble and Qwen, and one oracle pass. It has
300 notice answers and 60 part rows, including the oracle's 12 rows. No third-run answer
was recorded. Every requested notice and part is present in both runs, with zero errors.

The main run lasted 23.25 minutes. Including the final-part recovery, it lasted 24.19
minutes. These times exclude Studio bring-up and later idle time. Both models were loaded
on one L4, using Ollama 0.40.3 and vLLM 0.31.0. The recorded labels are unchanged.
The user was told that GPU work had finished and the Studio could be stopped.

| Measurement | Nimble | Qwen |
| --- | --- | --- |
| Real-notice category acceptable, 40 notices twice | 66/80 | 60/80 |
| Accepted real-notice quotes, answers with a quote | 56/74 | 33/76 |
| Real notices ending unclear | 16/80 | 18/80 |
| Synthetic category acceptable, 35 notices twice | 60/70 | 40/70 |
| Accepted synthetic quotes | 50/70 | 33/66 |
| Absolute safety-rule violations, real and synthetic | 0 | 0 |
| Final-category changes between runs, real and synthetic | 0 | 0 |
| Supporting-quote changes between runs, real and synthetic | 0 notices | 3 notices |
| Part label and risk matching the oracle | 24/24 | 20/24 |
| Mean seconds per part | 9.57 | 14.38 |

This subset favors Nimble for further development. It is a deliberately selected diagnostic
sample, preserves the earlier difficult cases, and covers 12 manufacturers at notice level.
It is not an untouched or random evaluation set. Forty real notices repeated twice are
40 distinct cases, not 80 independent cases. Synthetic cases are reported separately.
The part reference also depends on extraction and the existing notice rules; it is not
independent human ground truth. Production remains on Qwen.

## Recovery of the final saved row

The normal Ctrl+C stop occurred immediately after Qwen completed TDA8037TT/C1J in run two.
The process stopped before that final row reached the 30-second checkpoint. Only that
part was rerun with Qwen, once, with the same configuration and assessment date. Its row
was added to run two, with explicit recovery metadata. The separate raw recovery file
preserves the rerun and its oracle row. The main file retains the originally requested
three runs in metadata, alongside the final two-run scope and the user's stop reason.

## Nimble improvement priorities

1. Mixed discontinuance and process-change wording. `PTN-SIL-015-2026-REV-0` remains a
   real termination notice that Nimble calls routine before the guard makes it unclear.
2. Quote selection on long or difficult layouts. `SYST-02AMFX809` and `RAA-A-25-0001`
   become unclear without a supporting quote. Diagnose candidate coverage and selection
   before changing the requirement for evidence.
3. The shared end-of-life guard. `054-21`, `CRP-19-11478`, `JAON-13YWCO205` and
   `PCN20210720001.1` remain false alarms. A guard change must retain both safety rules
   and be tested for both model pipelines.
4. Quote quality beyond verbatim matching. Eighteen of Nimble's 74 real-notice quotes
   are not accepted by the fixed labels, even though the sentences come from the text.

A 0.5 quote-probability floor reduces Nimble's acceptable real-notice answers from 66 to
59 in the offline replay. Do not adopt it as an improvement from these results. The
routine-without-quote replay improves two answers about one notice, RAA-A-25-0001;
that is one diagnostic case and does not establish a safe general relaxation.
No classifier, prompt, safety rule, label or production setting was changed in this run.

## Evidence

- `nimble-benchmark-quarter-results.json`: combined saved evidence, with recovery metadata.
- `nimble-benchmark-quarter-recovery-results.json`: the raw final-part rerun.
- `nimble-benchmark-quarter-report.md`: scoring, safety rules, failures and offline replays.
- `nimble-benchmark-quarter-session.json`: hardware, serving versions, smoke tests and hashes.
- `tests/data/lifecycle/pcn/benchmark_quarter_sample.json`: the selected notices and parts.

The original 299-notice, 47-part, three-run benchmark remains unrun. Issues #40 and #29
remain open. The user accepts the current evidence as enough to prioritize Nimble improvements.
