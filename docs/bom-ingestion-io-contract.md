# Student 2 — BOM Input and Identity: Input / Output Contract

**Branch:** `bom-ingestion` · **Easier to read:** [HTML version](bom-ingestion-io-contract.html) (same content; open it from your local clone, since GitHub shows HTML as source) · [Notes and rules](bom-ingestion-notes.md) · [Student 2 brief](../briefs/02-bom-ingestion.html)

Student 2 turns a BOM file into traceable lines and decides what part each line is. The four functions live in [ingestion.py](../bom_scaffold/ingestion.py). They are plain, deterministic Python: no model calls, no network. Examples are real outputs from this branch, shortened where marked `...`.

## 1. Workflow

```
file path ──▶ ingest_bom ──────────▶ Outcome[list[BomLine]]        once per file
                                          │ each line
                                          ▼
              prepare_identity ────▶ Outcome[IdentityResult]      once per line
                                          │
               state == "resolved" ───────┼──▶ Student 3: lookup_lifecycle(subject=selected)
               any other state ───────────┴──▶ kept with its reason; no lifecycle lookup

Student 3 mismatches ──▶ apply_identity_mismatches ──▶ new Outcome[IdentityResult]
BomLine ──▶ declared_fields ──▶ {field: raw text} ──▶ Students 1 and 5 (AssessmentContext)
```

Student 1's coordinator calls these functions. Student 2 decides nothing about lifecycle, replacements or compatibility.

## 2. Input and final output

| | Function | Form |
|---|---|---|
| **Input** | `ingest_bom(source_locator)` | One file path (`str`) to a `.csv`, `.tsv`, `.xlsx` or `.xlsm`. |
| **Output 1** | `ingest_bom`, once per file | `Outcome[list[BomLine]]`: the file's lines. |
| **Output 2 — final answer** | `prepare_identity(line, [])`, once per line | `Outcome[IdentityResult]`: what part the line is. |

```python
# Output 1
{"status": "complete", "value": [BomLine, ...], "issues": [Issue, ...], "evidence": []}

# Output 2 for one line (BOM01595)
{"status": "complete",
 "value": {"line_id": "BOM01595",
           "observed":   [{"kind": "mpn", "value": "STM32F405RGT6", "namespace": "STMicroelectronics"},
                          {"kind": "distributor", "value": "511-STM32F405RGT6", "namespace": "Mouser"}],
           "candidates": [{"kind": "mpn", "value": "STM32F405RGT6", "namespace": "STMicroelectronics"}],
           "selected":    {"kind": "mpn", "value": "STM32F405RGT6", "namespace": "STMicroelectronics"},
           "state": "resolved",
           "explanation": "Resolved: manufacturer part number \"STM32F405RGT6\" from STMicroelectronics ...",
           "evidence_ids": ["BOM01595/identity/manufacturer-join/px4_master"]},
 "issues": [],
 "evidence": [...]}
```

**Key field: `selected`.** When `state` is `"resolved"`, Student 3 receives it as `lookup_lifecycle(subject=selected)`. Otherwise it is `None`, and `issues` explains why.

Student 1 stores Output 1 as `RunResult.ingestion`, and each line with its Output 2 as `PartResult.line` and `PartResult.identity`. A 2,511-row BOM gives one list of 2,511 lines and 2,511 identity outcomes; on the corpus, 168 are resolved.

## 3. `ingest_bom` — read the file

**Input:** a path to one file. Only the file name is kept in the output.

| Format | Reading |
|---|---|
| `.csv`, `.tsv` | Delimiter detected (`,` `;` tab `|`). UTF-8/UTF-16; other encodings are read with an `encoding_fallback` issue. |
| `.xlsx`, `.xlsm` | Every worksheet (needs `openpyxl`). |
| anything else | `unsupported`. |

The file needs one BOM line per row and a header row within the first 15 rows. Any common header wording works (`Manufacturer Part Number`, `Mfr. Part #`, `Qty`, `Ref Mouser`, `LCSC Part #`…). Title rows, blank rows, section rows ("SMT parts") and repeated headers are skipped and reported.

**Output:** `Outcome[list[BomLine]]`.

| Status | `value` | When |
|---|---|---|
| `complete` | lines | Every table has a part-number column. |
| `partial` | lines | Some table has no part-number column; identities will be limited. |
| `failed` | `None` | e.g. `file_not_found`, `file_unreadable`, `empty_file`, `no_bom_lines`. |
| `unsupported` | `None` | `unsupported_format`, `xlsx_reader_missing`, `no_bom_table`. |

| `BomLine` field | Form | Example |
|---|---|---|
| `line_id` | The file's own ID column if unique, else `file#row` or `file#sheet!row` | `BOM01595`, `bom.csv#5`, `board.xlsx#BOM!4` |
| `source_file` | Submitted file name | `sami_bom.csv` |
| `source_location` | 1-based row; aggregated files also name the original file | `board.xlsx sheet "BOM" row 4` |
| `raw_cells` | Cells exactly as read (`None` = empty/padding) | `["R1", "1", "RES 1K 1% 0402", "667-ERJ-2RKF1001X"]` |
| `headers` | Original headers, same length as `raw_cells` | `["Designator", "Qty", "Description", "Ref Mouser"]` |
| `column_roles` | One `ColumnRole` or `None` per cell: `{field, confidence, status, method, reason}`, status `accepted` (≥ 0.80) or `maybe` (0.60–0.79) | `{"field": "quantity", "confidence": 0.99, "status": "accepted", ...}` |

