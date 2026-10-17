# 06: Score the benchmark against the labels

**What to build:** `run_benchmark` loads `labels.json` when present and adds, per row: candidates by grade at the finder cap (8) and the integration cap (3), precision (`drop_in`; `drop_in` + `functional`), recall per tier, and the W5 verdict against the grade. Totals per scenario, model variant, role and category, and a headline on labelled recall. Results `VERSION` 4. See the [spec](../spec.md).

**Blocked by:** 05

**Status:** ready-for-agent

- [x] Precision and recall per grade, tier, category and variant, at both caps
- [x] `unknown` grades left out of precision and recall, and counted
- [x] W5 verdict against grade in the report
- [x] Without `labels.json` the benchmark runs as before

## Comments

- 2026-10-17 (done): `bom_scaffold/alternatives/scoring.py`; rows carry `found` (every candidate the finder returned) and `labelled`; results carry `labelled` (totals per scenario, model and role, per category for the headline, the labelled headline, and the W5 outcome against the grade). `scripts/alternatives/benchmark.py` loads `labels.json` unless `--no-labels`. Results `VERSION` 4. Tests in `tests/test_alternative_scoring.py` and `tests/test_alternative_benchmark.py`; full suite 1238 pass.
- First result (28 parts, scenario `all`, Qwen): 14 of 23 at-risk parts get a drop-in or functional replacement among the 3 checked; 21 have one in the pool. Precision @3 56% drop-in, 62% drop-in or functional. Recall @8: notice 100%, DigiKey typed 68%, spec rule 0% (Qwen chooses no filter, so no parametric search: Qwen and no model are identical). The oracle raises hits to 18 but lowers precision @8 to 22% / 32%. All 39 checked candidates are Unchecked by W5, 19 of them drop-ins.
