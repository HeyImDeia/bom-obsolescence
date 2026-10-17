# 02: Store the recording gzipped

**What to build:** part and category fixtures saved as `*.json.gz`; `FinderRecording` reads both plain and gzipped files, so old fixtures still replay. Move the current 28 parts to gzip. `record.py`'s size budget applies to the compressed size. `parts.json` and `labels.json` stay plain. See the [spec](../spec.md).

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] Replay reads `.json` and `.json.gz`
- [x] New recordings are written gzipped
- [x] The 28 recorded parts replay with no gap and the benchmark results are unchanged

## Comments

- 2026-10-17 (done): `read_json` / `write_json` in `recording.py`; parts and categories are written as `.json.gz` with a fixed gzip header (same value, same bytes). A plain `.json` still replays, and `read_json` finds the twin of either name. The 28 parts and 19 categories were moved: 6.2 MB to 768 KB, about 7 MB projected for 250 parts. Benchmark results before and after are identical. Full suite: 1216 tests pass.
