# Ingestion and identity: main vs the two feature tips

Measured 2026-10-15 on Windows, Python 3.14, against `origin` with the operator's
DigiKey credentials. Three trees:

| Tree | Commit | Date | Tests |
|---|---|---|---|
| `main` | `7ac503a` | 2026-10-08 | 734, OK |
| `feat/flexible-ingestion` | `e7df059` | 2026-10-10 | — |
| `feat/vendor-link-identity` (the last push) | `6fd3538` | 2026-10-13 | 908, OK |

`main` has no `tests/data/public_boms` and no `scripts/corpus_measures.py`; both
arrive with the flexible-ingestion branch. The corpus is data, so `main`'s code
was run over the same files.

## How it was measured

- **Offline:** `ingest_bom` → `prepare_identity` → `lookup_subject` for every
  line. State counts and lookup subjects, no network.
- **End to end:** `coordinate_bom(..., full_lines=False)` with an injected no-op
  Alternative Finder, so a run is the identity path plus DigiKey lookups only —
  no model, no W4.
- **Live vendor links:** the real `VendorFetcher` (browser headers, robots,
  2 s per host, SQLite cache) read all 44 usable product links once. Live
  fetching of Amazon and Adafruit pages per run is the open ToS decision recorded
  in [decisions.md](decisions.md); this run accepted it.
- **Guards:** `python -m unittest discover -s tests -t .` and
  `python scripts/corpus_measures.py`.

## The three new files

Not in the repo; supplied from Downloads. End-to-end figures are lines that
reached `state: "resolved"` and got a lifecycle result.

| File | Lines | main | `e7df059` | HEAD (after the push) |
|---|---|---|---|---|
| CubeSatSim v2.1 By Board (CSV) | 112 | **0 resolved**, 0 subjects | 0 resolved, 0 subjects | **46 resolved**, 49 subjects, 46 looked up |
| test2 ubertooth newline headers (CSV) | 27 | 23 resolved, 21 looked up | 23, 21 | 23, 21 |
| test3 Mutable Streams (XLSX, 2 sheets) | 56 | **0 resolved**, 0 subjects | 3 resolved, 12 subjects | 3 resolved, 12 subjects |

**By Board.** `main` can do nothing with it: 112 lines, 0 lookup subjects, all
112 end `lifecycle_blocked_by_identity`, no DigiKey call made. HEAD resolves 46,
and the split matters:

- 43 come from a part number read out of the `Source URL` cell (a DigiKey
  product path names the MPN) with the manufacturer confirmed by the DigiKey
  lookup. No page is fetched for these.
- 3 come from the vendor product-link path: `MPU6050 GY-521 → MPU-6050 (TDK
  InvenSense)` and `RTL-SDR → R860 (Rafael Micro)` twice, all at confidence 0.6.
- 30 of the 44 left the line unresolved with `vendor_page_no_mpn`: 4 Octopart
  BOM-tool links, both rpilocator search links and the GitHub tree link publish
  no product name at all, and the other 26 name something DigiKey will not match
  closely enough (`SABRENT USB External Stereo Sound Card Adapter…`, `GPIO
  Stacking Header for Pi A+/B+/…`). Retail `<title>` strings are the wall.
- 11 of the 44 links are DigiKey's own product pages. They answer 403. Two are
  recorded as blocked, the host is stopped for the run, the other 9 lines get
  `service_unavailable`, and the run drops to `partial`.
- Remaining: 7 ambiguous (`manufacturer_conflict`, `manufacturer_not_confirmed`),
  49 unresolved, 10 unsupported.

**test2** is the same data as `tests/data/public_boms/ubertooth-zero-bom.csv`,
byte-different only in LF vs CRLF inside the header cells. All three trees give
23/27 with the same rows. The 4 misses are 3 Xicon rows where the part number
equals the Mouser number (`301-330-RC`) and one row with no part number.

**test3 (Mutable Instruments Streams)** has no part-number column: `Ref. Mouser`
is accepted as `distributor_pn`, so identities are read from the value column.
`main` finds nothing at all. `e7df059` and HEAD find 12 candidates in the
description, 3 of which the lookup confirms. The other 44 are unresolved by
design: 27 `value_only`, 10 `distributor_only`, 6 `missing_identifier`,
1 `unrecognized_identifier`. No file in the corpus has this shape.

## The public corpus

19 files exist on all three trees. The 20th, `cubesatsim-main-v2.1.0-bom.xls`,
was added by the last push.

| | main | `e7df059` | HEAD |
|---|---|---|---|
| BOM Lines | 1327 | 1327 | 1327 |
| resolved | **542** | 554 | **554** |
| ambiguous | 364 | 369 | 370 |
| unresolved | **399** | 382 | **381** |
| unsupported | 22 | 22 | 22 |
| lookup subjects | **838** | 855 | **856** |
| tests | 734 | — | 908 |

Where main → HEAD moves, per file:

| File | main res / subj | HEAD res / subj | What moved it |
|---|---|---|---|
| chipwhisperer-openadc-bom.xlsx | 0 / 23 | **11 / 24** | content-verified unnamed columns, description reading |
| limesdr-mini-1v3-bom.xls | 79 / 79 | **80 / 80** | part number read from the description |
| mch2022-badge-bom.csv | 108 / 241 | 108 / **247** | same |
| olimex-a20-lime2-rev-m-bom.ods | 0 / 97 | 0 / **101** | same |
| pocketbeagle-bom.csv | 0 / 0 | 0 / **3** | first candidates this file has had |
| libresolar-mppt-2420-hc-bom.csv | 37 / 37 | 37 / **39** | description reading, plus the `B3B-PH-K` line below |
| vesc-bldc-4.12-bom.ods | 0 / 0 | 0 / **1** | description reading |
| the other 12 files | — | identical | — |

