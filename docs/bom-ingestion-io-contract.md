# Student 2 — BOM Input and Identity: Input / Output Contract

**Branch:** `bom-ingestion` · [Notes and rules](bom-ingestion-notes.md)

Student 2 turns a BOM file into traceable lines and decides what part each line is. The six functions live in [ingestion.py](../bom_scaffold/bom/ingestion.py). They are plain, deterministic Python: no model calls, no network. Examples are real outputs from this branch, shortened where marked `...`.

## 1. Workflow

```
file path ──▶ ingest_bom ──────────▶ Outcome[list[BomLine]]        once per file
                                          │ each line
                                          ▼
              prepare_identity ────▶ Outcome[IdentityResult]      once per line
                                          │
     lookup_subject(identity) ────────────┼──▶ resolved: the selected MPN and manufacturer
                                          │    ambiguous, only the manufacturer missing: the MPN alone
                                          │    any other state: None (kept with its reason, no lookup)
                                          ▼
              Student 3: lookup_lifecycle(subject) ──▶ confirm_manufacturer (MPN-alone lookups only)
                                          │              ──▶ new Outcome[IdentityResult]: resolved or still ambiguous
                                          └─ not settled, and lookup_subjects offers a second subject
                                             (the MPN without bracketed notes) ──▶ asked again, once

Student 3 mismatches ──▶ apply_identity_mismatches ──▶ new Outcome[IdentityResult]
BomLine ──▶ declared_fields ──▶ {field: raw text} ──▶ Students 1 and 5 (AssessmentContext)
```

Student 1's coordinator calls these functions. Student 2 decides nothing about lifecycle, replacements or compatibility.

## 2. Input and final output

| | Function | Form |
|---|---|---|
| **Input** | `ingest_bom(source_locator)` | One file path (`str`) to a `.csv`, `.tsv`, `.xlsx`, `.xlsm`, `.xls`, `.xlsb` or `.ods`. |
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

