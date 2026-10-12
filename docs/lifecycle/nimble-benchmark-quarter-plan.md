# Quarter-size benchmark plan

The user reduced the next benchmark to approximately one quarter of the accepted full set
on 2026-10-12. The full set remains 299 labelled notices and 47 recorded parts.
The user subsequently stopped the benchmark after the second completed run per model;
the third run is no longer requested. Results are recorded in
`nimble-benchmark-quarter-run.md` and `nimble-benchmark-quarter-report.md`.

The next run uses `tests/data/lifecycle/pcn/benchmark_quarter_sample.json`: 75 notices,
40 real and 35 synthetic, and 12 parts. It retains every case from the earlier 34-notice,
6-part sample and adds coverage using label metadata, without consulting model results.
Real notices from all 12 manufacturers in the eligible recorded set are included.
This is a deliberately selected diagnostic sample, not a random population estimate.
Synthetic results remain separate from real-notice accuracy.

Run the unchanged classifier and researcher, with two runs per model and one oracle pass.
Keep the existing Opus labels unchanged. Confirm both model endpoints work before starting.
Qwen's vLLM must include `--enable-auto-tool-choice --tool-call-parser hermes`.
Use the default Nimble prompt-cache settings, as in the prior benchmark.

```powershell
python -m scripts.lifecycle.nimble_benchmark --sample tests/data/lifecycle/pcn/benchmark_quarter_sample.json --runs 2 --budget-minutes 60 --name nimble-benchmark-quarter
```

Expected L4 benchmark time is approximately 30-60 minutes, extrapolated from the earlier
sample rather than measured on this subset. The existing script's printed estimate uses
older conservative assumptions. The 60-minute budget prevents new requests from starting
once time expires; an in-flight request can finish later. If the budget is reached, retain
and report incomplete runs instead of claiming the requested runs finished.
At the checked AWS L4 rate of $1.68/hour, benchmark compute is about $0.84-$1.68, plus
Studio startup and model loading. Stop the Studio after collecting the results.

Expected outputs are `docs/lifecycle/nimble-benchmark-quarter-results.json` and
`docs/lifecycle/nimble-benchmark-quarter-report.md`. Preserve the earlier smart-sample results.
Record failures, completed run counts and coverage in the report and proposal. Issues #40
and #29 remain open; the user accepted this diagnostic evidence as enough to prioritize
Nimble improvements. The original full-set, three-run benchmark was not run. No real model
or DigiKey request was made while preparing this sample.
