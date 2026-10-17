# 04: Record the set in resumable runs

**What to build:** `record.py` gains `--digikey-budget N` and `--notice-budget N`, which stop a run cleanly once spent so the next run resumes, and a `--labels` pass that records the ProductDetails the label pool needs (DigiKey Substitutes and notice successors carry no parameters), like `--oracle` today. Then the set from issue 03 is recorded live, with Qwen on Modal and the oracle pass. Each part with no lifecycle in `runs/` spends one change-notice call (50 per window, shared by the team). See the [spec](../spec.md).

**Blocked by:** 02, 03

**Status:** ready-for-human (the live runs spend the team's DigiKey quota and Modal GPU time)

- [x] Both budgets stop a run cleanly and the next run resumes
- [x] `--labels` adds only missing calls
- [ ] Every part in `parts.json` replays with no gap in every variant
- [ ] Compressed recording within the size budget

## Comments

- 2026-10-17 (code done, not run): `CallBudget` / `BudgetSpent` in `recording.py`; `record.py --digikey-budget N --notice-budget N` for the main run, `--oracle` and `--labels`. A run stops between parts with a reserve of 25 calls; a part that still runs past the limit is not saved. The lifecycle check's own DigiKey calls are not counted. Tests in `CallBudgetTests`.
- `record --parts tests/data/alternatives/parts_drawn.json --plan`: 226 parts to record, all 226 need a live lifecycle check, so about five change-notice windows of 50. Then `--labels` on the same file.
- Not run: the user stopped live data pulls on 2026-10-17. Waiting for their go-ahead on DigiKey, the team's change-notice quota and Modal GPU time.
- 2026-10-17 (window 1, user's go-ahead): recorded with `--no-model --notice-budget 50`; the user chose no model to save GPU cost, since on the first 28 parts Qwen chose no filter and its rows equal the no-model rows. 50 parts (the first in category order: 24 passive, 12 discrete, 12 MCU, 2 op-amp), 250 DigiKey calls, 50 change-notice calls, no rate limit. Then `--labels`: no stop. A part holding a rate-limited or quota answer is now never saved (`transient_errors`) and stops the run.
- `scripts.alternatives.labels` and `scripts.alternatives.benchmark` now default to `benchmark_parts()`: parts.json plus every recorded part of parts_drawn.json. 78 parts (65 at risk, 13 controls).
- Result, scenario `all`, at-risk: 48 of 65 get a candidate; 38 of 65 get a drop-in or functional replacement among the 3 checked (48 have one in the pool); precision @3 70% drop-in, 75% drop-in or functional. Oracle (upper bound for any model): 42 of 65, precision @3 42%. W5 checks: all 109 checked candidates Unchecked, 65 of them drop-ins.
- 176 parts left: about four more windows. Skewed by category until then.
