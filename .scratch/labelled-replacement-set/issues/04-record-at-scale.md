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
