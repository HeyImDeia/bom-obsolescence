# 05: Build labels.json from the recording

**What to build:** an offline command that builds `tests/data/alternatives/labels.json` from the recording: the candidate pool per part (every candidate any variant produced after merge, every DigiKey Substitute, every parametric result, every notice successor), each graded by the rule from issue 01 and given its tier (`notice`, `digikey_typed`, `spec_rule`). `notice` or `digikey_typed` labels graded `wrong` are listed as conflicts. Corrections go in `label_overrides.json`, one reason per entry. See the [spec](../spec.md).

**Blocked by:** 01 (develop on the 28 recorded parts; rerun after 04)

**Status:** ready-for-agent

- [x] Pool, grade, tier and basis for every Labelled Candidate
- [x] Conflicts listed; overrides applied with their reason
- [x] Rebuilding from the same recording gives the same file
- [x] Tests on a small hand-made recording

## Comments

- 2026-10-17 (done on the 28 parts): `label_part` / `build_labels` in `labels.py`; `python -m scripts.alternatives.labels` writes `tests/data/alternatives/labels.json` (`--check` fails when it is stale); `record --labels` (`record_label_calls`) adds the notice texts and the missing ProductDetails. Run live on the 28 parts: about 150 DigiKey ProductDetails calls and 64 notice downloads, no change-notice quota. Recording now 1.2 MB.
- Notice tier: Python reads the original's own table row and phrases such as "new ordering code is"; a group's first name DigiKey knows **in the original's leaf category** becomes the label (a name in another category is a neighbouring row of a long parts list). Real hits: MC7805CT→MC7805CTG, SQ3585EV→SQ3585CEV-T1_GE3, TJA1050T→TJA1057CT/0Z, IR2011PBF→IR2011STRPBF, BGS13GA14→BGS16GA14.
- Conflicts only for sources that claim the part can serve: a notice, or a DigiKey `SubstituteType` of Direct, Parametric Equivalent, MFR Recommended or Upgrade. "Similar" claims nothing, so the rule calling it wrong is no conflict (MC78M05 at 500 mA for a 1 A MC7805CT).
- Only the first 20 DigiKey Substitutes get ProductDetails (`SUBSTITUTE_LOOKUPS`); the rest stay `unknown` and are listed as gaps (55 on the 28 parts, mostly the capacitors with 50+ substitutes).
- Result on 28 parts: 20 with a drop-in, 25 with a drop-in or functional replacement; 6 conflicts.
