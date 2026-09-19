"""Shared helpers for the Student 2 ingestion and identity tests."""
from pathlib import Path

DATA = Path(__file__).with_name("data")
RAW = DATA / "raw"
CORPUS = DATA / "sami_bom.csv"


def issue_codes(outcome):
    return [issue["code"] for issue in outcome["issues"]]


def by_line_id(lines):
    return {line["line_id"]: line for line in lines}


def accepted(field, confidence=0.9):
    return {"field": field, "confidence": confidence, "status": "accepted", "method": "synonym", "reason": "test role"}


def maybe(field, confidence=0.72):
    return {"field": field, "confidence": confidence, "status": "maybe", "method": "content", "reason": "test role"}


def make_line(headers, cells, roles=None, line_id="test.csv#2"):
    line = {
        "line_id": line_id,
        "source_file": "test.csv",
        "source_location": "test.csv row 2",
        "raw_cells": list(cells),
        "headers": list(headers),
    }
    if roles is not None:
        line["column_roles"] = list(roles)
    return line


def evidence_record(evidence_id, kind, value, namespace=None):
    return {
        "evidence_id": evidence_id,
        "subject": {"kind": kind, "value": value, "namespace": namespace},
        "claim": "test claim",
        "source_locator": "https://example.com/test",
        "publisher": None,
        "retrieved_at": "2026-09-16T00:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


def build_workbook(path):
    """Workbook with a cover sheet, a BOM sheet with title/section/repeated-header rows,
    a mechanical sheet with make/buy parts, and an empty sheet."""
    import openpyxl

    workbook = openpyxl.Workbook()
    cover = workbook.active
    cover.title = "Cover"
    cover["A1"] = "Main board BOM"
    cover["A2"] = "Revision B"

    header = ["Item", "Qty", "Manufacturer", "Manufacturer Part Number", "Description", "Supplier", "Supplier Part Number"]
    bom = workbook.create_sheet("BOM")
    for row in [
        ["Main board, rev 3"],
        header,
        ["SMT"],
        [1, 2, "Yageo", "RC0402FR-0710KL", "RES 10K 1% 0402", "Digi-Key", "311-10.0KLRCT-ND"],
        [2, 1, "STMicroelectronics", "STM32F405RGT6", "IC MCU 32BIT 1MB FLASH", "Mouser", "511-STM32F405RGT6"],
        header,
        [3, 1, None, 742792664, "FERRITE BEAD 0603", "Mouser", "710-742792664"],
        [4, 1, "Keystone Electronics", 5015, "TEST POINT SMD", "Digi-Key", "36-5015CT-ND"],
    ]:
        bom.append(row)

    mechanical = workbook.create_sheet("Mechanical")
    for row in [
        ["Part", "Qty", "Description", "Make/Buy"],
        ["front-left-leg", 1, "FDM printed leg", "Make"],
        ["M3x8 screw DIN912", 4, "Socket head cap screw", "Buy"],
    ]:
        mechanical.append(row)

    workbook.create_sheet("Empty")
    workbook.save(path)
