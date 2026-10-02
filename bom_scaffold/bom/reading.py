"""Workstream 2: read a BOM file into traceable BomLines.

Structure detection is ported from more/bom_pipeline.py section 2 and changed so
nothing is lost silently: every worksheet is read, raw cells are kept exactly,
and every skipped row is reported with its location.
"""
from __future__ import annotations

import codecs
import csv
import io
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Sequence

from .column_mapping import SYNONYM_INDEX, map_columns, normalize_header
from ..contracts import BomLine, ColumnRole, Issue, Outcome

TEXT_DELIMITERS: dict[str, str | None] = {".csv": None, ".tsv": "\t"}
WORKBOOK_EXTENSIONS = (".xlsx", ".xlsm")           # read with openpyxl
CALAMINE_EXTENSIONS = (".xls", ".xlsb", ".ods")    # read with python-calamine
SPREADSHEET_EXTENSIONS = WORKBOOK_EXTENSIONS + CALAMINE_EXTENSIONS
SNIFF_DELIMITERS = (",", ";", "\t", "|")
HEADER_SCAN_ROWS = 15
# A table is a BOM when at least one of these fields has a role.
BOM_FIELDS = {"part_identifier", "distributor_pn", "quantity"}


def make_issue(kind: str, code: str, message: str, scope: str,
               source_location: str | None = None) -> Issue:
    issue: Issue = {"kind": kind, "code": code, "message": message, "scope": scope}
    if source_location is not None:
        issue["source_location"] = source_location
    return issue


class _ReadFailure(Exception):
    def __init__(self, status: str, issue: Issue):
        super().__init__(issue["message"])
        self.status = status
        self.issue = issue


@dataclass
class _Table:
    sheet: str | None
    rows: list[list[str | None]]


@dataclass
class _Sheet:
    name: str | None
    headers: list[str | None]
    roles: list[ColumnRole | None]
    rows: list[tuple[int, list[str | None]]]
    missing_part_identifier: bool


# -- small cell helpers ---------------------------------------------------------

def _text(value: object) -> str:
    return "" if value is None else str(value)


def _filled(value: object) -> bool:
    return bool(_text(value).strip())


def _is_blank(row: Sequence[object]) -> bool:
    return not any(_filled(c) for c in row)


def _last_filled(row: Sequence[object]) -> int:
    """Number of columns up to and including the last non-empty cell."""
    return max((i + 1 for i, c in enumerate(row) if _filled(c)), default=0)


def _pad(row: Sequence[str | None], width: int) -> list[str | None]:
    return list(row) + [None] * (width - len(row))


def _is_number(value: str) -> bool:
    return bool(re.fullmatch(r"[-+]?\d[\d,]*\.?\d*\s*%?", value.strip()))


def _preview(row: Sequence[object], limit: int = 120) -> str:
    text = " | ".join(_text(c).strip() for c in row if _filled(c))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _column_label(index: int, is_workbook: bool) -> str:
    if not is_workbook:
        return str(index + 1)
    label, n = "", index + 1
    while n:
        n, remainder = divmod(n - 1, 26)
        label = chr(65 + remainder) + label
    return label


def _where(file_label: str, sheet: str | None) -> str:
    return file_label if sheet is None else f'{file_label} sheet "{sheet}"'


# -- structure detection (pipeline section 2) -----------------------------------

def sniff_delimiter(text: str) -> str:
    """Pick the delimiter giving the most consistent column count.

    csv.Sniffer guesses wrong on quoted semicolon files (all ten Olimex
    A64/ESP32 exports), so candidates are scored directly instead.
    """
    sample = "\n".join(text.splitlines()[:40])
    best, best_score = ",", -1.0
    for delimiter in SNIFF_DELIMITERS:
        try:
            rows = [r for r in csv.reader(io.StringIO(sample), delimiter=delimiter) if r]
        except csv.Error:
            continue
        if len(rows) < 2:
            continue
        modal, count = Counter(len(r) for r in rows).most_common(1)[0]
        if modal < 2:
            continue
        score = (count / len(rows)) * min(modal, 12)
        if score > best_score:
            best, best_score = delimiter, score
    return best


def find_header_row(rows: Sequence[Sequence[object]]) -> int:
    """Return the index of the row that is actually the header.

    Mutable Instruments workbooks put a title ('Blades, v4.0a') above the
    header; assuming row 1 silently shifts every field.
    """
    widths = Counter(_last_filled(r) for r in rows[:50] if not _is_blank(r))
    width = widths.most_common(1)[0][0] if widths else 0
    best_index, best_score = 0, float("-inf")
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        filled = [_text(c).strip() for c in row if _filled(c)]
        if len(filled) < 2:
            continue
        score = 3.0 * sum(1 for c in filled if normalize_header(c) in SYNONYM_INDEX)
        score += 1.0 * sum(1 for c in filled if not _is_number(c) and len(c) <= 30)
        score -= 2.0 * sum(1 for c in filled if _is_number(c))
        if width:
            score += 2.0 * (len(filled) / width)
        score -= 0.1 * index
        if score > best_score:
            best_index, best_score = index, score
    return best_index


