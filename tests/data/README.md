# Student 2 test data

| File | What it is |
|---|---|
| `sami_bom.csv` | The shared 2,511-row corpus, copied unchanged from the `more` folder. Used for whole-corpus checks. |
| `raw/semicolon_value_column.csv` | **Synthetic.** Olimex/KiCad-style export: quoted `;` delimiter, part names in the Value column, DNP, jumper, fiducial and `Val**` placeholder rows. |
| `raw/title_sections_mouser.csv` | **Synthetic.** Mutable Instruments-style sheet: title row above the header, blank row, section rows ("SMT parts"), Mouser numbers only. |
| `raw/multiline_headers_supplier.csv` | **Synthetic.** Ubertooth-style export: quoted headers with line breaks, Supplier vs Manufacturer columns, a quoted MPN containing a comma, and one unquoted comma that shifts a row. |
| `raw/board.xls`, `raw/board.xlsb`, `raw/board.ods` | The workbook from `tests/support.py:build_workbook()`, saved by Excel 16 in each format, so `.xls`/`.xlsb`/`.ods` reading is tested on real files. |
| `raw/jlcpcb_comment_lcsc.csv` | **Synthetic.** JLCPCB assembly layout (`Comment, Designator, Footprint, LCSC Part #`), a gap the D1_D2 summary lists. |

The synthetic files copy layouts described in `D1_D2_BOM_ingest_summary.md` and `bom_pipeline.py`; the original 46 source files were not available. The `GRM1555C1HR50CZ01D` / `81-GRM36C0R5C50` pair is the real case the pipeline documents. Other part numbers are real parts chosen to exercise the rules, not rows copied from a real BOM.

The workbook test builds its `.xlsx` at run time with openpyxl, so no binary files are stored.