No file lost a resolved line and no file gained unresolved lines: main → HEAD is
+12 resolved, +18 subjects, −18 unresolved, +6 ambiguous.

Over 20 files, main is 549 resolved / 845 subjects and HEAD is **561 / 863**,
the difference being the added file (7 lines, all 7 resolved, part-number and
manufacturer columns accepted).

## What the last push is worth

On the corpus, the push contributes exactly:

- `cubesatsim-main-v2.1.0-bom.xls` as a 20th file: 7 lines, 7 resolved.
- One lookup subject in an existing file: `libresolar-mppt-2420-hc-bom.csv#26`.
  The part-number cell holds a KiCad footprint name,
  `JST_PH_B3B-PH-K_1x03_P2.00mm_Vertical`; the push reads `B3B-PH-K` out of it.
  It was `unresolved`/`description_only`, now `ambiguous` with that candidate.
  A true positive, and the only such line in 1,327.

The vendor-link feature itself fires on **0 of the 1,334 corpus lines**, because
no corpus file has a `part_url` column. The corpus holds 323 URLs in total, all
under headers that earn no link role: 306 under `Datasheet` / `DK_Datasheet_Link`
(`datasheet_url`), 6 under `Description`, 7 under `Your Instructions / Notes`.
For those three measures, removing `sources/` changes nothing.

On the three new files it buys the By Board's 46 resolved lines, 3 of which come
from reading a page. Its cost there is the 11 requests to DigiKey product pages,
the 9 skipped lines and the `service_stopped` issue.

## Open items

1. **Do not fetch a vendor page for a DigiKey product page.** When the
   `part_url` is a DigiKey detail page, or the identity already carries an
   observed `distributor` in namespace `Digi-Key`, the line is known
   unresolvable and the page always answers 403. That is 11 requests, 9
   `service_unavailable` lines and a `partial` run per By Board run.
2. **The corpus cannot guard the vendor path.** Either add a file with a real
   `Source URL` column or add the By Board CSV to `tests/data/public_boms`. Any
   regression in `sources/` is invisible to `tests/test_public_corpus.py` today.
3. **`test2_ubertooth_newline_headers.csv` tests nothing new.** It is
   `ubertooth-zero-bom.csv` with the line endings changed, and both land on
   23/27. Drop it, or make it a real variant (a header with a genuinely missing
   field, a shifted row).
4. **Streams is not a resolution target.** No part-number column means 44 of 56
   lines can never resolve without a distributor-to-MPN step that does not
   exist yet. Keep it as an ingestion-shape case, not a resolution baseline.
5. **Name matching resolves 3 of the 29 pages that published a name.** Of the 44
   links, 11 never returned a page (DigiKey) and 4 published no name (Octopart).
   Amazon titles are the limiting factor, not the fetcher or the catalogue.

## Reproduce

```bash
# guards, on any tree
python -m unittest discover -s tests -t .
python scripts/corpus_measures.py            # per-file lines/columns/lookup/resolved

# the state split the measures script does not print
python - <<'PY'
from collections import Counter
from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity
path = "tests/data/public_boms/ubertooth-zero-bom.csv"   # any BOM file
lines = ingest_bom(path)["value"]
print(Counter((prepare_identity(l, [])["value"] or {}).get("state") for l in lines))
PY
```

The end-to-end and live vendor figures need a probe that calls
`coordinate_bom(..., full_lines=False, alternative_finder=<no-op>)` and, for the
live part, `VendorFetcher(SourcesCache(...))` plus `identify_page` and
`resolve_name` per link. The probe was not committed; the numbers above are from
it, and the fetch cache it wrote lives outside the repo.

## Follow-up, 2026-10-16: row-level manufacturer fallback

Measured on `main` (`5794b8e`, which contains `feat/vendor-link-identity` via the
`release/v2` merge `345cf55`) after Workstream 1 of the corpus identity handoff:
when the accepted manufacturer column's cell is empty on a row, a populated
repeated-header alternate manufacturer cell may supply the manufacturer under the
primary cell's own validation and provenance rules. No network was used.

`mch2022-badge-bom.csv` is the only file the change moves:

| | before | after |
|---|---|---|
| resolved | 108 | **243** |
| ambiguous | 143 | **10** |
| unresolved | 50 | **48** |
| lookup subjects | 247 | **249** |

Transitions, per row (no row moved down):

- 133 ambiguous → resolved: `manufacturer_not_observed` was their only reason.
- 2 unresolved → resolved: `C18594` with the alternate `Boomele`, where the
  part-number cell repeats the LCSC number. With no manufacturer that is
  `distributor_only`; with a manufacturer (primary or fallback) the repeated cell
  is a candidate, as it already is for a primary manufacturer. Known limit: the
  value is an LCSC code, so a lookup on it will likely find nothing.
- 10 stay ambiguous: 6 with `identifier_from_description`, 4 with
  `identifier_whitespace_removed`; their other reasons are unchanged and they
  keep (or keep not having) a lookup subject exactly as before.
- The 2 rows whose alternate manufacturer cell says `DNP` were already
  `unsupported` (`not_populated`) and do not move; the fallback rejects markers.

Corpus-wide: measure 2 863 → **865**, measure 3 561 → **696** of 1,334; measures 1
(11/20 files) and every other file are unchanged. The guard constants in
`tests/test_public_corpus.py` were raised to the new numbers.

False-positive review of the 135 newly resolved lines:

