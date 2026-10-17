# Student 2 — BOM input and identity: notes and rules

**Branch:** `bom-ingestion` · Updated 2026-09-18 · [I/O contract](bom-ingestion-io-contract.md)

This page explains the rules behind Student 2's code, the proposed contract change, results and limits. For inputs, outputs and hand-offs, see the [I/O contract](bom-ingestion-io-contract.md).

## 1. Contract change proposal

**Pending agreement; Student 1 coordinates.**

**Why:** the column mapper decides which column is the part number by looking at the whole file, but `prepare_identity` only gets one line. Headers alone are unreliable: part numbers appear under `Designation`, `Value`, `Device`, `Comment`…

**Change:** one optional field on `BomLine`, already in [contracts.py](../bom_scaffold/contracts.py), [contracts.md](contracts.md) and [interfaces.md](interfaces.md):

```python
class ColumnRole(TypedDict):
    field: str                            # e.g. "part_identifier"
    confidence: float                     # 0-1
    status: Literal["accepted", "maybe"]  # accepted >= 0.80, maybe 0.60-0.79
    method: str                           # synonym | header-words | (either)+content | content | content-verified | fallback | content-override
    reason: str

class BomLine(TypedDict):
    ...
    column_roles: NotRequired[list[ColumnRole | None]]  # one per cell; None below 0.60
```

Only `accepted` roles are used; `maybe` roles are only explained. Only Student 2 (producer) and Student 1 (display) are affected. If the team says no, `prepare_identity` still works from header names, with status `partial`.

## 2. Run it

Python 3.11+ is required. Spreadsheets need openpyxl (`.xlsx`, `.xlsm`) and python-calamine (`.xls`, `.xlsb`, `.ods`).

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -t .
```

96 tests pass on Python 3.12.10 with openpyxl 3.1.5 and python-calamine 0.8.2.

## 3. Files

| File | Purpose |
|---|---|
| [ingestion.py](../bom_scaffold/bom/ingestion.py) | The six public functions. |
| [bom/reading.py](../bom_scaffold/bom/reading.py) | Reading CSV/TSV and spreadsheets (XLSX/XLSM, XLS/XLSB/ODS), header detection, skipped rows, line IDs, `declared_fields`. |
| [column_mapping.py](../bom_scaffold/bom/column_mapping.py) | Header aliases, value checks, one column per field, confidence. |
| [identity_rules.py](../bom_scaffold/bom/identity_rules.py) | Identity rules, manufacturers, distributor numbers, evidence, mismatches, MPN-only lookup and confirmation. |
| [part_names.py](../bom_scaffold/bom/part_names.py) | Manufacturer name table, prefix rules and the known-manufacturer check, shared by the column mapper and the identity rules. |
| [data/mpn_prefix_rules.json](../bom_scaffold/bom/data/mpn_prefix_rules.json) | Prefix → manufacturer hints (from the `more` folder). |
| [tests/](../tests) | Unit, fixture, full-corpus and hand-off tests; data described in [tests/data/README.md](../tests/data/README.md). |
| [scripts/run_student2.py](../scripts/run_student2.py) | Runs both steps on one BOM and writes the output files: `python scripts/run_student2.py tests/data/sami_bom.csv output`. |
| [output/](../output) | Outputs for `sami_bom.csv` (CSV summary, full and compact JSON) and the contract PDF with its HTML source. |
| [.gitignore](../.gitignore) | Keeps Python caches and the local `.venv/` out of git. |

The code ports parts of `more/bom_pipeline.py` and fixes bugs found there, e.g. Digi-Key numbers such as `445-7438-1-ND` being read as Mouser numbers.

## 4. Column roles

| How the column was recognised | Confidence | Status |
|---|---|---|
| Header alias, and the values agree | 0.84–0.99 | accepted |
| Header alias only | 0.82 | accepted |
| Header words: a maker word (`mfr`, `mfg`, `manuf`, `manufacturer`, `maker`) or a distributor word (`supplier`, `vendor`, `distributor`, `mouser`, `digikey`, `lcsc`, `farnell`) plus a number word (`part`, `pn`, `p/n`, `no`, `number`, `code`, `#`); `Mfr. P/N`, `LCSC P/N` | 0.81–0.97, one step below an alias | accepted |
| Unknown or empty header, and at least 70% of 3+ sampled values are known manufacturer names or part numbers matching `mpn_prefix_rules.json` (`content-verified`) | 0.80, below every header match, so only a field no header claims | accepted |
| Unknown header, values look right | up to 0.78 | maybe |
| Header and values disagree | 0.55 | none, with a note |