def _is_section_row(cells: Sequence[object], header_width: int) -> bool:
    """A section title ('SMT parts') is one filled cell in a table of 3+ columns."""
    return header_width >= 3 and sum(1 for c in cells if _filled(c)) == 1


def _is_repeated_header(cells: Sequence[object], header: Sequence[object]) -> bool:
    named = matches = 0
    for index, name in enumerate(header):
        normalized = normalize_header(name)
        if not normalized:
            continue
        named += 1
        if index < len(cells) and normalize_header(cells[index]) == normalized:
            matches += 1
    return named >= 2 and matches >= max(2, (named + 1) // 2)


# -- file readers ---------------------------------------------------------------

def _decode(data: bytes, file_label: str, issues: list[Issue]) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    encoding = "cp1252"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding, text = "latin-1", data.decode("latin-1")
    issues.append(make_issue(
        "uncertainty", "encoding_fallback",
        f'"{file_label}" is not valid UTF-8 and was read as {encoding}; check symbols such as µ, Ω and ± against the original.',
        "ingest_bom:file", file_label))
    return text


def _read_text(path: str, file_label: str, delimiter: str | None,
               issues: list[Issue]) -> list[list[str | None]]:
    scope = "ingest_bom:file"
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise _ReadFailure("failed", make_issue(
            "input", "file_unreadable", f'"{file_label}" could not be read: {exc.strerror or exc}.',
            scope, file_label)) from None
    text = _decode(data, file_label, issues)
    if "\x00" in text:
        raise _ReadFailure("failed", make_issue(
            "input", "binary_content",
            f'"{file_label}" contains binary data; it may be a workbook or another format saved with a text extension.',
            scope, file_label))
    if not text.strip():
        raise _ReadFailure("failed", make_issue("input", "empty_file", f'"{file_label}" is empty.', scope, file_label))
    try:
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter or sniff_delimiter(text)))
    except csv.Error as exc:
        raise _ReadFailure("failed", make_issue(
            "input", "malformed_text_table", f'"{file_label}" could not be parsed as a delimited table: {exc}.',
            scope, file_label)) from None