- Prefix rules agree with the fallback manufacturer on 133; `W25Q16JVUXIQ` with
  `Winbond Elec` (2 rows) differs from the rule name `Winbond` only in name form —
  same company, the observed name is kept, note only.
- 7 rows have both manufacturer cells populated and disagreeing (`Yageo` vs
  `CCTC`): the primary stays authoritative and the conflict is exposed in the
  explanation. 91 `UNI-ROYAL` vs `Uni-royal` rows agree case-insensitively and stay
  silent.
- `Alt Manufacturer` and `Manufacturer 2` columns never fall back, and a repeated
  column paired with an alternate part number never falls back either; the
  existing alternate pairing is unchanged (unit-tested).

Files changed: `bom_scaffold/bom/identity_rules.py` (shared manufacturer-cell
validation, including a new marker rule that also covers primary cells; the
fallback and the conflict note), `tests/test_prepare_identity.py` (11 new tests),
`tests/test_public_corpus.py` (raised floors), this report and
`docs/bom-ingestion-notes.md` (rule text). Full suite: 1,142 tests, OK (one
`test_ui_server` flake on one run that passes in isolation, unrelated).

## Follow-up, 2026-10-16: part numbers recovered from non-identifier cells

Workstream 2 of the same handoff, on top of the row-level manufacturer fallback
(commit `e6ca983`). Measured on the branch, no network. A whole value in a column
the identity does not read may supply a candidate part number when the
part-number cell is empty, absent or only a value: a column accepted as
`package`, or a column the mapper rated `maybe` as part number or package. The
candidate stays ambiguous for an exact part-number lookup to confirm.

`hackrf-jellybean-bom.ods` (`Footprint` holds the ordering code) and
`odrive-v3.4-24v-bom.csv` (`LibRef`, a `maybe` part-number column at 0.78) are the
only two files the change moves:

| file | | before | after |
|---|---|---|---|
| hackrf-jellybean-bom.ods | resolved / ambiguous / unresolved | 0 / 18 / 94 | 0 / 92 / 20 |
| | lookup subjects | 0 | 74 |
| odrive-v3.4-24v-bom.csv | resolved / ambiguous / unresolved | 0 / 3 / 38 | 0 / 25 / 16 |
| | lookup subjects | 0 | 22 |

Corpus-wide: measure 2 865 -> **961**, measures 1 (11/20 files) and 3 (696)
unchanged, and every other file keeps exactly the states it had. The guard floor
for measure 2 in `tests/test_public_corpus.py` was raised to 961. All 96
transitions are `unresolved` -> `ambiguous`; nothing was resolved by this change,
which is the point: a recovered value is a candidate, never an identity.

False-positive review of all 96 changed lines:

- hackrf: 74 rows, 18 distinct part numbers, each an orderable code and the file's
  own `Manufacturer` cell agreeing with the prefix rule (`ERJ-3GEYJ101V` /
  Panasonic, `GRM188R71C104KA01D` / Murata, `BLM21PG221SN1D` / Murata).
- odrive: 22 rows, 22 distinct part numbers, all real (`GRM188R61C225KE15D`,
  `EEEFP1E471AP`, `MBR140SFT1G`, `RC0603FR-0722RL`, `NCP15XH103F03RC`,
  `STM32F405RGT6`, `AD8418WBRZ`). This file has no manufacturer column, so all 22
  also carry `manufacturer_not_observed` and wait on a lookup.
- The scan that motivated the workstream counted 77 prefix-rule cells in the
  hackrf `Footprint` column and 24 in the odrive `LibRef` column; 74 and 22 become
  candidates. The hackrf three: two rows (`U5`, `U3`) keep the part number their
  `Value` cell already gives (`TPS62410`, `W25Q80BV`) although the footprint reads
  the fuller `TPS62410DRCR` / `W25Q80BVSSIG`, and one row (`C6`,
  `LMK212BJ475KD-T`, Taiyo Yuden) is left alone because the `LM` rule is two
  letters long and filed for Texas Instruments. The odrive two are the same
  `STM32F405RGT6` and `AD8418WBRZ` rows, whose `LibRef` value is unhinted.
- Negative cases, unit-tested: `MICRO_JST_7`, `microUSB3B_SM_v2`,
  `R-EU_R0402_TI_0R`, `MX25U1635EM1I-10G_SOP8_150mil` (EDA footprint and symbol
  names), `SOT-23-5`, `0402`, `12V`, `C12`, `4.7uF`, `10k`, `SOD-123FL`, `5x3.2mm`
  (packages, ratings, values, dimensions, designators), `BAT54` (the `BAT` rule is
  a `Multi-source` entry, which never corroborates), and notes, quantity,
  designator and link cells, which are never read.

Known limits: nothing is recovered when the only hint is a two-letter rule; a
footprint that hides an MPN behind an underscore or a package suffix
(`W25Q40EWUXIE_8-USON`, `MX25U1635EM1I-10G_SOP8_150mil`) is left alone, which is
the price of keeping EDA names out; a usable part-number cell is never overridden;
and lines with only a distributor number are untouched, which is where Workstream 4
belongs.

Files changed: `bom_scaffold/bom/identity_rules.py` (the recovery rule, the new
`identifier_from_other_column` reason and its addition to the lookup-settles set),
`scripts/corpus_measures.py` (per-state counts, so transitions are readable),
`tests/test_prepare_identity.py` (10 new tests), `tests/test_public_corpus.py`
(raised floor), `docs/bom-ingestion-notes.md` and
`docs/bom-ingestion-io-contract.md` (rule text). Full suite: 1,152 tests, with one
`test_ui_server` failure (`test_rejected_uploads`) that passes in isolation and is
the same flake the Workstream 1 run saw.