One field gets one column. A header that also names other information (`Mfr Part Description`, `Supplier Part Price`) gets no word rule, nor does one with both a maker and a distributor word. A content-verified column is skipped when a header word belongs to a confusable field (`Supplier Co.` stays out of manufacturer). Values never override headers that are easily confused (manufacturer vs distributor, part number vs value vs package).

`Source URL`, `Product URL`, `Part URL`, `Source Link` and `Product Link` name a `part_url` column, which the identity rules read a part number out of (section 5). It is header-only: values never make a column a `part_url`. `Alternate Source URL` is a second link for the same row, not a second part, so it gets no role.

## 5. Identity rules

Checked on the part-number cell in this order; the first match wins. If there is no part-number column, the value column is read, but its identifiers never resolve.

**Where the part number comes from, in order:** the part-number cell (or the value column, when no column is a part-number column), then a Digi-Key product URL in a `part_url` column, then the description and value cells, then a whole value in a column the identity does not read (see `identifier_from_other_column` below). The first source that names one wins, so the BOM's own cell outranks a link, and a link outranks free text: the five By Board rows where the text token and the link disagree (`M2.5` against `970110151`) are right in the link every time. A part number from the URL, from the text or from an unused column is kept ambiguous (`identifier_from_url`, `identifier_from_description`, `identifier_from_other_column`), so only a lookup confirms it.

| # | Rule | Result | Examples |
|---|---|---|---|
| 1 | Not fitted: `DNP`, `NA`, `NA(10k)`, a DNP column, or DNP in quantity/value | unsupported · `not_populated` | `NA(B4B-PH-K-S)` |
| 2 | Title block or footer text: wordy quantity and a label-like row | unsupported · `document_row` | `BOM REVISION` / qty `Name` |
| 3 | Empty cell | unresolved · `distributor_only` / `missing_identifier` / `no_identifier_column` | |
| 4 | Same as the distributor number, no manufacturer | unresolved · `distributor_only` | `81-GCM1555C1H180FA6J` |
| 5 | Placeholder | unsupported · `placeholder_identifier` | `Val**`, `TBD` |
| 6 | Made in-house | unsupported · `make_part` | `front-left-leg` (make) |
| 7 | Board feature | unsupported · `board_feature` | `TESTPAD`, `Fiducial`, `CE_Sign`, `Opened(2-3)` |
| 8 | Short number with no manufacturer | unresolved · `value_only` | `60` (but `742792664` is a part number) |
| 9 | Electrical value | unresolved · `value_only` | `22R`, `4k7`, `100nF 50V X7R`, `12.1k/1%/R0603` |
| 10 | Description text | unresolved · `description_only` | `Vertical jack connector` |
| 11 | EDA library or symbol name | unresolved · `eda_symbol_name` | `R-EU_R0402_TI`, `LED/RED/0603`, `NPN-TRANSISTOR_SOT23` |
| 12 | Part-number shape | resolved or ambiguous (section 6) | `PMEG2005CT,215`, `MT3608(SOT23-6)` |
| 13 | Anything else | unresolved · `unrecognized_identifier` | `C1` |

**EDA library and symbol names.** An EDA export writes its own device names in the
column a part number would be in (`Device`, `Designation`, `Component`), and the same
column also holds real part numbers, so the column is read and each value is judged: an
Eagle library name (`R-EU_R0402_TI`, `C-EUC0603_DWS`, `L-USL0402_TI`), a category path
(`LED/RED/0603`), or an underscore in the value itself when the BOM names no
manufacturer for it (`R_0R0R(NA)`, `NPN-TRANSISTOR_SOT23`) is an `eda_symbol_name`, not
a part number. The test is deliberately narrower than letters-hyphen-letters, because
`EEU-FR1V681`, `ECS-TXO-3225MV-100-TR`, `FIX-MAE-5TV` and
`HL-AF-5060H271BU46FU79GC-S1-THL` are real parts of that shape; an underscore inside
brackets is a note (`MISB-SWMM-5B-LF(USB_MICRO)`); and a value the BOM corroborates with
a manufacturer is kept however it looks (`SR105U/SR_FRS_0W5U`).

