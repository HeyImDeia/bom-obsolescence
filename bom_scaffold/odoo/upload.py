"""Send a run uploaded in the web UI to Odoo, as a BOM carrying its findings.

An upload has no Odoo BOM behind it, so ``send_run`` makes one. Each row's
manufacturer part number is matched to an Odoo product by ``x_mpn`` (the
manufacturer decides when several products share it), a product is created for
a part Odoo does not have yet, and a BOM named after the file lists them.
``push_run`` then writes the findings exactly as for a BOM checked from Odoo.

``odoo.json`` in the run folder records the BOM, the same file the Odoo sync
writes, so sending a run again updates that BOM and creates nothing twice. A
run that came from Odoo already has it and goes back to its own BOM.

Rows without a manufacturer part number are left out and counted: every Odoo
BOM line needs a product, and ``x_mpn`` never holds anything else.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, TypedDict

from ..alternatives.discovery import normalize_manufacturer, normalize_mpn
from ..contracts import PartResult, RunResult
from .bom_source import LineLink
from .client import OdooClient, OdooError
from .schema import missing_fields
from .writeback import PushSummary, push_run

RECORD = "odoo.json"


class SentRun(TypedDict):
    bom_id: int
    bom_name: str
    bom_url: str
    products_created: int
    rows_skipped: int
    pushed: PushSummary


class _Line(TypedDict):
    line_id: str
    mpn: str
    manufacturer: str | None
    description: str
    quantity: float


def send_run(
    client: OdooClient, folder: Path, run_id: str, run: RunResult, filename: str,
    report_html: str | None, *, now: datetime | None = None,
) -> SentRun:
    missing = missing_fields(client)
    if missing:
        raise OdooError("odoo_setup_outdated", f"Odoo is missing {', '.join(missing)}; "
                        "run python -m scripts.odoo_sync --setup first.")
    lines, skipped = _lines(run)
    record = _existing_bom(client, folder)
    created = 0
    if record is None:
        if not lines:
            raise OdooError("odoo_nothing_to_send", "No row has a manufacturer part number, "
                            "so there is nothing to put on an Odoo BOM.")
        links, created = _products(client, lines)
        bom_id, bom_name = _create_bom(client, run_id, filename, links, lines)
        record = {"url": client.url, "database": client.database, "bom_id": bom_id,
                  "bom_name": bom_name, "links": links, "source": "upload"}
        (folder / RECORD).write_text(json.dumps(record, indent=1), encoding="utf-8")
    pushed = push_run(client, run_id, run, record["links"], record["bom_id"], report_html, now=now)
    return SentRun(bom_id=record["bom_id"], bom_name=record["bom_name"],
                   bom_url=bom_url(client.url, record["bom_id"]), products_created=created,
                   rows_skipped=skipped, pushed=pushed)


def sent_to(folder: Path) -> dict[str, Any] | None:
    """The Odoo BOM a run was sent to or came from, for the UI; ``None`` if neither."""
    try:
        record = json.loads((folder / RECORD).read_text(encoding="utf-8"))
        return {"bom_id": record["bom_id"], "bom_name": record["bom_name"],
                "bom_url": bom_url(record["url"], record["bom_id"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def bom_url(base: str, bom_id: int) -> str:
    return f"{base.rstrip('/')}/web#model=mrp.bom&id={bom_id}&view_type=form"


def _existing_bom(client: OdooClient, folder: Path) -> dict[str, Any] | None:
    """The recorded BOM, if it is in this Odoo and still there."""
    try:
        record = json.loads((folder / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (record.get("url"), record.get("database")) != (client.url, client.database):
        return None
    if not client.read("mrp.bom", [record["bom_id"]], ["display_name"]):
        return None
    return record


def _lines(run: RunResult) -> tuple[list[_Line], int]:
    """One line per row with a manufacturer part number; returns them and how many rows had none."""
    lines: list[_Line] = []
    skipped = 0
    for part in run["parts"]:
        identity = part["identity"]["value"] or {}
        chosen = identity.get("selected") or next(
            (c for c in identity.get("observed", []) if c["kind"] == "mpn"), None)
        if not chosen or chosen["kind"] != "mpn":
            skipped += 1
            continue
        lines.append(_Line(line_id=part["line"]["line_id"], mpn=chosen["value"],
                           manufacturer=chosen.get("namespace"),
                           description=_cell(part, "description"),
                           quantity=_quantity(_cell(part, "quantity"))))
    return lines, skipped


def _cell(part: PartResult, field: str) -> str:
    line = part["line"]
    for role, value in zip(line.get("column_roles") or [], line["raw_cells"]):
        if role and role["field"] == field and value:
            return str(value).strip()
    return ""


def _quantity(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        return 1.0
    return value if value > 0 else 1.0


def _products(client: OdooClient, lines: list[_Line]) -> tuple[list[LineLink], int]:
    """Find or create the product for each line; returns the links and how many were created."""
    found: dict[tuple[str, str], tuple[int, int, str]] = {}
    links: list[LineLink] = []
    created = 0
    for number, line in enumerate(lines, start=1):
        key = (normalize_mpn(line["mpn"]), normalize_manufacturer(line["manufacturer"]))
        if key not in found:
            match = _matching_template(client, line)
            if match is None:
                match = client.create("product.template", {
                    "name": line["description"] or line["mpn"], "type": "consu",
                    "x_mpn": line["mpn"], "x_manufacturer": line["manufacturer"] or False,
                })
                created += 1
            variants = client.search_read("product.product", [["product_tmpl_id", "=", match]],
                                          ["display_name"])
            if not variants:
                raise OdooError("odoo_product_missing",
                                f"Odoo has no product variant for {line['mpn']}.")
            found[key] = (match, variants[0]["id"], variants[0]["display_name"] or line["mpn"])
        template_id, product_id, name = found[key]
        links.append(LineLink(row=number, bom_line_id=0, product_id=product_id,
                              product_tmpl_id=template_id, product_name=name,
                              line_id=line["line_id"]))
    return links, created


def _matching_template(client: OdooClient, line: _Line) -> int | None:
    """An existing product with this part number, preferring one from the same manufacturer."""
    mpn = normalize_mpn(line["mpn"])
    rows = [row for row in client.search_read(
        "product.template", [["x_mpn", "=ilike", line["mpn"]]], ["x_mpn", "x_manufacturer"],
        order="id",
    ) if normalize_mpn(row["x_mpn"] or "") == mpn]
    maker = normalize_manufacturer(line["manufacturer"])
    same = [row for row in rows if maker and normalize_manufacturer(row["x_manufacturer"] or None) == maker]
    chosen = (same or rows or [None])[0]
    return chosen["id"] if chosen else None


def _create_bom(
    client: OdooClient, run_id: str, filename: str, links: list[LineLink], lines: list[_Line],
) -> tuple[int, str]:
    board = client.create("product.template", {"name": f"Uploaded BOM: {filename}", "type": "consu"})
    code = f"UPLOAD-{run_id}"
    bom_id = client.create("mrp.bom", {"product_tmpl_id": board, "code": code, "product_qty": 1})
    for link, line in zip(links, lines):
        link["bom_line_id"] = client.create("mrp.bom.line", {
            "bom_id": bom_id, "product_id": link["product_id"], "product_qty": line["quantity"],
        })
    named = client.read("mrp.bom", [bom_id], ["display_name"])
    return bom_id, (named[0]["display_name"] if named and named[0]["display_name"]
                    else f"{code}: Uploaded BOM: {filename}")