## Follow-up, 2026-10-16: measure 4, distributor numbers, and the vendor-link fixture

Workstreams 3 and 4 of the same handoff, on top of `a32c091`. No network was used
for anything below: the only thing that has not been done is the live run itself.

### Measure 4: lookup-confirmed identity

The three offline measures keep their meaning; `measure_lookup_confirmed` adds a
fourth that counts what one lookup per distinct part number does to the lines a
lookup can settle (`lookup_subject` with no namespace: 302 eligible lines, 193
unique part numbers at the final revision). Each eligible line lands in one bucket
— confirmed, no_record, conflict, error, other — and errors are reported by code,
one line per part number, so a run can be reviewed rather than trusted. The function
takes the lookup as an argument, so the fixture tests and the live script share it
and their numbers are comparable.

`scripts/corpus_lookup_measure.py` is the opt-in live script. Without `--live` it
lists the unique part numbers and calls nothing; with `--live` it spends one DigiKey
search per unique part number through `lifecycle.service.lookup_manufacturers`, so
one client and one OAuth token are reused. It prints the date, the
sandbox/production setting, the eligible and unique counts, the cache state (the
client caches its OAuth token, not responses), the bucket counts and one line per
part number, and it states that the offline guard constants are not affected. The
live figures are in their own section below, labelled with the day they were taken.

The old `digikey_duplicate_products` observation is why the fixture set now covers
the tie cases: `tests/fixtures/digikey/keyword_search.json` (recorded live on
2026-09-18) is used for the exact-match case, `not_found.json` (recorded) for a
search with no record, and two files that the fixtures README marks as constructed
to the recorded shape for one part number under two manufacturers (`LM358DR`, which
is the part the client itself recorded as duplicated) and for a multi-source part
where no prefix rule decides (`1N5819`). `tests/test_lookup_confirmed_identity.py`
runs the whole path offline — search, evidence shaping, `confirm_manufacturer`,
measure — over exact match, no result, no products at all, another part number,
two manufacturers with and without a hint, the BOM's own manufacturer disagreeing
with the lookup, a malformed response and three service failures. One test asserts
that no socket is opened while the measure runs.

### Workstream 4: distributor numbers

`bom_scaffold/bom/distributor_numbers.py` is new and holds the boundary in one
place. Only Mouser's numbering can be read: Mouser writes
`<supplier prefix>-<manufacturer part number>`, so `579-TC2117-3.3VDBTR` carries
`TC2117-3.3VDBTR`. That part now becomes a candidate under the new reason
`identifier_from_distributor_number`, which a lookup can settle, instead of the line
stopping at `distributor_only`. It applies to a line with no usable part number of
its own — the identifier cell is empty, or holds only a value or a description.
The candidate is never selected, a usable part number is never replaced, and the
distributor number is still listed as a distributor identity.

The first cut of this rule only fired when the identifier cell was *empty*, and the
live run below showed why that is wrong for the file that motivated the workstream:
in `vesc-bldc-4.12-bom.ods` the part number is only in the `Order Number` column
(Mouser), while `Value` holds `8MHz` or `4.7ohm` — so the line was `value_only` and
never consulted the number. Reading the number there too took the file from 9 rows
to 37 of its 46 lines. The 28 that the broadened rule adds were reviewed one by one
and every candidate matches the row's own description and package
(`8MHz` → `ABM3B-8.0-10-1UT`, `1mOhm` / `WSLP2726` → `WSLP27261L000FEA`,
`60V 240A` / `D2PAK-7` → `IRFS7530TRL7PP`, `4.7nF, 50V` / `SMD-0603` →
`GRM39X472J50D`, `4.7ohm` / `SMD-0603` → `RK73H1JTTD4R70F`).

`vesc-bldc-4.12-bom.ods` is the only file the change moves:

| | before | after |
|---|---|---|
| resolved / ambiguous / unresolved | 0 / 1 / 45 | 0 / 38 / 8 |
| lookup subjects | 1 | 37 |

Corpus-wide: measure 2 961 -> **998**, measures 1 and 3 unchanged (696), and every
other file keeps exactly the states it had. The guard floor for measure 2 was raised
to 998. All 37 lines are `unresolved` -> `ambiguous`, and none is resolved: a
distributor number can propose a part number, never confirm one.

Twelve distributor numbers in the corpus still yield nothing, on purpose: 7 Digi-Key
`-ND` numbers and 1 Digi-Key column entry (`chipwhisperer-openadc-bom.xlsx`), 3
Farnell stock numbers (`9491864`, `9492453`, `9492437`), and 1 Mini-Circuits number
repeated in both the part-number and supplier-number columns of
`limesdr-mini-1v3-bom.xls`. Their explanation now names what is missing, e.g. "a
Digi-Key number is Digi-Key's own catalogue key (the '-ND' suffix), so only a
Digi-Key catalogue cross-reference can turn it into a part number". Building those
adapters needs the distributor's API, a decision on its terms of use and an owner
for each one; the module says so rather than guessing, and no retailer page is
scraped. This is the one planned change to a documented behaviour: a part-number cell
that repeats a Mouser number is a candidate now
(`tests/test_prepare_identity.py::test_part_number_cell_repeating_the_distributor_number`,
`tests/test_corpus.py` `BOM01447`), because the numbering really does state the part
number and a lookup still has to confirm it.

### The vendor-link fixture