Before these rules, a part-number cell holding several part numbers (`LM358DR / LM358DT`, `A; B`, `A, B`) is split when every piece is MPN-shaped and not a value: the first is read as the identifier, the rest go to `approved_alternates`, with issue `alternates_in_cell`. An unspaced `/` (`APTD1608SECK/J4-PF`), a comma inside a token (`PMEG2005CT,215`), brackets and values (`10k / 1%`) never split.

**Digi-Key product URLs.** `.../products/detail/<manufacturer>/<MPN>/<id>` and the older `.../product-detail/<locale>/<manufacturer>/<MPN>/<id>` name an MPN in the path, with the manufacturer's slug beside it. A slot that is itself a Digi-Key number (an `-ND` suffix, or `C` plus four digits) becomes an observed `distributor` identity, never a candidate, so the line stays unresolved; five of the By Board sheet's rows are this shape. Mouser, LCSC and marketplace links are not parsed.

## 6. When a part number resolves

It is **resolved** only if none of these apply; otherwise it is **ambiguous** with one issue per reason:

- `manufacturer_not_observed`: no manufacturer, a generic one (`Generic`, `Multi-source`), or one tagged as derived in the file's provenance.
- `multiple_manufacturers`: several names in the cell.
- `identifier_whitespace_removed`: spaces inside (`MIC5332-SSYMT TR`).
- `identifier_from_value_column`: taken from a value column.
- `cells_without_header`: the row may be shifted.
- `identifier_is_distributor_number`: same as the distributor number (`301-330-RC`).
- `identity_mismatch_reported`: Student 3 reported a mismatch.
- `identifier_from_description`: the part-number cell is missing, empty or only a value, and exactly one part number was found in the description or value cell (`IC MCU STM32F103C8T6 LQFP48`). Values, packages (`SOD-123FL`), pin counts (`12-Pin`), dimensions, designators and EDA symbol names are skipped; notes are never read. Several part numbers give no candidate, and the explanation names them. The part-number cell is read the same way when it reads as a description (`1N5817 diode` → `1N5817`).
- `identifier_from_url`: the part-number cell gives no part number and a Digi-Key product URL names an MPN (`.../on-semiconductor/1N5817RLG/...`). Only a lookup confirms it.
- `identifier_from_other_column`: the part-number cell is empty, absent or only a value, and the whole value of a column the identity does not read is a part number: a column accepted as `package` (`Footprint` = `ERJ-3GEY0R00V` in hackrf-jellybean-bom.ods), or a column the mapper rated `maybe` as a part number or package (`LibRef` = `GRM188R61C225KE15D` at 0.78 in odrive-v3.4-24v-bom.csv). The whole cell must be the part number, with no space and no underscore, because EDA footprint and symbol names are written with underscores (`MICRO_JST_7`, `microUSB3B_SM_v2`, `R-EU_R0402_TI_0R`, `MX25U1635EM1I-10G_SOP8_150mil`), and it must pass the value, rating, package, dimension and designator filters. A prefix rule must also corroborate it: three or more characters and a single named company, never a `Multi-source` entry. A prefix rule is a hint, not identity proof, so the candidate stays ambiguous for a lookup. Several recoverable part numbers give no candidate and are named in the explanation. Notes, quantity, designator and link cells are never read. Known limits: a two-letter rule is not enough (`LM` is filed for Texas Instruments, so the Taiyo Yuden `LMK212BJ475KD-T` in a footprint column is left alone); a usable part-number cell is never overridden, so hackrf `U5` keeps `TPS62410` from the value cell although its footprint reads the fuller `TPS62410DRCR`.

**Manufacturer.** A manufacturer from the PX4 parts database (`joined:px4_master`) counts as observed. That source was checked on 2026-09-16, and the line gets an `Evidence` record. Names are canonicalised for the namespace (`TDK Corporation` → `TDK`, `Micrel Inc` → `Microchip`); the raw name stays in `observed`. Prefix rules only add a hint to the explanation. A manufacturer cell holding a do-not-populate marker (`DNP`) is not a company: the line keeps `manufacturer_not_observed`.

