# 03: Sample about 250 parts from DigiKey

**What to build:** a lifecycle status filter on `DigiKeyClient.keyword_search` (status ids read from the response's `FilterOptions`, never invented), and `scripts/alternatives/sample_parts.py`, a live command run once that draws about 215 at-risk parts (Obsolete, Last Time Buy, Not For New Designs, Discontinued at DigiKey) and about 35 Active controls across at least 12 categories, keeping only parts whose ProductDetails publish every key parameter of their category (issue 01). It saves its search answers so the draw can be repeated offline, and appends to `parts.json` with a `why` per part. The 28 current parts stay. See the [spec](../spec.md).

**Blocked by:** 01

**Status:** ready-for-human (only the last 3 pages are missing; live calls need the user's go-ahead)

- [x] Status filter on `keyword_search`, tested on a saved answer
- [x] At least 12 categories, about 215 at-risk parts and 35 controls
- [x] Parts missing a key parameter are dropped and counted
- [x] Deterministic from the saved search answers

## Comments

- 2026-10-17 (done): `status_ids` on `DigiKeyClient.keyword_search` (`StatusFilter`; ids from `FilterOptions.Status`: Active 0, Obsolete 1, Discontinued at DigiKey 2, Last Time Buy 4, Not For New Designs 7). `bom_scaffold/alternatives/sampling.py` and `scripts/alternatives/sample_parts.py` (`--offline`, `--write`); tests in `tests/test_alternative_sampling.py`.
- DigiKey answers HTTP 400 when offset + limit passes 300, so pages come from the first 300 results of each search (seeded offset). A bias toward DigiKey's own order; recorded in the spec.
- Key-parameter rule relaxed to "all but one, and the package": the strict rule dropped 248 of 250 "Specialized" parts (DigiKey gives that category no operating temperature) and most fixed LDOs (no maximum output voltage).
- 92 of 95 pages saved under `tests/data/alternatives/sampling/` (600 KB). The user stopped live calls before the last three (879: Last Time Buy, Discontinued at DigiKey, Active), so RF transceivers make up their at-risk quota from Obsolete and have no controls.
- Drawn offline into `tests/data/alternatives/parts_drawn.json`: 226 parts over 19 leaf categories (11 coarse ones). With the 28 current parts: 213 at-risk and 41 controls. Not in `parts.json` yet: the benchmark's part set holds recorded parts only, and `PartSetTests` still expects 3 to 5 controls; update that test when the drawn parts move in.