The corpus has no `part_url` column, so it cannot guard `bom_scaffold/sources/`.
`tests/data/raw/vendor_links.csv` is a new hand-made fixture (an Amazon link, a
DigiKey product link, and a row with an empty link) with three tests in
`tests/sources/test_vendor_link.py` pinning that a link is read as a link and never
as a part number, that a retail link is left to the vendor path, and that a DigiKey
link yields only a candidate. `tests/test_public_corpus.py` now also asserts the
corpus has no `part_url` column, so if one is ever added the guard question is
raised on purpose.

### The live run, 2026-10-16, production

None of the counts in the offline sections of this report change because of a live
run; the figures here are labelled with the day they were taken. This is one run's
answer from a live catalogue, not a test expectation.

`python scripts/corpus_lookup_measure.py --live` against **production**
(`api.digikey.com`) on 2026-10-16T08:04Z: 302 eligible lines, 193 unique part
numbers, 193 searches, one client and one OAuth token for the run. The raw output of
both this run and the first capture that exposed the widened-rule gap is kept in
`docs/measurements/`, with each file's own header stating where it came from and
what, if anything, was amended in it.

| | handoff, before the fixes | this run |
|---|---|---|
| eligible lines | 302 | 302 |
| unique part numbers asked | — | 193 |
| **confirmed** | **105** | **135** |
| no_record | — | 165 |
| conflict | — | 2 |
| error | — | 0 |

The handoff's 302/105 was "an observation from one live run, not a stable test
expectation", and so is this. The two runs are not the same corpus state — the fixes
moved 135 lines from ambiguous to resolved before any lookup, and turned 133 more
into candidates — so compare buckets, not the headline.

Per file, where the candidates came from decides the result:

| file | confirmed | no_record | conflict |
|---|---|---|---|
| `hackrf-jellybean-bom.ods` (WS2 `Footprint`) | **74** | 0 | 0 |
| `odrive-v3.4-24v-bom.csv` (WS2 `LibRef`) | **21** | 1 | 0 |
| `vesc-bldc-4.12-bom.ods` (WS4 Mouser) | **24** | 13 | 1 |
| `open-book-c1-bom.csv` | 11 | 4 | 0 |
| `pocketbeagle-bom.csv` | 2 | 1 | 0 |
| `chipwhisperer-openadc-bom.xlsx` | 1 | 12 | 0 |
| `libresolar-mppt-2420-hc-bom.csv` | 1 | 1 | 0 |
| `olimex-a20-lime2-rev-m-bom.ods` | 1 | 99 | 1 |
| `olimex-esp32-poe-rev-l-bom.ods` | 0 | 28 | 0 |
| `mch2022-badge-bom.csv` | 0 | 6 | 0 |

- **74 of 74 and 21 of 22**: every part number the two ingestion fixes recovered was
  confirmed against the live catalogue, with the manufacturer the file's own cells
  already stated (Panasonic, Murata, Yageo, KOA, TDK, Taiyo Yuden, Infineon, Vishay,
  onsemi, Microchip, Hirose, Lite-On...). A wrong part number would have come back as
  no-record or the wrong company; none did.
- **The 28 lines the broadened distributor rule added** (see Workstream 4 above):
  **16 confirmed, 11 no-record, 1 conflict**. The 16 are KOA `RK73H1JTTD…` resistors,
  Panasonic `ERJ-3EKF3902V`, Infineon `IRFS7530TRL7PP`, Vishay `WSLP27261L000FEA`,
  AVX `TPSB107K006R0400`, Taiyo Yuden `UMK316BBJ106ML-T` and `TMK107B7224KA-T`. The
  11 that did not confirm are the interesting part: the extracted string is not the
  full orderable code (`PMEG6020ER-115` where DigiKey lists `PMEG6020ER`,
  `C1608X5R1C225M`, `CGA9P3X7S2A156M`, `GRM39X472J50D`, `GRM1885C2A150JA01`,
  `GRM18R71H682KA01J`, `GRM18F51H223ZA01D`, `06035C104JAT2A`, `ABM3B-8.0-10-1UT`),
  so they stayed ambiguous instead of resolving to a lookalike. That is the exact-match
  rule doing its job. The one conflict is `SMAJ5.0A`, a multi-source TVS with no hint
  to break the tie.
- The remaining no-records are where they should be: 99 in `olimex-a20-lime2-rev-m-bom.ods`
  and 28 in `olimex-esp32-poe-rev-l-bom.ods` — the EDA footprint and symbol names —
  plus 6 in `mch2022-badge-bom.csv` that are module and family names rather than
  orderable parts (`ESP32-WROVER`, `ESP-PSRAM64H`, `ICE40UP5K-SG48ITR`, two lines each).

The run exposed one thing the first cut of Workstream 4 got wrong (the empty-cell
condition, above), which is the reason the live measurement exists rather than the
fixture tests alone: fixtures pin the rules you thought of, a live run shows you the
file you did not.

### What the eligible set is really made of

Worth writing down before anyone treats measure 4 as a clean denominator: of the
302 eligible lines (193 unique values), 103 lines — 55 unique values — are EDA
footprint and symbol names, not ordering codes (`R-EU_R0402_TI`,
`R-EU_R0603_5MIL_DWS`, `C-EUC0402_TI`, `R_MATRIX_4E`, `LEDLED-0603_TEST`,
`PINHD-1X2/90`). 27 of those unique values are in `olimex-a20-lime2-rev-m-bom.ods`
and 24 in `olimex-esp32-poe-rev-l-bom.ods`, whose `Value` and `Designation` columns
mix values, symbol names and part numbers. They come from the older value-column
rule, not from Workstream 2 (which refuses any value containing an underscore) and
not from Workstream 4, and they stay ambiguous, which is exactly why measure 3, not
measure 2, is the number a change must not lower. A lookup has to spend a call on
each of them and will report them as no-records: that is the right answer, but it
is a finding about the value-column rule, and fixing it is its own piece of work,
not a footnote to this one.

