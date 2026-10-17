# 01: The grading rule

**What to build:** `bom_scaffold/alternatives/labels.py` with a grading function that takes the original's and a candidate's DigiKey ProductDetails and returns a grade (`drop_in`, `functional`, `wrong`, `unknown`) and the parameters that decided it. Key parameters per category family live in one readable table (which decide the grade, which are package parameters, and which direction is "better"). Written apart from `check_candidate`; it may share a value parser, never the verdict. See the [spec](../spec.md).

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] Key-parameter table covers every category in the current 28-part recording
- [x] Equal, better, worse, different package, missing value and other-category cases graded as the spec says
- [x] Each grade names the parameters that decided it
- [x] Tests on hand-made parameter sets, no network

## Comments

- 2026-10-17 (done): `bom_scaffold/alternatives/labels.py` (`grade`, `RULES` for the 19 leaf categories in the recording), tests in `tests/test_alternative_labels.py`. A value the original leaves blank asks nothing of the candidate and is skipped; only a value the candidate lacks makes the grade `unknown`. A fixed regulator's output voltage must match; an adjustable one's range must reach. Parameters that rarely decide a replacement (quiescent current, PSRR, features) are left out of the table.
- 2026-10-17 (finding): DigiKey publishes no pinout, so `drop_in` means same package and mounting with every key parameter equal or better, not a checked pin-for-pin match. Example: TJA1050T against MCP2542FDT in SO-8 grades `drop_in`, though pins 5 and 8 differ in function. Recorded in the spec.
- 2026-10-17 (sanity run): graded the 397 parametric search results in the 28-part recording against their originals: 55 `drop_in`, 58 `functional`, 277 `wrong`, 7 `unknown`. Spot checks hold: MC7805CT gets L7805CV and LM340AT-5.0 as drop-ins; LTC2941 gets the BQ274xx gauges as functional (other package). Searches also return the original itself; the label builder (05) must leave it out.