**Manufacturer fallback.** A BOM may carry a repeated manufacturer header (two `Manufacturer` columns); the mapper keeps the first as `manufacturer` and the second as `alternate_manufacturer`. On a row where the primary cell is empty, the repeated cell may supply the manufacturer (`MANUFACTURER` blank, `Manufacturer` = `Samsung Electro-Mechanics`; 149 such rows in mch2022-badge-bom.csv). The fallback value is checked with the primary cell's own rules — provenance tags, generic and multiple names, markers, labels — and the explanation names both headers, so it is visible which header supplied the manufacturer. A non-empty primary cell is never replaced or merged; an alternate that disagrees (a different canonical name, case aside) stays a note for review while the primary stays authoritative (7 `Yageo` against `CCTC` rows in the same file; 91 `UNI-ROYAL` against `Uni-royal` rows agree and stay silent). An `Alt Manufacturer` or `Manufacturer 2` column, or a repeated column already paired with an alternate part number, never falls back: it describes that alternate, not this line's part. A fallback that fails validation keeps the empty-cell reason, so the line stays eligible for a lookup by part number alone.

**Distributor numbers.** Listed as kind `distributor`, with the distributor from its column or header (`Ref Mouser`). If a Mouser number contains a different part number, the line gets `distributor_pn_mismatch`, and the MPN is kept. A line with no usable part number of its own (the cell is empty, or holds only a value or a description) and a distributor number beside it stays unresolved (`distributor_only`) unless the number's own numbering states the part number: Mouser writes `<supplier prefix>-<manufacturer part number>` (`579-TC2117-3.3VDBTR` carries `TC2117-3.3VDBTR`, and in vesc-bldc-4.12-bom.ods a `Value` of `8MHz` beside `815-ABM3B-8.0-10-1UT` carries the crystal's own part number), so that part becomes a candidate under `identifier_from_distributor_number`, which a lookup can settle. A usable part number is never replaced by a distributor number. The number is still listed as a distributor identity, and the candidate is never selected: it is the distributor's number, not the BOM's. Digi-Key `-ND` numbers, LCSC `C...` codes and numeric stock numbers (Farnell `9491864`, RS `123-4567`) state nothing at all, so no part number is invented for them; their explanation says which catalogue cross-reference would be needed. Building those cross-references is separate work, because each needs the distributor's API, a decision on its terms of use and an owner. `bom_scaffold/bom/distributor_numbers.py` is where that boundary is written down.

**Lookup by part number alone.** If a line is ambiguous only because of `manufacturer_not_observed`, `identifier_from_description`, `identifier_from_url` and/or `identifier_from_other_column`, `lookup_subject` gives Student 3 the MPN with namespace `None`. Rule 9A keeps a trailing bracket note in the candidate (`BAT54C(SOT23-3)`, `CH340T(SSOP20W)`, `MISB-SWMM-5B-LF(USB_MICRO)`), and the real ordering code is often the base, so `lookup_subjects` gives the caller the MPN and then, only when the first lookup leaves the line unconfirmed (`settled_by_lookup`), the same MPN with its bracketed notes removed. It is a second subject, never a replacement: the candidate keeps its note, no other part number is ever asked for, and `confirm_manufacturer` (with the subject that was asked, else `lookup_subject`) counts a record only when its `subject.value` is exactly that value. So the fallback adds a confirmation only when the distributor lists exactly the base, so what resolves is always a value DigiKey itself lists. 22 corpus lines get the fallback, and the live run of 2026-10-16 confirms 7 of them: five carry a package note (`TPS2376D(SO-8)`, `W25Q16BVSSIG(SO-8)`, `ESDS314DBVR(SOT-23-5)`, `LAN8710A-EZC(QFN32)`, `SN74LVC1G04DBVR(SOT23-5)`), and two are JST connectors whose DigiKey code drops the note the orderable code carries (`S3B-PH-SM4-TB(LF)(SN)` → `S3B-PH-SM4-TB`, `BM04B-SRSS-TB(LF)(SN)` → `BM04B-SRSS-TB`), where DigiKey's own record for the base lists the bracketed code among the product's other names. Two more become `manufacturer_conflict`. A lookup that was a rate limit, an outage or an authentication failure is not retried (the search never ran). `confirm_manufacturer` then reads the manufacturer from Student 3's lookup evidence (`subject.namespace`, exact same MPN only). One manufacturer resolves the line with issue `manufacturer_from_lookup`. Several resolve it the same way only when exactly one matches a hint: a manufacturer named in the line's manufacturer, description or value cell (when the line is passed), or the prefix rule for the MPN. Otherwise several give `manufacturer_conflict`; none gives `manufacturer_not_confirmed`. This needs Student 3's agreement, because their contract expects resolved subjects.