Files changed: `scripts/corpus_measures.py` (measure 4, `eligible_lookup_subjects`,
`format_lookup_measures`), `scripts/corpus_lookup_measure.py` (new),
`bom_scaffold/bom/distributor_numbers.py` (new; `distributor_name` and
`distributor_sku_pattern` moved here and re-imported by `identity_rules`),
`bom_scaffold/bom/identity_rules.py` (the distributor candidate and the new reason),
`tests/test_lookup_confirmed_identity.py` (13 new tests),
`tests/fixtures/digikey/` (two constructed fixtures and their README rows),
`tests/test_prepare_identity.py` (9 new distributor-number tests, one existing
expectation changed), `tests/test_corpus.py`, `tests/test_public_corpus.py`,
`tests/sources/test_vendor_link.py`, `tests/data/raw/vendor_links.csv`,
`tests/data/public_boms/README.md`, `docs/bom-ingestion-notes.md`,
`docs/bom-ingestion-io-contract.md` (rule text), `docs/measurements/` (the two live
run outputs and their README). Full suite: 1,178 tests, OK. The only network any of
this touches is the opt-in live script; the fixtures are the only DigiKey answers the
tests see.

## Follow-up, 2026-10-16: the corpus read stratified

`scripts/corpus_measures.py` now reports a *shape* for every file and rolls the
measures up by shape. A shape is what a file gives the identity to work with, read
from its accepted columns; it says nothing about whether the part numbers are real
orderable codes. The four shapes partition the corpus, so one file can no longer
stand for the whole thing.

| Shape | Files | Lines | Resolved offline | Eligible for lookup |
|---|---|---|---|---|
| part number and manufacturer columns | 11 | 894 | 696 | 36 |
| part-number column, no manufacturer | 2 | 179 | 0 | 129 |
| no part-number column, candidates recovered | 4 | 223 | 0 | 137 |
| no identifier source | 3 | 38 | 0 | 0 |
| **all files** | **20** | **1334** | **696** | **302** |

Every one of the 696 offline resolutions comes from the 11 files that accept both a
part-number and a manufacturer column. The other 9 files (441 lines) resolve nothing
offline; they depend entirely on measure 4.

Read against the recorded live run of 2026-10-16 (302 eligible lines, `lookup_subject`
with no namespace), that same partition splits like this. These are the pre-fix
figures: the EDA-name fix in the next subsection lands in the same commit, and these
are the numbers that motivated it:

| Shape | Eligible | Confirmed | no_record | conflict |
|---|---|---|---|---|
| part number and manufacturer columns | 36 | 13 | 23 | 0 |
| part-number column, no manufacturer | 129 | 1 | 127 | 1 |
| no part-number column, candidates recovered | 137 | 121 | 15 | 1 |
| no identifier source | 0 | 0 | 0 | 0 |
| **all files** | **302** | **135** | **165** | **2** |

What this makes visible, none of which the 135-of-302 headline showed:

- **The two lookup-dependent shapes behave nothing alike.** Files where a part number
  was recovered from another column or a distributor number confirm 121 of 137 (88%).
  The two olimex files confirm 1 of 129 (0.8%), because their part-number column holds
  Eagle footprint and symbol names, not orderable codes.
- **So there is no single confirmation rate.** It is 88% where a real part number was
  recovered and 0.8% in two files whose columns hold no part numbers at all. Averaged
  together they read as 45%, which describes neither.
- **The whole of the olimex no-record block is two files**, and the cause is one rule.
  The fix is below.

### The EDA symbol names

Workstream 2 of the handoff (the recovery rule) already refuses any value containing an
underscore, because EDA library and symbol names are written with them. The main
identifier path had no such test, so an Eagle export that writes device names in the
column a part number would be in (`Device`, `Designation`, `Component`) had every one
of them accepted as a candidate.

The column cannot simply be dropped: the same column holds real part numbers
(`KSZ9031RNX`, `RCLAMP0524P`, `BAT54C(SOT23-3)`, `CH340T(SSOP20W)`), which is why
removing the headers was measured and rejected earlier. So the *value* is judged, in
`bom_scaffold/bom/identity_rules.py` (`eda_symbol_name`), and three shapes are
rejected as `unresolved`/`eda_symbol_name`:

- an Eagle library name — a one- or two-letter component class, a hyphen, a two- to
  four-letter library name, then a digit or an underscore (`R-EU_R0402_TI`,
  `C-EUC0603_DWS`, `L-USL0402_TI`, `C-EUC1206_5MILS_WS_ISO`);
- a category path (`LED/RED/0603`);
- an underscore in the value itself, when the BOM names no manufacturer to corroborate
  it (`R_0R0R(NA)`, `R_MATRIX_4E`, `NPN-TRANSISTOR_SOT23`, `SMALL_SMD_CRYSTAL_1`).

Three deliberate limits, each with a corpus example it protects:

- **Letters-hyphen-letters is not enough.** A wider rule catches `EEU-FR1V681`
  (Panasonic), `ECS-TXO-3225MV-100-TR`, `FIX-MAE-5TV` and
  `HL-AF-5060H271BU46FU79GC-S1-THL` — all real, all resolved in the corpus today. The
  narrower class-then-library rule leaves every one of them alone.
