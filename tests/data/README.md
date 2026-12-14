# Test Data

| File | Description |
|---|---|
| `sample_bom_corpus.csv` | Aggregated 2,511-row corpus of open-source hardware BOMs used for whole-corpus ingestion tests. |
| `raw/semicolon_value_column.csv` | Synthetic semicolon-delimited KiCad/Olimex-style export with part names in `Value`, DNP rows, fiducials, and placeholders. |
| `raw/title_sections_mouser.csv` | Synthetic sheet with title rows, section headers, and Mouser distributor numbers only. |
| `raw/multiline_headers_supplier.csv` | Synthetic CSV with multiline quoted headers, Supplier vs. Manufacturer columns, quoted commas, and a shifted row. |
| `raw/board.xls`, `raw/board.xlsb`, `raw/board.ods` | Legacy Excel and OpenDocument workbooks generated from `tests/support.py:build_workbook()` to test binary spreadsheet readers. |
| `raw/jlcpcb_comment_lcsc.csv` | Synthetic JLCPCB assembly export (`Comment`, `Designator`, `Footprint`, `LCSC Part #`). |

Synthetic `.xlsx` fixtures are generated at test time with `openpyxl`.