## 7. Results on `sami_bom.csv`

All 2,511 rows are read exactly, and their line IDs are kept.

| State | Lines | Mostly |
|---|---|---|
| resolved | 168 | observed manufacturer |
| ambiguous | 1,307 | manufacturer only guessed from the prefix |
| unresolved | 657 | values, descriptions, EDA symbol names, distributor numbers only |
| unsupported | 379 | not fitted, board features, printed parts |

Only 177 corpus rows have an observed or checked manufacturer, so most lines are ambiguous. 1,154 of the ambiguous lines (490 distinct part numbers, 22 of them read from the line's own text, 20 of those from the part-number cell) can be looked up by part number alone, so Student 3 should expect 168 lookups with a manufacturer plus up to 490 by MPN alone. (Before rule 11 existed, 1,223 lines and 513 distinct part numbers were offered; the 69 that left were EDA library and symbol names.)

## 8. Known limits

- Raw formats are tested with synthetic files only; the 46 original BOMs were not available.
- PDF BOMs are not read. `.xls`, `.xlsb` and `.ods` are tested with one Excel-made workbook only. Arabic-header files are untested.
- Workbook formulas without saved values read as empty; merged cells keep only the top-left value.
- One column per field: extra part-number and manufacturer columns (`MPN 2`, `Manufacturer 2`, `Alt MPN`, or a repeated header) become `alternate_part_identifier` / `alternate_manufacturer`. They are paired by the header digit, or else with the nearest manufacturer column before them, and reported in `approved_alternates`, never as candidates.
- Part numbers read from a product URL: Digi-Key only. Mouser and LCSC links are not parsed, and the CubeSatSim assembly BOM's LCSC links sit under a `Your Instructions / Notes` header, which earns no `part_url` role, so there is still no real file to test an LCSC parser against. A link that names no part number (Amazon, Adafruit, Octopart, rpilocator, Digi-Key keyword-search pages) gives nothing: 44 of the By Board sheet's 112 rows. That sheet's outcome: 49 rows with a lookup subject and 5 more that are Digi-Key numbers.
- EDA symbol and footprint columns (`Device`, `Designation`, `Component`) are still read, because they also hold real part numbers (`KSZ9031RNX`, `RCLAMP0524P`, `BAT54C(SOT23-3)`, `CH340T(SSOP20W)`); removing the headers was measured to cost those and was rejected. The unmistakable EDA names in them are now rejected value by value (rule 11, `eda_symbol_name`), which took the corpus's eligible lines from 302 to 230 and was checked not to touch a single resolved line. What survives is the residue no shape rule can separate — `CPOL-EUE2.5-6.3`, `D-MLL-41`, `CON2DW02R`, `SCHOTKKY7.62SS2`, `HC49/STEST` and other descriptive names. DigiKey's lookup requires an exact `ManufacturerProductNumber` match, so such a candidate never resolves to a wrong part; it wastes one lookup and appears in the explanation.
- Text read from a cell can still name a non-part: on the By Board sheet `FIABv3` in the `Alt 5b` row becomes a candidate. Capacities (`16GB`, `128Mb`, `256KB`, `2800mAh`), screw sizes (`M2.5`, `23+6mm`) and standards (`DIN912`, `ISO4762`) are rejected as text tokens, but a bare one in a part-number column is not.
- Multi-level BOMs are not interpreted.
- A single filled cell in a wide table is treated as a section title.
- Canonical manufacturer names may not match every lookup source; the raw name stays in `observed`.
- `apply_identity_mismatches` cannot tell a real mismatch from a wrong report.
- `declared_fields` returns raw text only (`0u1`, `0402-CAP` are not interpreted).
- A manufacturer confirmed by a lookup comes from distributor data, not from the BOM, and is only as good as that data.
