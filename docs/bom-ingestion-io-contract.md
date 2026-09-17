# BOM Input and Identity: Input / Output Contract

**Branch:** `bom-ingestion` · What Python hands W2 at each step, and what W2 hands back.

> Two main boundaries plus two small helpers. W2 owns `ingest_bom` (once per submitted file) and `prepare_identity` (once per BOM line), as in the scaffold. Two helpers were added for hand-offs the W3 and W5 contracts describe: `apply_identity_mismatches` (W3's `identity_mismatches` "route back to Student 2") and `declared_fields` (W5's context "taken from the original line's declared package/voltage"). All four live in [ingestion.py](../bom_scaffold/ingestion.py).

Types come from [contracts.py](../bom_scaffold/contracts.py), including the proposed `ColumnRole` / `BomLine.column_roles` (see [notes §1](bom-ingestion-notes.md#1-contract-change-proposal)). **Every example below is real output** from this branch, run on `tests/data/sami_bom.csv` or the test fixtures, shortened only where marked `...`. The rules behind each decision are in [bom-ingestion-notes.md](bom-ingestion-notes.md).

## Overview: one file in, one identity per line out

All four functions are plain, deterministic Python: no model calls, no network, and the same input gives the same output.

```
submitted file ──▶ ingest_bom ──────────────▶ Outcome[list[BomLine]]      (once per file)
                                                   │ each accepted line
                                                   ▼
known evidence ──▶ prepare_identity ────────▶ Outcome[IdentityResult]    (once per line)
                                                   │
                     state == "resolved" ──────────┼──▶ W3 lookup_lifecycle(subject=selected)
                     any other state ──────────────┼──▶ PartResult with the reason; dependent work blocked
                                                   │
W3 identity_mismatches ──▶ apply_identity_mismatches ──▶ new Outcome[IdentityResult]
BomLine ──▶ declared_fields ──▶ {field: raw text} ──▶ W1/W5 AssessmentContext
```

W1's coordinator calls these; W2 never calls other students' code. Nothing here decides lifecycle, replacements or compatibility.

## Boundary 1 — ingest_bom

Reads one submitted BOM file and turns every BOM row into a `BomLine` without changing a cell.

### Expected input

```python
ingest_bom(source_locator="C:/uploads/title_sections_mouser.csv")
```

**source_locator** A path (`str`) to one file on disk. Only the file name is kept in the output, never the full local path.

| Accepted form | Details |
|---|---|
| `.csv` | Delimiter detected from `,` `;` tab `|`. UTF-8 (with or without BOM), UTF-16 with BOM; anything else is read as cp1252/latin-1 with an `encoding_fallback` issue. Quoted cells may contain commas and line breaks. |
| `.tsv` | Tab-separated, same encodings. |
| `.xlsx`, `.xlsm` | **Every worksheet** is read (needs `openpyxl`). Cells are read as Excel last calculated them. |
| other (`.xls`, `.pdf`, no extension) | Not read: `unsupported`. |

What a file should look like (no fixed template is required):

- **One BOM line per row**, with a header row somewhere in the **first 15 rows**. Title rows above it are allowed and reported.
- **Headers may use any common wording.** `Manufacturer Part Number`, `Mfr. Part #`, `Designation`, `Qty`, `Ref Mouser`, `LCSC Part #` and Arabic headers all work; section 5 of the notes lists them.
- **Blank rows, section titles ("SMT parts") and repeated header rows are allowed.** They are skipped and reported.
- **Useful columns:** part number, manufacturer, distributor and distributor number, quantity, value, package, description. A sheet with none of part number, distributor number or quantity is skipped as not a BOM.

### What happens inside

1. Open the file, decode text or open the workbook. Failures stop here with `failed`/`unsupported`.
2. For each table (the CSV, or each worksheet), find the header row.
3. Walk the rows below it. Blank rows are skipped; section titles and repeated headers are reported and skipped. A row with values past the last header is reported as possibly shifted.
4. Map columns from up to 200 kept rows: alias match plus value profiling, then one column per field. Each column gets a `ColumnRole` (`accepted` ≥ 0.80, `maybe` 0.60–0.79) or `None`.
5. Build one `BomLine` per kept row, with line ID, location, raw cells, headers and column roles.

### Expected output

```python
Outcome(
    status="partial",   # complete | partial | failed | unsupported
    value=[
        BomLine(
            line_id="title_sections_mouser.csv#5",
            source_file="title_sections_mouser.csv",
            source_location="title_sections_mouser.csv row 5",
            raw_cells=["R1", "1", "RES 1K 1% 0402", "667-ERJ-2RKF1001X"],
            headers=["Designator", "Qty", "Description", "Ref Mouser"],
            column_roles=[
                ColumnRole(field="reference_designators", confidence=0.94, status="accepted",
                           method="synonym+content", reason="header is an alias for reference_designators; 75% of sampled values agree"),
                ColumnRole(field="quantity", confidence=0.99, status="accepted", method="synonym+content", reason="..."),
                ColumnRole(field="description", confidence=0.86, status="accepted", method="synonym+content", reason="..."),
                ColumnRole(field="distributor_pn", confidence=0.99, status="accepted", method="synonym+content", reason="..."),
            ],
        ),
        ...  # rows 6, 7 and 9
    ],
    issues=[
        Issue(kind="input", code="row_above_header",
              message="title_sections_mouser.csv row 1 is above the detected header (row 2) and was not read as a BOM line: Blades, v4.0a",
              scope="ingest_bom:file", source_location="title_sections_mouser.csv row 1"),
        Issue(kind="input", code="section_row", message="... row 4 ... SMT parts", scope="ingest_bom:file",
              source_location="title_sections_mouser.csv row 4"),
        Issue(kind="input", code="section_row", message="... row 8 ... Through-hole parts", scope="ingest_bom:file",
              source_location="title_sections_mouser.csv row 8"),
        Issue(kind="input", code="no_part_identifier_column",
              message="title_sections_mouser.csv has no column accepted as a manufacturer part number (confidence 0.80 or more), so identities for its lines are limited.",
              scope="ingest_bom:file", source_location="title_sections_mouser.csv"),
    ],
    evidence=[],
)
```

**status**

| Status | `value` | Meaning |
|---|---|---|
| `complete` | lines | Every BOM table has an accepted part-number column. Skipped rows and sheets are still listed in `issues`. |
| `partial` | lines | Some table has no accepted part-number column, so identities will be limited. |
| `failed` | `None` | Nothing usable: `file_not_found`, `file_unreadable`, `binary_content`, `empty_file`, `malformed_text_table`, `no_bom_lines`. |
| `unsupported` | `None` | `unsupported_format`, `xlsx_reader_missing` (kind `operational`), `no_bom_table`. |

A failed read looks like this:

```python
Outcome(status="failed", value=None, evidence=[], issues=[
    Issue(kind="input", code="file_not_found", message='No file named "absent.xlsx" was found at the submitted location.',
          scope="ingest_bom:file", source_location="absent.xlsx")])
```

**value — each BomLine**

| Field | Form | Example |
|---|---|---|
| `line_id` | Unique within the file and stable across runs. The file's own ID column is used if every value is filled and unique; otherwise `file#row`, or `file#sheet!row` for workbooks. | `BOM01595`, `bom.csv#5`, `board.xlsx#BOM!4` |
| `source_file` | File name of the submitted file | `sami_bom.csv` |
| `source_location` | 1-based spreadsheet row. For aggregated files it also names the original file the row cites. | `board.xlsx sheet "BOM" row 4`; `sami_bom.csv row 1596; aggregated row citing original file "Clouds.xlsx" (original sheet/row unknown)` |
| `raw_cells` | `list[str \| None]`, exactly as read. `None` pads short rows and marks empty workbook cells. | `["R1", "1", "RES 1K 1% 0402", "667-ERJ-2RKF1001X"]` |
| `headers` | Original header text, the same length as `raw_cells` (`None` past the header) | `["Designator", "Qty", ...]` |
| `column_roles` | One `ColumnRole` or `None` per cell; the same for every line of a table | see above |

**issues** Every row that was not read, and every weak column decision, with a location: `row_above_header`, `section_row`, `repeated_header_row`, `cells_beyond_header`, `empty_sheet`, `not_a_bom_table`, `column_mapping_note`, `column_role_maybe`, `no_part_identifier_column`, `no_quantity_column`, `no_data_rows`, `line_id_column_not_usable`, `encoding_fallback`.

**evidence** Always `[]`; reading a file makes no source-backed claims.

## Boundary 2 — prepare_identity

Decides what part one original line refers to, and selects an identity only when the line justifies it. Called once per `BomLine`.

### Expected input

```python
prepare_identity(
    line=BomLine(...),   # one line from ingest_bom, unchanged
    evidence=[],         # Evidence records already known in this run; usually empty
)
```

**line** Normally straight from `ingest_bom`. Hand-made lines must have `line_id`, `source_file` and `source_location` as non-empty strings, and `raw_cells` as `list[str | None]`. If present, `headers` and `column_roles` must be the same length as `raw_cells`, and a role's `status` must match its confidence. A line without `column_roles` still works through header aliases, with status `partial`.

**evidence** `list[Evidence]`. A record whose `subject` matches one of the line's identities is linked in `evidence_ids` but never changes the decision. Malformed records give `evidence_malformed`.

### What happens inside

1. Validate the line; read only cells whose role is `accepted`.
2. Read the manufacturer. It counts as **observed** only when it comes from an accepted manufacturer column and, if the file has a provenance column, is tagged `observed` or `joined:px4_master` (a checked source). Generic names, several names, or labels don't count.
3. Classify the part-number cell (first match wins): not populated → document/footer row → empty → repeats the distributor number → placeholder → made in-house → board feature → number or electrical value → description → part-number shape → unrecognized.
4. For a part-number shape, build the candidate (upper case, spaces removed, suffixes and bracket text kept). It is resolved only when the manufacturer is observed and nothing else raises doubt.
5. Add distributor identities, mismatch warnings, prefix hints, evidence and the explanation.

### Expected output

A resolved line (`BOM01595`, manufacturer from the checked PX4 database):

```python
Outcome(
    status="complete",   # complete | partial | failed
    value=IdentityResult(
        line_id="BOM01595",
        observed=[
            PartIdentity(kind="mpn", value="STM32F405RGT6", namespace="STMicroelectronics"),
            PartIdentity(kind="distributor", value="511-STM32F405RGT6", namespace="Mouser"),
        ],
        candidates=[PartIdentity(kind="mpn", value="STM32F405RGT6", namespace="STMicroelectronics")],
        selected=PartIdentity(kind="mpn", value="STM32F405RGT6", namespace="STMicroelectronics"),
        state="resolved",   # resolved | ambiguous | unresolved | unsupported
        explanation='Resolved: manufacturer part number "STM32F405RGT6" from STMicroelectronics (manufacturer from the checked source "px4_master" (provenance "joined:px4_master")).',
        evidence_ids=["BOM01595/identity/manufacturer-join/px4_master"],
    ),
    issues=[],
    evidence=[
        Evidence(
            evidence_id="BOM01595/identity/manufacturer-join/px4_master",
            subject=PartIdentity(kind="mpn", value="STM32F405RGT6", namespace="STMicroelectronics"),
            claim='The manufacturer "STMicroelectronics" of part number "STM32F405RGT6" was filled in from an exact part-number match in the PX4 / Pixhawk Hardware project parts database.',
            source_locator="https://github.com/pixhawk/Hardware/blob/master/A_PX4_PARTS_DATABASE.csv",
            publisher="PX4 / Pixhawk Hardware project",
            retrieved_at="2026-09-16T19:08:07+00:00",
            published_on=None, effective_on=None,
            limitations=["The manufacturer came from an exact part-number match against another product's parts database; ...", "..."],
        ),
    ],
)
```

An ambiguous line (`BOM00145`, manufacturer only guessed from the prefix):

```python
value=IdentityResult(
    line_id="BOM00145",
    observed=[PartIdentity(kind="mpn", value="MISB-SWMM-5B-LF(USB_MICRO)", namespace=None)],
    candidates=[PartIdentity(kind="mpn", value="MISB-SWMM-5B-LF(USB_MICRO)", namespace=None)],
    selected=None,
    state="ambiguous",
    explanation='Ambiguous: "MISB-SWMM-5B-LF(USB_MICRO)" looks like a manufacturer part number but is not selected because manufacturer "Olimex (module-level)" is tagged "derived:mpn_prefix" in provenance, not observed. The text in brackets ... Hint only: ...',
    evidence_ids=[],
),
issues=[Issue(kind="uncertainty", code="manufacturer_not_observed",
              message='Identity not selected: manufacturer "Olimex (module-level)" is tagged "derived:mpn_prefix" in provenance, not observed.',
              scope="prepare_identity:line BOM00145",
              source_location='sami_bom.csv row 146; aggregated row citing original file "ESP32-EVB_Rev_B.csv" (original sheet/row unknown)')]
```

An unresolved line (`BOM01447`, distributor number copied into the part-number column) and an unsupported line (`BOM00437`):

```python
value=IdentityResult(line_id="BOM01447", state="unresolved", selected=None, candidates=[],
                     observed=[PartIdentity(kind="distributor", value="81-GCM1555C1H180FA6J", namespace="Mouser")],
                     explanation='Unresolved (distributor_only): the part-number cell repeats the distributor number "81-GCM1555C1H180FA6J"; it contains "GCM1555C1H180FA6J", which may be the manufacturer part number but is not confirmed. ...',
                     evidence_ids=[])
issues=[Issue(kind="input", code="distributor_only", message="...", scope="prepare_identity:line BOM01447", source_location="...")]

value=IdentityResult(line_id="BOM00437", state="unsupported", selected=None, candidates=[],
                     observed=[PartIdentity(kind="other", value="NA", namespace=None)],
                     explanation='Unsupported (not_populated): "NA" marks a part that is not fitted (do not populate).',
                     evidence_ids=[])
issues=[Issue(kind="unsupported", code="not_populated", message="...", scope="prepare_identity:line BOM00437", source_location="...")]
```

**status**

| Status | Meaning |
|---|---|
| `complete` | An `IdentityResult` exists. **Any state**, including unresolved or unsupported, is a finished answer. |
| `partial` | The line had no `column_roles`, so header aliases were used (`column_roles_missing`). |
| `failed` | `value=None`: `malformed_bom_line` or `no_column_information`. |

**value.state** — what downstream may do with it

| State | `selected` | `candidates` | Meaning | Issue kind · codes |
|---|---|---|---|---|
| `resolved` | the MPN | `[selected]` | MPN with an observed manufacturer and no doubt. **Only this state goes to W3.** | none needed (may carry `distributor_pn_mismatch`) |
| `ambiguous` | `None` | one MPN, namespace `None` unless the manufacturer is observed | Looks like an MPN, but something is missing or doubtful. | `uncertainty` · `manufacturer_not_observed`, `multiple_manufacturers`, `identifier_whitespace_removed`, `identifier_from_value_column`, `cells_without_header`, `identifier_is_distributor_number`, `identity_mismatch_reported` |
| `unresolved` | `None` | `[]` | No manufacturer part number can be read. | `input` · `missing_identifier`, `no_identifier_column`, `distributor_only`, `value_only`, `description_only`, `unrecognized_identifier` |
| `unsupported` | `None` | `[]` | Not a purchased part. | `unsupported` · `not_populated`, `document_row`, `placeholder_identifier`, `make_part`, `board_feature` |

**value.observed** What the line literally says. The MPN cell is kept as trimmed raw text; its namespace is the raw manufacturer text only if that manufacturer is observed. Kind is `other` when the cell is not a part number, and `distributor` for distributor numbers, with the distributor from its column or header, else `None`.

**value.candidates / selected** Normalised MPN: upper case, spaces removed, end punctuation stripped, **packaging suffixes and bracket text kept**. Namespace is the canonical manufacturer name (e.g. `Murata Electronics North America` → `Murata`, `Micrel Inc` → `Microchip`); the explanation names the original.

**value.explanation** Human-readable reason, notes about normalisation and hints. When columns had `maybe` roles, a final section `Maybe column roles (0.60-0.79), not used for this identity:` lists them with their cells.

**evidence / evidence_ids** New `Evidence` only for checked joins (currently PX4). Every ID in `evidence_ids` resolves in this outcome's `evidence` or in the `evidence` argument passed in.

## Helper 3 — declared_fields

The original line's own values by column role, for W1/W5 to build `AssessmentContext` ("fields taken from the original line's declared package/voltage").

### Expected input

```python
declared_fields(line=BomLine(...))   # a line from ingest_bom
```

### Expected output

`dict[str, str | None]`, no `Outcome` wrapper. Real output for `BOM01595` (shortened):

```python
{
    "line_id": "BOM01595", "source_file": "Clouds.xlsx", "reference_designators": "IC5", "quantity": "1",
    "part_identifier": "STM32F405RGT6", "manufacturer": "STMicroelectronics", "description": "STM32F405RGT6",
    "value": None, "package": "TQFP64", "distributor": "Mouser", "distributor_pn": "511-STM32F405RGT6",
    "unit_cost": "13.08800", "currency": "USD", "lifecycle_phase": None, ...
}
```

| Case | Result |
|---|---|
| Column accepted, cell filled | exact raw text, **not parsed** (`"0u1"`, `"33pF\\50V/5%"`, `"0402-CAP"`) |
| Column accepted, cell empty | `None` (unknown, not a mismatch) |
| No accepted column (none, or only `maybe`) | key absent |
| Line without `column_roles`, or not a line | `{}` |

For aggregated files, `source_file` here is the cell (the original file the row cites), not `BomLine.source_file`. Units, tolerances and package equivalence are W5's to interpret.

## Helper 4 — apply_identity_mismatches

W3's `EvidenceResearchResult.identity_mismatches` "route back to Student 2 (original parts) … never edited in place". Call it only for **original parts**; candidate mismatches go to W4.

### Expected input

```python
apply_identity_mismatches(
    identity=Outcome[IdentityResult](...),   # the outcome prepare_identity returned for that line
    mismatches=["Found datasheet is for STM32F405RGT7, not STM32F405RGT6"],   # list[str], from W3
    reported_by="Evidence Researcher",       # short label used in messages
)
```

### Expected output

A **new** outcome; the one passed in is not modified. Real output for `BOM01595`:

```python
Outcome(
    status="complete",   # unchanged from the input outcome
    value=IdentityResult(
        line_id="BOM01595",
        observed=[...unchanged...],
        candidates=[PartIdentity(kind="mpn", value="STM32F405RGT6", namespace="STMicroelectronics")],
        selected=None,          # was the MPN
        state="ambiguous",      # was "resolved"
        explanation='Resolved: ... \nSelection withdrawn: Evidence Researcher reported evidence that may concern a different part (Found datasheet is for STM32F405RGT7, not STM32F405RGT6). The candidate is kept for review.',
        evidence_ids=["BOM01595/identity/manufacturer-join/px4_master"],
    ),
    issues=[Issue(kind="uncertainty", code="identity_mismatch_reported",
                  message="Evidence Researcher reported an identity mismatch: Found datasheet is for STM32F405RGT7, not STM32F405RGT6",
                  scope="apply_identity_mismatches:line BOM01595")],
    evidence=[...unchanged...],
)
```

| Case | Result |
|---|---|
| `resolved` identity | becomes `ambiguous`, `selected=None`, candidate kept, one issue per mismatch |
| other states | state unchanged, note added, one issue per mismatch |
| empty list, or mismatches already recorded | equal to the input |
| a blank or non-text entry, or not a list | `identity_mismatch_malformed` issue; other entries still apply |
| `identity` is not an Outcome | `failed`, `malformed_identity_outcome` |

The issue copies `source_location` from the outcome's existing issues when there are any. W1 may need to add the line's location itself.

## How teammates use W2 outputs

| Who | Takes | From W2 | Their contract |
|---|---|---|---|
| W1 `coordinate_bom` | the file | `ingest_bom(path)`, then `prepare_identity(line, [])` for each line in `value` | shows ingestion `issues` with `source_location`; `partial` is not a failure |
| W1 `assemble_run` | `RunResult.ingestion`, `PartResult.line`, `PartResult.identity` | the two outcomes, unchanged; add identity `evidence` to `PartResult.evidence` | non-resolved identities block dependent work with their explanation |
| W3 `lookup_lifecycle` | `subject: PartIdentity` "already-resolved" | `identity["value"]["selected"]` when `state == "resolved"` (168 of 2,511 corpus lines) | W3's `w3_input_output_contract.pdf`, boundary 1 |
| W3 → W2 | `identity_mismatches` for originals | `apply_identity_mismatches(identity, mismatches, "Evidence Researcher")` | W3 boundary 2 |
| W4 `invoke_alternative_finder` | `AlternativeSearchRequest.original` | the same `selected` identity | Alternative Finder flow image (unlabeled), step 1 "Entry and normalize" |
| W5 `check_candidate` | `candidate.original`, `AssessmentContext` | `selected`; `declared_fields(line)` for declared package/value | W5's `replacement-checks-reporting-contract.md`, boundary 1 |
| W5 `render_report` | link back to the original line | `BomLine.line_id`, `source_file`, `source_location`, `raw_cells`, identity `explanation` | W5 boundary 2 |

## Conventions still open (for W1 to settle)

The contracts leave these open, and the teammates' examples differ from each other. W2 keeps its current form and lists the differences here.

| Topic | W2 | W3 example | W5 example |
|---|---|---|---|
| Issue codes | snake_case (`not_populated`) | snake_case (`search_timeout`) | kebab-case (`row-unreadable`) |
| Issue scope | `<step>:<unit> <id>`, e.g. `prepare_identity:line BOM00001`, `ingest_bom:file` (step **and** line, as contracts.md asks) | not shown | `line:L-014` (no step) |
| Manufacturer namespace | canonical full name (`Texas Instruments`, `STMicroelectronics`), as distributor data uses | `TI` | `TI` |
| Evidence IDs | descriptive and unique per line (`BOM01595/identity/manufacturer-join/px4_master`) | `ev-101` | `ev-201` |
| Line IDs | the file's own ID, or `file#row` / `file#sheet!row` | — | `L-014` |
| Timestamps | `2026-09-16T19:08:07+00:00` | `2026-09-17T10:00:00Z` | `2026-09-17T10:05:00Z` |

All of these are valid for `contracts.py`. They only matter where someone compares strings, e.g. an `issue.code` filter or a namespace equality check.

---

Related: [Notes and rules](bom-ingestion-notes.md) · [Student 2 brief](../briefs/02-bom-ingestion.html) · [Data contracts](contracts.md) · [Types](../bom_scaffold/contracts.py) · [Interfaces](interfaces.md) · [ingestion.py](../bom_scaffold/ingestion.py)
