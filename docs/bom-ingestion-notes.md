# BOM input and identity (W2) — notes

Branch: `bom-ingestion` · Owner: W2 · Written 2026-09-16, updated 2026-09-17 for the W3/W5 contracts.

W2 owns `ingest_bom` and `prepare_identity` in [ingestion.py](../bom_scaffold/ingestion.py), plus two hand-off helpers, `apply_identity_mismatches` and `declared_fields`. This page covers the contract change W2 proposes, how to run the code, the supported formats, every identity rule, the decisions behind them, results on the shared corpus, and known limits. **For inputs, outputs and real examples of all four functions, see [bom-ingestion-io-contract.md](bom-ingestion-io-contract.md).**

## 1. Contract change proposal

Proposed through the [coordination steps](coordination.md#revise-a-contract). **Pending agreement; W1 coordinates.**

1. **Finding.** The column mapper decides which column holds the part number, manufacturer and distributor number by looking at all rows of a file. `prepare_identity` receives only one `BomLine` (raw cells and original headers), so it cannot repeat that decision. Headers alone are unreliable: across the 46 source BOMs the part number appears under `Designation`, `Value`, `Device`, `Part Name`, `Comment` and `Manufacturer Part Number 1`.
2. **Affected owners.** W2 produces the field and consumes it in `prepare_identity`. W1 can display it. W3, W4 and W5 are not affected, because they use `IdentityResult` and `line_id`, not column roles.
3. **Smallest change.** Add one optional field to `BomLine` and one small shape. Nothing existing is renamed or removed.

   ```python
   class ColumnRole(TypedDict):
       field: str                            # e.g. "part_identifier"
       confidence: float                     # 0-1, from the mapper
       status: Literal["accepted", "maybe"]  # accepted >= 0.80, maybe 0.60-0.79
       method: str                           # synonym | synonym+content | content | content-override | fallback
       reason: str                           # one-line reason from the mapper

   class BomLine(TypedDict):
       ...
       column_roles: NotRequired[list[ColumnRole | None]]  # one per cell; None below 0.60 or unmapped
   ```

   Example: the first four cells of a line from the test workbook, as the mapper produced them. The `Item` column gets no role because its values look like quantities.

   ```json
   {"line_id": "board.xlsx#BOM!4", "source_file": "board.xlsx",
    "source_location": "board.xlsx sheet \"BOM\" row 4",
    "raw_cells": ["1", "2", "Yageo", "RC0402FR-0710KL"],
    "headers": ["Item", "Qty", "Manufacturer", "Manufacturer Part Number"],
    "column_roles": [
      null,
      {"field": "quantity", "confidence": 0.99, "status": "accepted", "method": "synonym+content", "reason": "header is an alias for quantity; 100% of sampled values agree"},
      {"field": "manufacturer", "confidence": 0.95, "status": "accepted", "method": "synonym+content", "reason": "header is an alias for manufacturer; 80% of sampled values agree"},
      {"field": "part_identifier", "confidence": 0.9, "status": "accepted", "method": "synonym+content", "reason": "header is an alias for part_identifier; 60% of sampled values agree"}]}
   ```
4. **Rule.** Only `accepted` roles may support identities. `maybe` roles appear in `IdentityResult.explanation` under "Maybe column roles (0.60-0.79)" and are never used.
5. **Already updated on this branch:** [contracts.py](../bom_scaffold/contracts.py), [contracts.md](contracts.md), [interfaces.md](interfaces.md). If the team rejects the change, `prepare_identity` still works on lines without `column_roles`: it falls back to header aliases and returns `partial` with a `column_roles_missing` issue.

## 2. Run it

Python **3.11+** is required (`contracts.py` imports `typing.NotRequired`). Workbooks need openpyxl; CSV/TSV use only the standard library.

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -t .
```

```python
from bom_scaffold.ingestion import apply_identity_mismatches, declared_fields, ingest_bom, prepare_identity

lines = ingest_bom("tests/data/sami_bom.csv")          # Outcome[list[BomLine]]
line = lines["value"][0]
identity = prepare_identity(line, [])                   # Outcome[IdentityResult]
fields = declared_fields(line)                          # {"package": "0402-CAP", "value": "0u1", ...}
identity = apply_identity_mismatches(identity, ["..."], "Evidence Researcher")   # new outcome
```

Checked on Python 3.12.10 with openpyxl 3.1.5: 83 tests pass, none skipped.

## 3. Files

| File | Purpose |
|---|---|
| [ingestion.py](../bom_scaffold/ingestion.py) | Public `ingest_bom`, `prepare_identity`, `apply_identity_mismatches`, `declared_fields`. |
| [bom_reading.py](../bom_scaffold/bom_reading.py) | CSV/TSV/XLSX reading, header detection, skipped rows, line IDs and locations, `declared_fields`. |
| [column_mapping.py](../bom_scaffold/column_mapping.py) | Alias table, value profilers, arbitration, confidence tiers. |
| [identity_rules.py](../bom_scaffold/identity_rules.py) | Classification rules, manufacturer and distributor handling, evidence, mismatch recording. |
| [data/mpn_prefix_rules.json](../bom_scaffold/data/mpn_prefix_rules.json) | Copied unchanged from `more`; used only for explanation hints. |
| [bom-ingestion-io-contract.md](bom-ingestion-io-contract.md) | Inputs, outputs, real examples and teammate hand-offs. |
| [tests/](../tests) | 83 unittest tests; data described in [tests/data/README.md](../tests/data/README.md). |
| [requirements.txt](../requirements.txt) | `openpyxl>=3.1`. |

`more/bom_pipeline.py` was **ported in parts**, not copied. Section 8 lists what changed.

## 4. `ingest_bom`

### Formats

| Extension | Reading |
|---|---|
| `.csv` | Delimiter scored from `,` `;` tab `|`. UTF-8 (with or without BOM) or UTF-16 with BOM; otherwise cp1252, then latin-1, with an `encoding_fallback` issue. |
| `.tsv` | Tab delimiter, same encodings. |
| `.xlsx`, `.xlsm` | **Every worksheet.** Values as Excel last calculated them; integral numbers lose `.0`; dates become ISO text; empty cells stay `None`. |
| anything else (`.xls`, `.pdf`, none) | `unsupported`. |

### Per table (each CSV, each worksheet)

1. The header row is found in the first 15 rows (alias hits, text cells, width). Rows above it are **reported**, not read (`row_above_header`).
2. Blank rows are skipped silently. Rows repeating the header (`repeated_header_row`) and single-cell section titles in 3+ column tables (`section_row`) are reported with their location.
3. Rows with values past the last header get `cells_beyond_header`, because an unquoted delimiter may have shifted the cells.
4. Columns are mapped from up to 200 data rows (section 5). A table with no role for part number, distributor number or quantity is skipped as `not_a_bom_table`.

### Line IDs and locations

| Case | `line_id` | `source_location` |
|---|---|---|
| CSV/TSV | `bom.csv#5` | `bom.csv row 5` |
| Workbook | `board.xlsx#BOM!5` | `board.xlsx sheet "BOM" row 5` |
| File has an accepted `line_id` column, all values filled and unique | that value, e.g. `BOM00001` | as above |
| File has an accepted `source_file` column (aggregated BOM) | as above | `...; aggregated row citing original file "Blades.xlsx" (original sheet/row unknown)` |

Rows are 1-based spreadsheet rows. For CSV a quoted cell with line breaks still counts as one row. Workbook IDs always include the sheet, so IDs stay stable if sheets are added. `source_file` is the file name, not the local path.

### Outcome

| Status | When |
|---|---|
| `complete` | Lines read, and every BOM table has an accepted part-number column. Skipped rows and sheets still appear as issues. |
| `partial` | Lines read, but some table has no accepted part-number column (`no_part_identifier_column`). |
| `failed` | `file_not_found`, `file_unreadable`, `binary_content`, `empty_file`, `malformed_text_table`, or headers with no lines (`no_bom_lines`). |
| `unsupported` | `unsupported_format`, `xlsx_reader_missing` (openpyxl absent, kind `operational`), or `no_bom_table`. |

Other issue codes: `empty_sheet`, `no_quantity_column`, `no_data_rows`, `column_mapping_note`, `column_role_maybe`, `line_id_column_not_usable`, `encoding_fallback`.

## 5. Column roles

Deterministic and model-free, ported from `bom_pipeline.py` sections 1-4.

| Method | Confidence | Status |
|---|---|---|
| header alias and values agree (`synonym+content`) | 0.84-0.99 | accepted |
| header alias only (`synonym`) | 0.82 | accepted |
| unknown header, values recognised (`content`) | up to 0.78 | maybe |
| lost a field to a better column, retried (`fallback`) | original − 0.25 | maybe or none |
| header and values disagree (`content-override`) | 0.55 | none, with a note |

One field gets one column. Values never override headers inside confusable groups (manufacturer/distributor; part number/distributor number/value/package; description/notes; quantity/cost/line number/level). They also never override `line_id`, `source_file`, `field_provenance`, `datasheet_url`, `populate_flag`, `notes`, `lifecycle_phase`, `currency`, `unit_of_measure` or `procurement_type`.

## 6. `prepare_identity`

### Rule order (first match wins)

Rules use general BOM conventions and are checked on the part-number cell. If no part-number column is accepted, the value column is read instead, and its identifiers never resolve.

| # | Rule | State · code | Examples |
|---|---|---|---|
| 1 | Not fitted: a populate column (`DNP: x`, `Fitted: No`); a marker as the whole cell or before brackets (`DNP`, `NA`, `N/A`, `n.a(0R)`, `NA(10k)`); a strong marker anywhere (`10k DNP`); or a strong marker in quantity/value/description (`DNP`, `do not populate`) | unsupported · `not_populated` | `NA(B4B-PH-K-S)`, quantity `DNP` |
| 2 | Title-block or footer row: quantity is words with no digits (not `A/R`, `ref`, `TBD`), and the identifier has no digits or a cell reads as a label (ends with `:`/`=`, contains *total*, *revision*, *approved*… or is a header alias) | unsupported · `document_row` | `BOM REVISION` / qty `Name`; `60` / qty `Juan V.` / `Total parts =` |
| 3 | Empty identifier | unresolved · `distributor_only` if a distributor number exists, `no_identifier_column` if no column, else `missing_identifier` | |
| 4 | Identifier repeats the distributor number, no observed manufacturer | unresolved · `distributor_only` | `81-GCM1555C1H180FA6J` in both columns |
| 5 | Placeholder (`*` or `?`, `TBD`, `XXX`, `Val`, `MPN`…) | unsupported · `placeholder_identifier` | KiCad `Val**` |
| 6 | Procurement type says made in-house (`make`, `in-house`, `printed`, `machined`…) | unsupported · `make_part` | LumenPnP `front-left-leg` |
| 7 | Board feature in the identifier (fiducial, test pad/point, logo, via, net tie, mounting hole, solder jumper, PCB antenna, CE/RoHS marks, jumper states *open/closed/soldered*), or in the footprint when the identifier is not part-number shaped (`SJ`, `LOGO`, `FIDUCIAL`…) | unsupported · `board_feature` | `TESTPAD`, `CE_Sign`, `HN1x2(Opened)`, `0R` on `SJ_2` |
| 8 | Digits only: 6+ digits, or 4+ with an observed manufacturer → part number; otherwise a value | unresolved · `value_only` | `60`; but `742792664`, Keystone `5015` are part numbers |
| 9 | Electrical value: values, R-codes, units, ratings, dielectrics, chip sizes (bracket text ignored) | unresolved · `value_only` | `22R`, `4k7`, `100nF 50V X7R`, `12.1k/1%/R0603`, `0R(Board_Mounted)` |
| 10 | Description: no digits, or several words with a 3+ letter word without digits (bracket text ignored) | unresolved · `description_only` | `Vertical jack connector`, `MMBT 3906 LT1` |
| 11 | Part-number shape outside brackets: letters and digits (or 6+ digits with dashes), 4-40 characters, `A-Z 0-9 - _ / . , + # :` | → resolution below | `PMEG2005CT,215`, `5-146135-4`, `MT41K256M16HA-125IT:E(...)` |
| 12 | Anything else | unresolved · `unrecognized_identifier` | `C1`, `1N4007\SMA` |

### Resolution of a part number (rule 11)

The line is **resolved** only when none of these reasons apply. Otherwise it is **ambiguous**, with one `uncertainty` issue per reason:

| Code | Reason |
|---|---|
| `manufacturer_not_observed` | No accepted manufacturer column, an empty cell, a generic name (`Generic`, `Multi-source…`, `various`), a label-like cell, provenance that is not observed, or unreadable provenance. |
| `multiple_manufacturers` | The cell lists several (`;`, `|`, `or`). |
| `identifier_whitespace_removed` | The observed text has spaces (`MIC5332-SSYMT TR` → `MIC5332-SSYMTTR` may not exist). |
| `identifier_from_value_column` | The identifier came from a value column. |
| `cells_without_header` | The row has values past the last header, so it may be shifted. |
| `identifier_is_distributor_number` | Same as the distributor number, which has an embedded part number (Xicon `301-330-RC`). |

- **observed** holds the exact cell text (outer spaces trimmed): kind `mpn` for rule 11, otherwise `other`. Its namespace is the raw manufacturer only when observed. Distributor numbers are listed as kind `distributor`.
- **candidates** holds one MPN: `norm_mpn` of the identifier (upper case, spaces removed, end punctuation stripped, **packaging suffixes and bracket text kept**, rule 9 option A). Its namespace is the canonical manufacturer when observed, otherwise `None`.
- **selected** equals the candidate only when resolved.

### Manufacturer

- **Observed** means a value from an accepted manufacturer column. If the file has an accepted `field_provenance` column (as in the corpus), the tag must be `observed`, or `joined:<source>` for a checked source.
- **Checked join sources:** only `px4_master`. On 2026-09-16 W2 checked the [PX4 parts database](https://github.com/pixhawk/Hardware/blob/master/A_PX4_PARTS_DATABASE.csv): it has `Mfg Part Num`/`Mfg Name` columns, and its rows for `STM32F405RGT6` (STMicroelectronics) and `ERJ-2RKF1001X` (Panasonic - ECG) match the corpus. Each such line emits an `Evidence` record pointing to that file. Its limitations say the match came from another product's database and that the join time is unknown. Other `joined:*` tags do not count.
- **Canonical names** are used in namespaces only, and the explanation always names the original text. Examples: `Murata Electronics North America` → `Murata`; `TDK Corporation` → `TDK`; `Keystone Electronics` → `Keystone`. Well-known acquisitions map to the current owner: Micrel/Atmel → Microchip, Linear Technology/Maxim → Analog Devices, Fairchild/ON Semiconductor → onsemi, International Rectifier/Cypress → Infineon, Freescale → NXP Semiconductors, Measurement Specialties → TE Connectivity, Intersil → Renesas. Nexperia and NXP stay separate.
- **Prefix rules** (`mpn_prefix_rules.json`, labels canonicalised on load) only add a "Hint only" sentence when the manufacturer is not observed. Prefixes of 3 characters or fewer are called low confidence. The hint never becomes a namespace.

### Distributor numbers

- **Namespace:** the distributor cell, or a distributor named in the column header (`Ref Mouser`, `LCSC Part #`). If only the number format suggests a distributor, the namespace stays `None` and the explanation says which format it resembles.
- **Formats:** Digi-Key `…-ND` (checked first), LCSC `C12345`, Mouser `NNN-part`. The embedded part must contain a letter or be 6+ digits, so RS stock numbers `123-4567` are not read as Mouser.
- `distributor_pn_mismatch` (uncertainty) is raised when a Mouser-format number's embedded part differs from the MPN and no other distributor is stated. The MPN is kept, and state is unaffected. On the corpus most flags are Mouser abbreviations (`81-GRM1555C1H270JZ01`); some are real conflicts (`BOM00001`: Yageo `CC0402ZRY5V7BB104` vs Mouser `810-C1005X7R1C104M`, a TDK part).

### Known evidence argument

Evidence records whose subject matches an observed identity or a candidate (same kind; same normalised value; same canonical namespace, or either `None`) are linked in `evidence_ids`. They never change the state. Malformed items raise `evidence_malformed`.

### Outcome

| Status | When |
|---|---|
| `complete` | An `IdentityResult` was produced, in any state. |
| `partial` | The line had no `column_roles`, so header aliases were used (`column_roles_missing`). |
| `failed` | `malformed_bom_line` (wrong types, headers/roles not aligned, role status inconsistent with confidence), or `no_column_information`. |

Unresolved codes are issue kind `input`, unsupported codes are kind `unsupported`, ambiguity reasons are kind `uncertainty`. Every issue has scope `prepare_identity:line <line_id>` and the line's `source_location`.

## 7. Decisions and who made them

| Question | Decision | By |
|---|---|---|
| Formats for Day 3 | Corpus CSV and raw CSV/TSV/XLSX | Owner |
| Python version | 3.11+; official Python 3.12.10 installed for testing | Owner |
| Use of `more` folder | Port selected parts of `bom_pipeline.py`; copy prefix rules | Owner |
| Tests | `unittest`, full corpus committed | Owner |
| When to resolve | MPN **and** observed manufacturer | Owner |
| Distributor numbers | Keep MPN, flag conflict; distributor-only lines stay unresolved | Owner |
| Non-parts | Keep as lines, identity `unsupported` | Owner |
| Git | W2 writes files on `main`, no commits; owner commits and pushes to `bom-ingestion` | Owner |
| Mapping gap | Contract change: `column_roles` with accepted / maybe (0.60-0.79) / none | Owner |
| `joined:px4_master` | Counts as observed after checking the source, with Evidence | Owner asked W2 to check and decide |
| Ambiguous candidates | MPN only, namespace `None` | Owner |
| XLSX sheets | All sheets | Owner |
| IDs and locations | Keep file line IDs, else `file#row` (`file#sheet!row` for workbooks) | Owner (sheet part added because all sheets are read) |
| MPN value | Observed raw, candidate normalised | Owner |
| Rules | General conventions, not corpus strings; brackets kept in candidate (option A) | Owner |
| Refinements found on the corpus | Chip-size tokens in values; bracket notes ignored for shape/description; `n.a`; `:` in MPNs; 6+ digit dashed numbers; identifier repeating the distributor number; short numbers with an observed manufacturer | W2, tested |
| W3 `identity_mismatches` (2026-09-17) | New helper `apply_identity_mismatches`: returns a new outcome; resolved → ambiguous, candidate kept | Owner |
| W5 context from the line's declared package/voltage | New helper `declared_fields`: raw text by accepted role, no parsing | Owner |
| Code/scope/namespace conventions differing between W2, W3 and W5 examples | Keep W2's; list the differences for W1 ([I/O contract](bom-ingestion-io-contract.md#conventions-still-open-for-w1-to-settle)) | Owner |

## 8. Changes from `more/bom_pipeline.py`

- Digi-Key numbers such as `445-7438-1-ND` matched the Mouser prefix first and were stripped to `7438-1-ND` (42 corpus rows). `-ND` is now checked first.
- `Nexperia` and `NXP` were merged into the non-company name `Nexperia/NXP`; they are now separate.
- `Comment` was listed for both part number and notes, so notes won. It now maps to value (Altium and JLCPCB use it like KiCad's Value).
- Columns were keyed by header text, so two columns with the same header overwrote each other. They are now keyed by position.
- Invalid UTF-8 was replaced silently (`errors="replace"`). It now falls back to cp1252/latin-1 with an issue.
- Only the first worksheet was read; now every sheet is.
- Skipped title, section and header rows were only counted; each is now an issue with its location.
- The alias table gained EDA/distributor headers, aggregated-BOM columns (`line_id`, `source_file`, `field_provenance`) and a `populate_flag` column. Aliases are checked for duplicates when the module loads.
- Prefix-rule labels are canonicalised on load (summary defect 1). A 3-character prefix match, such as bare `TPS`, is called low confidence (defect 2). Acquired names map to current owners (defect 3).
- Not ported: value/quantity/money normalisation and designator expansion. Those belong to later checks, not identity. The `lifecycle_phase` column is never written.

## 9. Results on `sami_bom.csv`

`ingest_bom`: `complete`, 2,511 lines. Every raw row and header matches the CSV exactly, and all line IDs `BOM00001`-`BOM02511` are kept. There are two `column_mapping_note` issues (`source_product` and `assembly_domain` lost to better columns). Runs in about 0.5 s.

| State | Lines | Main codes |
|---|---|---|
| resolved | 168 | 15 with `distributor_pn_mismatch` |
| ambiguous | 1,211 | 1,206 `manufacturer_not_observed`, 7 `identifier_whitespace_removed`, 3 `identifier_is_distributor_number` |
| unresolved | 753 | 395 `value_only`, 196 `description_only`, 144 `distributor_only`, 18 `unrecognized_identifier` |
| unsupported | 379 | 222 `not_populated`, 103 `board_feature`, 43 `make_part`, 8 `placeholder_identifier`, 3 `document_row` |

Most lines are ambiguous because only 177 corpus rows have a manufacturer that was observed or came from a checked join; 556 manufacturers were derived from prefixes. **W3:** expect about 168 resolved identities from this corpus. Ambiguous candidates carry an MPN with namespace `None`, which could still be looked up if W3 and W1 decide to allow that.

## 10. Tests

| Module | Covers |
|---|---|
| `test_column_mapping.py` | Header normalisation, alias uniqueness, tiers, header-only fields, duplicate headers, disagreement notes. |
| `test_ingest_bom.py` | Four synthetic layouts, failures (missing, unsupported, empty, binary, not a BOM, header only), encodings, TSV, line ID column, generated multi-sheet workbook, missing openpyxl, damaged workbook. |
| `test_prepare_identity.py` | Every rule and ambiguity reason, provenance, PX4 evidence, known evidence, maybe roles, malformed lines, identities from all fixtures and the workbook. |
| `test_corpus.py` | All 2,511 corpus lines: exact raw cells, locations, accepted roles, consistency of every identity, and 37 spot-checked line IDs. |
| `test_team_handoffs.py` | Every output from the corpus, fixtures and workbook matches `contracts.py` key for key; resolved identities fit W3's `lookup_lifecycle` subject; `declared_fields`; `apply_identity_mismatches` (new outcome, input untouched, repeats, bad input). |

Mutation check: undoing the Digi-Key fix fails 3 tests; letting a derived manufacturer count as observed fails 2.

## 11. Known limits

- **Raw formats are tested only with synthetic files.** The 46 original BOMs were not available, so reported pipeline accuracy (96.4% precision) is not re-measured here.
- `.xls`, `.ods`, PDF, and Arabic-header files are untested. Arabic aliases exist, but no test file does.
- Workbook formulas without saved values read as empty. Merged cells keep their value only in the top-left cell. Hidden sheets are read like others.
- One column per field: second-source columns (`Manufacturer 2`) get no role or a maybe role, so alternates are not offered as candidates.
- Multi-level BOMs (`level`, `parent_assembly`) are not interpreted.
- A single filled cell in a 3+ column table is treated as a section title, even if it is a part.
- Quantity text such as `Lot` with a digit-free identifier is read as a document row.
- Description phrases like "not fitted" mark a line not populated even if that only applies to one variant.
- Namespaces use canonical names, including acquisitions, which may not match every lookup source. The raw name stays in `observed`.
- Corpus `part_identifier` values have no provenance tag, so they are treated as read from the source file. The 142 Mutable Instruments rows show that some were copied from distributor numbers.
- `apply_identity_mismatches` records mismatch text as given; it cannot tell a real mismatch from a wrong report, and it never re-resolves. Its issues have no `source_location` unless the identity outcome already carried one.
- `declared_fields` returns raw text only; `0u1`, `0402-CAP` or `33pF\50V/5%` are not interpreted.
- The PX4 check covered the database layout and two rows, not all 9 joined corpus rows.

## 12. Handoff

- **W1:** `ingest_bom(path)`, then `prepare_identity(line, [])` for each line. Show ingestion issues with `source_location`; `partial` means some identities are limited, not that the file failed. After W3 runs for an original part, pass its `identity_mismatches` to `apply_identity_mismatches` and keep the returned outcome. Please coordinate agreement on section 1 and on the open conventions.
- **W3:** look up only `state == "resolved"`, using `selected` (namespace is a canonical manufacturer such as `Texas Instruments`, not `TI`). Evidence from `prepare_identity` belongs in the carried evidence.
- **W4:** use the same `selected` identity as `AlternativeSearchRequest.original`. Candidate identity mismatches stay with W4.
- **W5:** refer to originals by `line_id`/`source_location`. Use `declared_fields(line)` for the original's declared package, value and description. `observed` keeps raw text. Distributor identities have kind `distributor` and never stand in for an MPN.