- **An underscore inside brackets is a note.** `MISB-SWMM-5B-LF(USB_MICRO)` is one
  value, not an EDA name, so the test runs on the value with its bracketed notes
  removed.
- **A manufacturer the BOM states outranks a shape rule.** `SR105U/SR_FRS_0W5U`
  resolves in cubesatsim with the manufacturer the file states, so a corroborated value
  is kept whatever it looks like.

| | before | after |
|---|---|---|
| `olimex-a20`: eligible | 101 | 34 |
| `olimex-esp32`: eligible | 28 | 24 |
| part-number column, no manufacturer: eligible | 129 | 58 |
| **corpus eligible lines** | **302** | **230** |
| measure 2 (lines that can be looked up) | 998 | 926 |
| measure 3 (resolve from the BOM's own data) | 696 | **696** |
| resolved lines touched | — | **0** |

Re-derived against the same recorded live run, measure 4 becomes 135 confirmed of 230
eligible (58.7%), from 135 of 302 (44.7%): the same 135 parts, with 72 lines that could
never resolve taken out of the denominator. The two olimex files go from 1 confirmed of
129 to 1 of 58. No line that resolved before stops resolving.

Guards. `tests/test_public_corpus.py` applies the resolution floor per shape as well as
corpus-wide, asserts every file carries one of the four shapes, and asserts the shapes
partition the corpus. `eligible_lines` is reported but deliberately not guarded: this
change lowers it, and that is an improvement a floor cannot express. `LOOKUP_LINES` was
lowered 998 → 926 on purpose for the same reason; `RESOLVED_LINES` is unchanged at 696.
Seven unit tests in `tests/test_prepare_identity.py` cover the rule, including the four
real parts a wider rule would have deleted.

Files changed: `scripts/corpus_measures.py` (the shape, `file_shape`, `ShapeSummary`,
`shape_summaries`, `corpus_shapes`, the stratified report and the per-shape roll-up in
`format_lookup_measures`), `bom_scaffold/bom/identity_rules.py` (`eda_symbol_name`, the
two patterns and the classify branch), `tests/test_prepare_identity.py` (7 new tests),
`tests/test_public_corpus.py` (3 new tests, the per-shape floors and the lowered
measure-2 floor), `tests/data/public_boms/README.md`, `docs/bom-ingestion-notes.md`,
this section.

## Follow-up, 2026-10-16: lookup by part number alone, without the bracket note

Rule 9A keeps a trailing bracket note in the candidate (`BAT54C(SOT23-3)`,
`CH340T(SSOP20W)`, `MISB-SWMM-5B-LF(USB_MICRO)`), because the same brackets are part
of a real ordering code elsewhere (`S3B-PH-SM4-TB(LF)(SN)`, `FH12-5S-1SH(55)`). The
exact lookup then misses the part whose real code is the base: the candidate goes out
as `BAT54C(SOT23-3)`, DigiKey answers with `BAT54C`, and the exact-match rule rejects
it. 22 corpus lines are in that shape, all `no_record` today.

`lookup_subjects(identity)` now returns two subjects for such a line: the MPN, and the
same MPN with its bracketed notes removed. The run asks the first, and asks the second
only when the first leaves the line unconfirmed (`settled_by_lookup`), so a part that
does confirm by its exact value is never asked twice and is never resolved to its base.
`confirm_manufacturer` takes the subject that was asked (`subject=`) and counts a
record only when its `subject.value` is exactly that value, so the fallback can only
add a confirmation DigiKey itself reports for the base. A lookup that left a
`manufacturer_conflict` is settled and gets no fallback: a second part number does not
settle a disagreement about the first. A search that never reached DigiKey (a rate
limit, an outage, an authentication failure) is not retried either — it would only fail
again and count twice against the service guard — while a "no record" answer is, because
that search did run.

**Live run, 2026-10-16** (`docs/measurements/2026-10-16-lookup-confirmed-production-bracket-fallback.txt`):
191 searches (169 values plus all 22 fallbacks), **142 of 230 eligible lines confirmed**
(61.7%), against 135 of 230 (58.7%) before. Seven of the 22 resolve — five carry a
package note (`TPS2376D(SO-8)`, `W25Q16BVSSIG(SO-8)`, `ESDS314DBVR(SOT-23-5)`,
`LAN8710A-EZC(QFN32)`, `SN74LVC1G04DBVR(SOT23-5)`) and two are JST connectors
(`S3B-PH-SM4-TB(LF)(SN)`, `BM04B-SRSS-TB(LF)(SN)`), both to JST, both `Active`). Two more
turn into `manufacturer_conflict` (now 4), which is the fallback exposing a real
ambiguity rather than hiding it. The other 13 stay `no_record`: the base they would need
is not a DigiKey part number either (`CH340T`, `BAT54C`, `SY8089AAAC`, the ML20/ML40
headers).

The two JST lines are the interesting ones, and they falsified the claim this section
first made. The earlier argument was that a part whose orderable code keeps the brackets
"cannot be resolved by its base, because DigiKey never answers with the base for it".
DigiKey does: `product_details("S3B-PH-SM4-TB")` answers with `ManufacturerProductNumber
= "S3B-PH-SM4-TB"`, manufacturer JST, `Active`, and its `OtherNames` list contains
`S3B-PH-SM4-TB(LF)(SN)` — the BOM's code — alongside `455-1750-1-ND` and the rest. So the
base is the same product under DigiKey's own shortened code, and the BOM's exact code
404s: `product_details("S3B-PH-SM4-TB(LF)(SN)")` is `digikey_no_record`. The guarantee is
weaker than "cannot resolve to the wrong part" and should be stated as such: **the only
thing that resolves is a value DigiKey lists as a product's own part number, and for the
JST lines DigiKey's record names the BOM's code among that product's other names.** The
residual risk is a bracketed BOM code that denotes a *different* orderable part from its
base where the base is also a real DigiKey part number; nothing in this corpus shows one,
and it is the same class of risk the near-match probe measures for item 1.

