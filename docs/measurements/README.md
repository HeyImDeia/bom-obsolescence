# Measurement records

Outputs of measurement runs that are not tests. They exist so a figure quoted in a
document can be traced back to the run that produced it.

Nothing here is a fixture and nothing here is a test expectation:

- no test reads these files;
- they are not evidence about any part, and they must not be used as an input to a
  code path. The DigiKey release on `tests/fixtures/digikey/` is the only recorded
  API data the tests may see;
- a live run is a snapshot of a live catalogue on one day. DigiKey's answers drift,
  so a number in one of these files is a measurement of that day, never a baseline
  to assert against. The guard constants in `tests/test_public_corpus.py` are raised
  only from the deterministic offline measures.

| File | What it is | Run with |
|---|---|---|
| `2026-10-16-lookup-confirmed-production.txt` | Measure 4, lookup-confirmed identity: 302 eligible lines, 193 unique part numbers, 135 confirmed, 165 no record, 2 conflicts, 0 errors | `python scripts/corpus_lookup_measure.py --live` on `f8452ea` |
| `2026-10-16-lookup-confirmed-production-first-capture.txt` | The same measure before the distributor-number rule was widened: 274 eligible lines, 165 unique part numbers, 119 confirmed. Kept because this run is what showed the rule was too narrow | `python scripts/corpus_lookup_measure.py --live` on `977e878` |

Both ran against **production** (`api.digikey.com`) on 2026-10-16, one DigiKey
search per unique part number, with one client and one OAuth token for the run. The
reports that quote them are the "Follow-up, 2026-10-16" sections of
`docs/ingestion-branch-comparison.md`.

One amendment: the Windows console mangled the umlaut in `Würth Elektronik` in the
second file's captured bytes; it is written correctly here. Nothing else in either
file is altered, and each file's own header states what was done to it.
