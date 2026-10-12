# The L4 session of 2026-10-12: bring-up, drift experiment, benchmark run

Record of tickets #39 and #40. The measurements are in the results files named below. The
bring-up figures (memory, load time, versions) were read off the Studio by the person running
the session and are not in any committed file or log; they are repeated here as reported.

What the proposal makes of the results: [proposal](proposal-nimble-evidence-researcher.md).

## What was run, and what was not

- Run: a sample of 34 notices (23 real, 11 synthetic) and 6 parts,
  `tests/data/lifecycle/pcn/benchmark_sample.json`, two runs per model. The sample was chosen by
  reading the labels, before any model was run, to fit a GPU session of about 30 minutes.
- Not run: the full set (299 labelled notices: 90 real and 209 synthetic; 47 recorded parts) and
  the third run. Ticket #40 asked for three runs on the full set; that is still open.
- Not recorded: 14 of the 21 targeted parts in `scripts/lifecycle/parts20_c.json` (DigiKey's
  change-notice quota ran out), so they are in neither the set nor the sample.

## Bring-up on one L4 (as reported)

| What | Result |
|---|---|
| GPU | L4, 23,034 MiB |
| Survived the Studio's stop and machine change | Nimble's model files, the vLLM environment, Qwen's weights |
| Did not survive | The Ollama program (it is installed in `/usr/local`, outside the Studio's home) |
| Ollama | Reinstalled as 0.40.3 (the T4 tests used 0.40.2). The installer's systemd service was disabled and Ollama was run as the Studio user |
| Nimble | Loaded in 70 s; 8,780 MiB of GPU memory |
| vLLM for Qwen | `--gpu-memory-utilization 0.45 --max-model-len 8192`: KV cache for 21,184 tokens, 9,130 MiB |
| Both loaded | 17,916 MiB of GPU memory; host memory 9 of 60 GB |
| Qwen's 8,192-token window beside Nimble | Fits |
| Forwarding | Ports 8000 and 11434 through one SSH session |
| Smoke test | Each model answered one made-up request (not a recorded notice) from the developer machine |

Times on the L4 are not comparable with the T4 times in the proposal's earlier measurements.

## Drift experiment (`nimble-drift-results.json`)

`python -m scripts.lifecycle.nimble_drift`: one category question about 10 labelled real notices,
four passes per setting (fixed order, shuffled, fixed, shuffled differently), three settings.

| Setting | Request fields | Requests | Category flips | Largest probability difference |
|---|---|---|---|---|
| default | none | 40 | 0 | 0.0000 |
| cache_prompt_top | `{"cache_prompt": false}` | 40 | 0 | 0.0000 |
| cache_prompt_options | `{"options": {"cache_prompt": false}}` | 40 | 0 | 0.0000 |

- 120 requests, no error, 112.3 seconds of model time (0.80 to 1.28 s per request).
- The drift was not reproduced: every answer about a notice was identical to four decimals under
  every setting. That is "not reproduced in a two-minute run", not "no drift" (see below).
- No request field that switches the prompt cache off was found. Both spellings tried gave the
  default's result, so nothing shows that the server reads them. Ollama's API documentation names
  no such field. The response's `usage` reports input and output tokens only, no cached count.
- The benchmark therefore used the default: no `--nimble-body`.

The benchmark run itself shows the drift. Between its two Nimble runs, eight minutes apart at most
and with other requests in between, the category probabilities differ on 31 of 34 notices, by up
to 0.0456 (`Ceramic_Capacitor_Product_07292016`), and the quote probability by up to 0.0603
(`SYST-12UKED913`). No final category and no quote changed.

## Benchmark run

Command (from `scripts/lifecycle/nimble_benchmark.py`, section "Smart run" of its notes):

```bash
python -m scripts.lifecycle.nimble_benchmark --sample tests/data/lifecycle/pcn/benchmark_sample.json --runs 2 --budget-minutes 30 --name nimble-benchmark-smart
```

| File | Content |
|---|---|
| `nimble-benchmark-smart-results.json`, `-report.md` | Main run, 17:08 to 17:16 UTC. Notice level: Nimble and Qwen. Part level: oracle and Nimble; Qwen failed on all 12 part rows |
| `nimble-benchmark-smart-qwen-rerun-results.json`, `-report.md` | Qwen alone, 17:18 to 17:24 UTC, after vLLM was restarted with a tool-call parser. Notice level and part level |
| `nimble-benchmark-smart-merged-report.md` | Both files scored together. The rerun's rows are named `qwen-rerun`; the main run's failed rows stay in it |

The merged report is produced offline by:

```bash
python -m scripts.lifecycle.merge_benchmark_results docs/lifecycle/nimble-benchmark-smart-results.json docs/lifecycle/nimble-benchmark-smart-qwen-rerun-results.json rerun docs/lifecycle/nimble-benchmark-smart-merged-report.md --sample tests/data/lifecycle/pcn/benchmark_sample.json
```

### What failed

- Qwen, part level, main run: 12 of 12 rows (6 parts, 2 runs) failed with
  `evidence_researcher_transport_failed` after one model call each (0.7 to 1.1 s).
- Cause, as reported from the session: vLLM answered the researcher's tool request with HTTP 400,
  "tool_choice=function ... requires --tool-call-parser to be set". The documented start command
  had no parser. The results file holds only the error type (`ModelClientError`), not that text.
- Fix: vLLM restarted with `--enable-auto-tool-choice --tool-call-parser hermes`, then Qwen was run
  again alone. `docs/model-tunnel.md` and the hint printed by `scripts/start_app.py` now carry
  the two flags. Whether the vLLM version in the Studio changed since September, when the command
  without them worked, was not checked.
- Nothing else failed: no notice row of either model has an error, in either file, and no row was
  cut by the time budget.

Because of the rerun, Qwen's notice-level answers exist twice, two runs each. The main run's are
`qwen` and the rerun's `qwen-rerun` in the merged report. Across those four runs Qwen's final
category changed on 1 of 34 notices (`PCN_445_Part_Number_Change`, `routine_change` in the fourth
run), its own category on 3 (`PCN_445_Part_Number_Change`, `CRP-19-11478`, `IPD-15-9234`) and its
quote on 5.

### Size of the run

| | Nimble | Qwen (main run) | Qwen (rerun) |
|---|---|---|---|
| Notice level, run 1 | 34 notices, 72 calls, 110 s | 34 notices in 27 groups, 75 s | 76 s |
| Part level, per part | 7.0 calls, 9.9 s | failed | 3.1 calls, 14.8 s |

The GPU session ended after the rerun.