This is a lookup-measure change, not an offline one. It spends at most one extra search
per bracket-note line - the live script's 169 unique part numbers become at most 191 -
and it cannot lower a measure: `lookup_subject` (measure 2) is unchanged, and the
offline resolutions (measure 3, 696) are untouched. The live run above confirms 7 of
the 22, taking measure 4 from 135 to 142 of 230.

Files changed: `bom_scaffold/bom/identity_rules.py` (`lookup_subjects`,
`settled_by_lookup`, `confirm_with_lookup`'s `subject`), `bom_scaffold/bom/ingestion.py`
(the W2 wrappers), `bom_scaffold/integration.py` (`_manufacturer_from_lookup`), and
`scripts/corpus_measures.py` and `scripts/corpus_lookup_measure.py` (the measure and
its live script mirror the retry). Tests: `tests/test_manufacturer_lookup.py` (6),
`tests/test_lookup_confirmed_identity.py` (2), `tests/test_integration.py` (1).

## Follow-up, 2026-10-16: what a near match would cost, before loosening anything

The larger prize is loosening the lookup's exact match: `_lookup_manufacturers_digikey`
keeps only a product whose `ManufacturerProductNumber` is exactly the requested value,
so `PMEG6020ER-115` stays unresolved against DigiKey's `PMEG6020ER`. That is a
correctness decision, because the exact match is the one thing stopping a line
resolving to the wrong part, so `scripts/corpus_near_match_probe.py` gathers the data
first: one keyword search per eligible part number, printing the products returned,
the delta from the requested value, and DigiKey's own alias fields. It shapes nothing
and resolves nothing; `tests/test_corpus_near_match_probe.py` covers it offline.

The data says there is no evidence-based near match to lean on. `OtherNames` is a
search index over related packagings, not a same-part list: the recorded
`keyword_search.json` has the `CC2400RTC` product carrying `-CC2400-RTB1`, which is the
exact match for a different product in the same response, so treating an `OtherNames`
hit as proof would resolve `CC2400-RTB1` to `CC2400RTC`. `BaseProductNumber` is a
grouping (`CC2400`), not an orderable code. What is left is a string rule over the MPN
delta, which is exactly where a wrong part comes from.

The yield is also small. Of the vesc near-misses, only `PMEG6020ER-115` → `PMEG6020ER`
can be derived by dropping a trailing token; the others (`GRM1885C2A150JA01`,
`GRM39X472J50D`, `C1608X5R1C225M`, `CGA9P3X7S2A156M`, `06035C104JAT2A`,
`ABM3B-8.0-10-1UT`) need DigiKey's value guessed, and `06035C104JAT2A` against
`06035C104KAT2A` is a tolerance difference, not packaging. So the narrow rule is worth
about one corpus line, and it is only safe as a fallback subject — offer the stripped
base, ask again, and require DigiKey to answer with exactly it — never as acceptance of
whatever the search returned.

Files added: `scripts/corpus_near_match_probe.py`,
`tests/test_corpus_near_match_probe.py` (12 tests).

## Follow-up, 2026-10-16: Digi-Key numbers, and how many lines they would actually recover

`scripts/corpus_distributor_probe.py` measures the other deterministic win:
`DigiKeyClient.product_details()` accepts a Digi-Key part number as readily as an MPN and
answers with `ManufacturerProductNumber` and `Manufacturer`, so the catalogue
cross-reference `distributor_numbers.py` says is not built is one call on the client
every resolved line already uses. It shapes nothing and resolves nothing; the dry run
lists the numbers, `--live` asks about them, and
`tests/test_corpus_distributor_probe.py` covers it offline.

The handoff's size was wrong by a factor of thirty, and the useful part is smaller than
that. **234 corpus lines carry a Digi-Key number**, not 7, over 185 distinct numbers —
but only **8 of those lines are `distributor_only`**, with no part number of their own,
which is the only bucket where a number can add an identity. All 8 are in
`chipwhisperer-openadc-bom.xlsx`, over 8 distinct numbers (13 lines carry them). The
other 226 lines already have an MPN, so resolving their number adds nothing to measure 3
or measure 4; `--all` spends 185 calls to confirm that.

Two of the eight are not `-ND` at all — the Digi-Key column holds `C1608X5R0J106K`, a TDK
MPN — so the probe covers "a Digi-Key column can hold an MPN" as well as the `-ND` shape.
Budget: 8 product-details calls to measure, and the same 8 calls in a real run to
recover them.

**Run live 2026-10-16: 7 of the 8 recover, and 7 `distributor_only` lines would resolve
(11 lines carry those numbers).** Three of the seven come back with something to act on
rather than just a resolution: `445-4924-1-ND` → `C1005X7R1E102K050BA` (TDK, *Not For New
Designs*), `587-1099-1-ND` → `LMK107SD183JA-T` (Taiyo Yuden, *NRND*), and
`RHM1.00KCDCT-ND` → `MCR01MRTF1001` (Rohm, *Discontinued at DigiKey*). The one miss is
`C1608X5R0J106K`, a Digi-Key column holding an abbreviated TDK code — the near-match
problem, not a distributor-number problem.

Files added: `scripts/corpus_distributor_probe.py`,
`tests/test_corpus_distributor_probe.py` (7 tests).