Every skipped row or weak column is an issue with `source_location`, e.g. `Issue(kind="input", code="section_row", scope="ingest_bom:file", source_location="bom.csv row 4", message="...")`.

## 4. `prepare_identity` — decide the part

**Input:** one `BomLine` from `ingest_bom`, and a list of already-known `Evidence` (usually `[]`). Matching evidence is linked, never used to change the decision.

**Inside:**
1. Read only cells with an `accepted` column role.
2. Check whether the manufacturer was really observed: from a manufacturer column, and not tagged as derived or guessed.
3. Classify the part-number cell, and resolve only an MPN with an observed manufacturer. The rules are in the [notes](bom-ingestion-notes.md#5-identity-rules).

**Output:** `Outcome[IdentityResult]`. `status` is `complete` for any state; `partial` if the line had no `column_roles`; `failed` for a malformed line.

| State | `selected` | Meaning | Typical issue codes |
|---|---|---|---|
| `resolved` | the MPN | MPN with an observed manufacturer. **Only this goes to Student 3.** | none (maybe `distributor_pn_mismatch`) |
| `ambiguous` | `None` | Looks like an MPN, but something is missing or doubtful. `candidates` holds it. | `manufacturer_not_observed`, `identifier_whitespace_removed`, `identity_mismatch_reported` |
| `unresolved` | `None` | No manufacturer part number can be read. | `value_only`, `description_only`, `distributor_only`, `missing_identifier` |
| `unsupported` | `None` | Not a purchased part. | `not_populated`, `board_feature`, `make_part`, `document_row` |

- **`observed`:** the cell text as written (kind `mpn`, `other` or `distributor`).
- **`candidates` / `selected`:** normalised MPN (upper case, spaces removed, suffixes and brackets kept) with a canonical manufacturer name, e.g. `Micrel Inc` → `Microchip`.
- **`explanation`:** the reason in words; `maybe` column roles are listed at the end.
- **`evidence`:** new `Evidence` only when a checked source (the PX4 parts database) supplied the manufacturer.

Example of an ambiguous line:

```python
{"line_id": "BOM00145", "state": "ambiguous", "selected": None,
 "candidates": [{"kind": "mpn", "value": "MISB-SWMM-5B-LF(USB_MICRO)", "namespace": None}],
 "explanation": "Ambiguous: ... manufacturer \"Olimex (module-level)\" is tagged \"derived:mpn_prefix\" in provenance, not observed. ..."}
# issues: [{"kind": "uncertainty", "code": "manufacturer_not_observed", "scope": "prepare_identity:line BOM00145", ...}]
```

## 5. Helpers

### `declared_fields(line)` — for Students 1 and 5

**Input:** a `BomLine`. **Output:** `dict[str, str | None]` of raw text by accepted column role, for building `AssessmentContext`.

```python
declared_fields(line)  # BOM01595
{"package": "TQFP64", "value": None, "description": "STM32F405RGT6", "manufacturer": "STMicroelectronics",
 "quantity": "1", "distributor_pn": "511-STM32F405RGT6", "source_file": "Clouds.xlsx", ...}
```

The text is never parsed. `None` means the column exists but the cell is empty. A missing key means there's no accepted column. A line without roles gives `{}`.

### `apply_identity_mismatches(identity, mismatches, reported_by)` — for Student 3's reports

**Input:** the `Outcome[IdentityResult]` for an original part, Student 3's `identity_mismatches` (`list[str]`) and a label such as `"Evidence Researcher"`.

**Output:** a **new** outcome; the one passed in is unchanged.
- A `resolved` identity becomes `ambiguous` with `selected=None`, and its candidate is kept.
- Each mismatch adds an `identity_mismatch_reported` issue; repeats add nothing.
- Other states keep their state.

Candidate mismatches go to Student 4, not here.

## 6. How teammates use it

| Student | Uses |
|---|---|
| 1 — integration | Calls `ingest_bom`, then `prepare_identity` per line; shows issues with `source_location`; passes Student 3's mismatches to `apply_identity_mismatches`; stores the outcomes in `RunResult` / `PartResult`. |
| 3 — lifecycle | `selected` of resolved lines as the `lookup_lifecycle` subject; reports `identity_mismatches` back. |
| 4 — replacements | The same `selected` as `AlternativeSearchRequest.original`. |
| 5 — checks/report | `selected` as `candidate.original`; `declared_fields(line)` for the original's package/value; `line_id` and `source_location` to link the report back to the BOM row. |

## 7. Open conventions (for Student 1 to settle)

The contracts leave these open, and the students' examples differ. They only matter where someone compares strings.

| Topic | Student 2 | Student 3 example | Student 5 example |
|---|---|---|---|
| Issue codes | `not_populated` | `search_timeout` | `row-unreadable` |
| Issue scope | `prepare_identity:line BOM00001` | — | `line:L-014` |
| Manufacturer names | `Texas Instruments` | `TI` | `TI` |
| Evidence IDs | `BOM01595/identity/manufacturer-join/px4_master` | `ev-101` | `ev-201` |