**Key field: `selected`.** When `state` is `"resolved"`, Student 3 receives it as `lookup_lifecycle(subject=selected)`. Otherwise it is `None`, and `issues` explains why. Ambiguous lines whose only doubts are the missing manufacturer and/or a part number found in the description, value or product-URL cell can still be looked up by part number alone ([section 5](#5-helpers)).

Student 1 stores Output 1 as `RunResult.ingestion`, and each line with its Output 2 as `PartResult.line` and `PartResult.identity`. A 2,511-row BOM gives one list of 2,511 lines and 2,511 identity outcomes; on the corpus, 168 are resolved and 1,223 more can be looked up by part number alone.

## 3. `ingest_bom` — read the file

**Input:** a path to one file. Only the file name is kept in the output.

| Format | Reading |
|---|---|
| `.csv`, `.tsv` | Delimiter detected (`,` `;` tab `|`). UTF-8/UTF-16; other encodings are read with an `encoding_fallback` issue. |
| `.xlsx`, `.xlsm` | Every worksheet (needs `openpyxl`). |
| `.xls`, `.xlsb`, `.ods` | Every worksheet (needs `python-calamine`). |
| anything else (e.g. PDF) | `unsupported`. |

The file needs one BOM line per row and a header row within the first 15 rows. Any common header wording works (`Manufacturer Part Number`, `Mfr. Part #`, `Qty`, `Ref Mouser`, `LCSC Part #`…). Title rows, blank rows, section rows ("SMT parts") and repeated headers are skipped and reported.

**Output:** `Outcome[list[BomLine]]`.

| Status | `value` | When |
|---|---|---|
| `complete` | lines | Every table has a part-number column. |
| `partial` | lines | Some table has no part-number column; identities will be limited. |
| `failed` | `None` | e.g. `file_not_found`, `file_unreadable`, `empty_file`, `no_bom_lines`. |
| `unsupported` | `None` | `unsupported_format`, `xlsx_reader_missing`, `spreadsheet_reader_missing`, `no_bom_table`. |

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
| `resolved` | the MPN | MPN with an observed manufacturer (or one confirmed by a lookup). Goes to Student 3. | none (maybe `distributor_pn_mismatch`, or `manufacturer_from_lookup` after confirmation) |
| `ambiguous` | `None` | Looks like an MPN, but something is missing or doubtful. `candidates` holds it. If every reason is in the lookup-settles set (`manufacturer_not_observed`, `identifier_from_description`, `identifier_from_url`, `identifier_from_other_column`, `identifier_from_distributor_number`), Student 3 may look it up by MPN alone. | `manufacturer_not_observed`, `identifier_from_description`, `identifier_from_url`, `identifier_from_other_column`, `identifier_from_distributor_number`, `identifier_whitespace_removed`, `identity_mismatch_reported`, `manufacturer_conflict` |
| `unresolved` | `None` | No manufacturer part number can be read. | `value_only`, `description_only`, `eda_symbol_name`, `distributor_only`, `missing_identifier` |
| `unsupported` | `None` | Not a purchased part. | `not_populated`, `board_feature`, `make_part`, `document_row` |

- **`observed`:** the cell text as written (kind `mpn`, `other` or `distributor`).
- **`candidates` / `selected`:** normalised MPN (upper case, spaces removed, suffixes and brackets kept) with a canonical manufacturer name, e.g. `Micrel Inc` → `Microchip`.
- **`explanation`:** the reason in words; `maybe` column roles are listed at the end.
- **`approved_alternates`** (optional, proposed): part numbers the BOM lists as accepted substitutes, from extra columns (`MPN 2` / `Manufacturer 2`, `Alt MPN`) or a cell holding several part numbers. Each is `{"kind": "mpn", "value": <normalised MPN>, "namespace": <canonical paired manufacturer or None>}`. They never change `state` or `selected`, are never returned by `lookup_subject`, and the key is absent when the BOM lists none.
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

### `lookup_subject(identity)` — what Student 3 may look up

**Input:** the `Outcome[IdentityResult]` of one line. **Output:** a `PartIdentity` or `None`.

| Identity | Returns |
|---|---|
| `resolved` | `selected`, e.g. `{"kind": "mpn", "value": "STM32F405RGT6", "namespace": "STMicroelectronics"}` |
| `ambiguous`, every reason in the lookup-settles set (`manufacturer_not_observed`, `identifier_from_description`, `identifier_from_url`, `identifier_from_other_column`, `identifier_from_distributor_number`) | the MPN alone: `{"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": None}` |
| anything else (other doubts, unresolved, unsupported, failed) | `None`: no lookup |

On the corpus this gives 168 + 1,154 lookups (1,154 lines by MPN alone, 490 distinct part numbers).

### `lookup_subjects(identity)` and `settled_by_lookup(identity)` — when one lookup is not enough

**Input:** the same `Outcome[IdentityResult]`. **Output:** an ordered list of `PartIdentity` (one, or two for a candidate with a trailing bracket note) and a bool.

Rule 9A keeps a trailing bracket note in the candidate (`BAT54C(SOT23-3)`), so the exact lookup misses a part whose real ordering code is the base (`BAT54C`). Ask the first subject; when `settled_by_lookup` comes back false (still ambiguous, and still an MPN-alone subject), ask the second. The second is the same MPN without its bracketed notes and never a different part number, so pass it to `confirm_manufacturer` as `subject=` and a record for anything but exactly that value is ignored. A resolved line, or one whose lookup left a `manufacturer_conflict`, has one subject and is settled. `lookup_answered(lookup)` is the other half of the rule: a "no record" answer did reach the source, so the second subject is worth asking, while a rate limit or an outage means the search never ran and is not retried.

### `confirm_manufacturer(identity, lookup, line=None, *, subject=None)` — after an MPN-alone lookup

**Input:** the line's `Outcome[IdentityResult]`, Student 3's lookup result (`Outcome[list[Evidence]]`), and (optional) the `subject` that was looked up — one of `lookup_subjects`, defaulting to `lookup_subject`. **Student 3 must put the manufacturer the distributor reports in each record's `subject.namespace`.**

**Output:** a **new** outcome; the one passed in is unchanged. Only records whose `subject.value` is exactly the subject looked up (after upper case / spaces) count; `LM358DRG4` does not confirm `LM358DR`, and a record for the base never confirms the bracketed candidate unless the base was the subject asked for.

| Lookup result | New identity |
|---|---|
| Exactly one manufacturer named | `resolved` with that manufacturer; issue `manufacturer_from_lookup` (the BOM itself does not state it); the records are added to `evidence` and `evidence_ids` |
| Several manufacturers, exactly one matching a hint | `resolved` with that manufacturer; issue `manufacturer_from_lookup`, naming the hint. A hint is a manufacturer named in the line's manufacturer, description or value cell (when the `BomLine` is passed as the third argument), or the one an MPN prefix rule gives |
| Several manufacturers, otherwise | still `ambiguous`, one candidate per manufacturer; issue `manufacturer_conflict` |
| No usable record, or the lookup `failed` / `unsupported` / `not_attempted` | still `ambiguous`; issue `manufacturer_not_confirmed` |
| Line not eligible (already resolved, or other doubts), or a `subject` the line does not offer | returned unchanged |

```python
subject = lookup_subject(identity)                        # {"kind": "mpn", "value": "GRM155R61H104KE19D", "namespace": None}
lookup = lookup_lifecycle(subject)                        # Student 3: Evidence with subject.namespace = "Murata Electronics"
identity = confirm_manufacturer(identity, lookup)         # resolved, selected namespace "Murata"
```

## 6. How teammates use it

| Student | Uses |
|---|---|
| 1 — integration | Calls `ingest_bom`, then `prepare_identity` per line; asks `lookup_subject` what to send to Student 3; after an MPN-alone lookup calls `confirm_manufacturer`, and asks `lookup_subjects` for the bracket-note fallback while `settled_by_lookup` is false; passes Student 3's mismatches to `apply_identity_mismatches`; stores the outcomes in `RunResult` / `PartResult`. |
| 3 — lifecycle | Looks up every `lookup_subject` result, including MPN-alone subjects (namespace `None`), and puts the reported manufacturer in `Evidence.subject.namespace`; reports `identity_mismatches` back. **Needs Student 3's agreement:** their contract currently says the subject is always resolved. |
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