def _cell_text(value: object) -> str | None:
    """Workbook cell -> text as displayed. Integral numbers lose their '.0'; empty cells are None."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return str(value)


def _read_workbook(path: str, file_label: str) -> list[_Table]:
    scope = "ingest_bom:file"
    try:
        import openpyxl
    except ImportError:
        raise _ReadFailure("unsupported", make_issue(
            "operational", "xlsx_reader_missing",
            f'"{file_label}" is a workbook; reading workbooks needs the openpyxl package, which is not installed (pip install -r requirements.txt).',
            scope, file_label)) from None
    try:
        # data_only: read the values Excel last calculated, not formula text.
        workbook = openpyxl.load_workbook(path, data_only=True)
    except Exception as exc:  # damaged files raise zipfile, KeyError, InvalidFileException and more
        raise _ReadFailure("failed", make_issue(
            "input", "file_unreadable",
            f'"{file_label}" could not be opened as a workbook ({type(exc).__name__}: {exc}).',
            scope, file_label)) from None
    try:
        return [
            _Table(sheet.title, [[_cell_text(v) for v in row]
                                 for row in sheet.iter_rows(min_row=1, min_col=1, values_only=True)])
            for sheet in workbook.worksheets
        ]
    finally:
        workbook.close()


def _read_calamine(path: str, file_label: str, issues: list[Issue]) -> list[_Table]:
    """.xls, .xlsb and .ods through python-calamine, one table per sheet."""
    scope = "ingest_bom:file"
    try:
        import python_calamine
    except ImportError:
        raise _ReadFailure("unsupported", make_issue(
            "operational", "spreadsheet_reader_missing",
            f'"{file_label}" needs the python-calamine package, which is not installed (pip install -r requirements.txt).',
            scope, file_label)) from None
    try:
        workbook = python_calamine.CalamineWorkbook.from_path(path)
        names = list(workbook.sheet_names)
    except Exception as exc:  # calamine raises its own errors for damaged or password-protected files
        raise _ReadFailure("failed", make_issue(
            "input", "file_unreadable",
            f'"{file_label}" could not be opened as a spreadsheet ({type(exc).__name__}: {exc}).',
            scope, file_label)) from None
    tables = []
    for name in names:
        try:
            # skip_empty_area=False keeps rows and columns counted from A1, so locations stay true.
            rows = workbook.get_sheet_by_name(name).to_python(skip_empty_area=False)
        except Exception as exc:  # e.g. a chart sheet with no cells
            where = _where(file_label, name)
            issues.append(make_issue("input", "sheet_unreadable",
                                     f"{where} could not be read and was skipped ({type(exc).__name__}: {exc}).",
                                     "ingest_bom:sheet", where))
            continue
        tables.append(_Table(name, [[_cell_text(v) for v in row] for row in rows]))
    return tables


# -- table -> sheet -------------------------------------------------------------

def _read_sheet(table: _Table, file_label: str, is_workbook: bool, issues: list[Issue]) -> _Sheet | None:
    where = _where(file_label, table.sheet)
    scope = "ingest_bom:sheet" if is_workbook else "ingest_bom:file"
    rows = table.rows
    if all(_is_blank(r) for r in rows):
        if is_workbook:
            issues.append(make_issue("input", "empty_sheet", f"{where} is empty and was skipped.", scope, where))
        return None

    header_index = find_header_row(rows)
    header_cells = list(rows[header_index])
    header_width = _last_filled(header_cells)
    data = [(i + 1, list(r)) for i, r in enumerate(rows) if i > header_index]
    width = max([len(header_cells), *(len(r) for _, r in data)])
    headers = _pad(header_cells, width)

    for i in range(header_index):
        if not _is_blank(rows[i]):
            issues.append(make_issue(
                "input", "row_above_header",
                f"{where} row {i + 1} is above the detected header (row {header_index + 1}) and was not read as a BOM line: {_preview(rows[i])}",
                scope, f"{where} row {i + 1}"))

    kept: list[tuple[int, list[str | None]]] = []
    for row_number, cells in data:
        location = f"{where} row {row_number}"
        if _is_blank(cells):
            continue
        if _is_repeated_header(cells, header_cells):
            issues.append(make_issue("input", "repeated_header_row",
                                     f"{location} repeats the header and was not read as a BOM line.", scope, location))
            continue
        if _is_section_row(cells, header_width):
            issues.append(make_issue(
                "input", "section_row",
                f"{location} has one filled cell in a {header_width}-column table (a section title such as 'SMT parts') and was not read as a BOM line: {_preview(cells)}",
                scope, location))
            continue
        if any(_filled(c) for c in cells[header_width:]):
            issues.append(make_issue(
                "uncertainty", "cells_beyond_header",
                f"{location} has values in columns with no header; a delimiter inside an unquoted value may have split a cell and shifted the cells after it.",
                scope, location))
        kept.append((row_number, _pad(cells, width)))

    mapping = map_columns(headers, [cells for _, cells in kept])
    roles = mapping.roles
    if not {role["field"] for role in roles if role} & BOM_FIELDS:
        issues.append(make_issue(
            "unsupported", "not_a_bom_table",
            f"{where} has no column that looks like a part number, distributor number or quantity, so it was skipped (header row {header_index + 1}: {_preview(header_cells)}).",
            scope, where))
        return None

    for note in mapping.notes:
        issues.append(make_issue("uncertainty", "column_mapping_note", f"{where}: {note}", scope, where))
    for index, role in enumerate(roles):
        if role and role["status"] == "maybe":
            issues.append(make_issue(
                "uncertainty", "column_role_maybe",
                f'{where} column {_column_label(index, is_workbook)} "{_text(headers[index]).strip()}" may be {role["field"]} '
                f'({role["confidence"]:.2f}, {role["method"]}: {role["reason"]}); maybe roles are explained but not used for identities.',
                scope, where))
    accepted = {role["field"] for role in roles if role and role["status"] == "accepted"}
    missing_part_identifier = "part_identifier" not in accepted
    if missing_part_identifier:
        issues.append(make_issue(
            "input", "no_part_identifier_column",
            f"{where} has no column accepted as a manufacturer part number (confidence 0.80 or more), so identities for its lines are limited.",
            scope, where))
    if "quantity" not in accepted:
        issues.append(make_issue("input", "no_quantity_column", f"{where} has no column accepted as quantity.", scope, where))
    if not kept:
        issues.append(make_issue("input", "no_data_rows", f"{where} has a header but no BOM lines.", scope, where))
    return _Sheet(table.sheet, headers, roles, kept, missing_part_identifier)


def _accepted_column(roles: Sequence[ColumnRole | None], fld: str) -> int | None:
    return next((i for i, r in enumerate(roles) if r and r["status"] == "accepted" and r["field"] == fld), None)


def _without_value(status: str, issues: list[Issue]) -> Outcome[list[BomLine]]:
    return {"status": status, "value": None, "issues": issues, "evidence": []}


# -- entry point ----------------------------------------------------------------

def read_bom_file(source_locator: str) -> Outcome[list[BomLine]]:
    """Read a .csv, .tsv, .xlsx, .xlsm, .xls, .xlsb or .ods BOM; see docs/bom-ingestion-notes.md."""
    file_label = os.path.basename(str(source_locator).rstrip("/\\")) or str(source_locator)
    extension = os.path.splitext(file_label)[1].lower()
    file_scope = "ingest_bom:file"
    if extension not in TEXT_DELIMITERS and extension not in SPREADSHEET_EXTENSIONS:
        supported = ", ".join([*TEXT_DELIMITERS, *SPREADSHEET_EXTENSIONS])
        return _without_value("unsupported", [make_issue(
            "unsupported", "unsupported_format",
            f'"{file_label}" has extension "{extension or "(none)"}"; supported BOM formats are {supported}.',
            file_scope, file_label)])
    if not os.path.isfile(source_locator):
        return _without_value("failed", [make_issue(
            "input", "file_not_found", f'No file named "{file_label}" was found at the submitted location.',
            file_scope, file_label)])

    issues: list[Issue] = []
    is_workbook = extension in SPREADSHEET_EXTENSIONS
    try:
        if extension in WORKBOOK_EXTENSIONS:
            tables = _read_workbook(source_locator, file_label)
        elif extension in CALAMINE_EXTENSIONS:
            tables = _read_calamine(source_locator, file_label, issues)
        else:
            tables = [_Table(None, _read_text(source_locator, file_label, TEXT_DELIMITERS[extension], issues))]
    except _ReadFailure as failure:
        return _without_value(failure.status, [*issues, failure.issue])

    if all(_is_blank(r) for table in tables for r in table.rows):
        return _without_value("failed", [*issues, make_issue(
            "input", "empty_file", f'"{file_label}" has no filled cells.', file_scope, file_label)])

    sheets = [s for s in (_read_sheet(t, file_label, is_workbook, issues) for t in tables) if s is not None]
    if not sheets:
        return _without_value("unsupported", [*issues, make_issue(
            "unsupported", "no_bom_table", f'"{file_label}" contains no table that looks like a BOM.',
            file_scope, file_label)])
    if not any(sheet.rows for sheet in sheets):
        return _without_value("failed", [*issues, make_issue(
            "input", "no_bom_lines", f'"{file_label}" has BOM headers but no BOM lines.', file_scope, file_label)])

    # Keep the file's own line IDs only when every line has one and none repeat.
    explicit: list[str | None] = []
    for sheet in sheets:
        id_column = _accepted_column(sheet.roles, "line_id")
        for _, cells in sheet.rows:
            value = _text(cells[id_column]).strip() if id_column is not None else ""
            explicit.append(value or None)
    use_explicit = all(explicit) and len(set(explicit)) == len(explicit)
    if any(explicit) and not use_explicit:
        issues.append(make_issue(
            "input", "line_id_column_not_usable",
            f'"{file_label}" has a line ID column, but some IDs are blank or repeated, so file#row IDs were generated instead.',
            file_scope, file_label))

    lines: list[BomLine] = []
    position = 0
    for sheet in sheets:
        where = _where(file_label, sheet.name)
        origin_column = _accepted_column(sheet.roles, "source_file")
        for row_number, cells in sheet.rows:
            if use_explicit:
                line_id = explicit[position]
            elif sheet.name is None:
                line_id = f"{file_label}#{row_number}"
            else:
                line_id = f"{file_label}#{sheet.name}!{row_number}"
            position += 1
            location = f"{where} row {row_number}"
            origin = _text(cells[origin_column]).strip() if origin_column is not None else ""
            if origin:
                location += f'; aggregated row citing original file "{origin}" (original sheet/row unknown)'
            lines.append({
                "line_id": line_id,
                "source_file": file_label,
                "source_location": location,
                "raw_cells": list(cells),
                "headers": list(sheet.headers),
                "column_roles": [dict(role) if role else None for role in sheet.roles],
            })

    status = "partial" if any(sheet.missing_part_identifier for sheet in sheets) else "complete"
    return {"status": status, "value": lines, "issues": issues, "evidence": []}


def declared_fields(line: BomLine) -> dict[str, str | None]:
    """Raw cell text for each field with an accepted column role.

    A field is absent when no column is accepted for it, and None when its
    column exists but the cell is empty. Nothing is parsed or normalised, and
    maybe roles are left out. Lines without column_roles give {}.
    """
    roles = line.get("column_roles") if isinstance(line, dict) else None
    cells = line.get("raw_cells") if isinstance(line, dict) else None
    if not isinstance(roles, list) or not isinstance(cells, list):
        return {}
    fields: dict[str, str | None] = {}
    for index, role in enumerate(roles):
        if (isinstance(role, dict) and role.get("status") == "accepted" and isinstance(role.get("field"), str)
                and role["field"] not in fields and index < len(cells)):
            cell = cells[index]
            fields[role["field"]] = cell if isinstance(cell, str) and cell.strip() else None
    return fields
