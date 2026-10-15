"""Turn an Odoo bill of materials into the CSV the ingestion step already reads.

``coordinate_bom`` takes a file, so an Odoo BOM is written out as a plain CSV
with headers the column mapper recognises by alias. Ingestion, identity and
everything after it then run unchanged. ``LineLink`` remembers which CSV row
came from which Odoo BOM line and product, so results can be written back.

The part number column is filled only from ``x_mpn``. The internal reference
(``default_code``) is often a company code, and reading it as a manufacturer
part number would look up the wrong component.
"""
from __future__ import annotations

import csv
import io
import re
from typing import NotRequired, TypedDict

from .client import OdooClient, OdooError

HEADERS = ["Manufacturer", "Manufacturer Part Number", "Description", "Qty", "Unit"]


class LineLink(TypedDict):
    row: int  # spreadsheet row number, 2 for the first line under the header
    bom_line_id: int
    product_id: int
    product_tmpl_id: int
    product_name: str
    # An upload's rows can sit on several worksheets, so its links name the
    # ingested line itself; the row number then only orders them.
    line_id: NotRequired[str]


class ExportedBom(TypedDict):
    bom_id: int
    bom_name: str
    filename: str
    content: bytes
    links: list[LineLink]


def export_bom(client: OdooClient, bom_id: int) -> ExportedBom:
    boms = client.read("mrp.bom", [bom_id], ["display_name", "bom_line_ids"])
    if not boms:
        raise OdooError("odoo_bom_missing", f"Odoo has no bill of materials with id {bom_id}.")
    bom = boms[0]
    unit = _unit_field(client)
    lines = client.read("mrp.bom.line", bom["bom_line_ids"], ["product_id", "product_qty", unit])
    product_ids = sorted({line["product_id"][0] for line in lines})
    products = {row["id"]: row for row in client.read(
        "product.product", product_ids, ["display_name", "product_tmpl_id"],
    )}
    template_ids = sorted({row["product_tmpl_id"][0] for row in products.values()})
    templates = {row["id"]: row for row in client.read(
        "product.template", template_ids, ["x_mpn", "x_manufacturer"],
    )}

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADERS)
    links: list[LineLink] = []
    for row, line in enumerate(lines, start=2):
        product = products[line["product_id"][0]]
        template = templates[product["product_tmpl_id"][0]]
        writer.writerow([
            template.get("x_manufacturer") or "",
            template.get("x_mpn") or "",
            product["display_name"],
            _quantity(line["product_qty"]),
            line[unit][1] if line.get(unit) else "",
        ])
        links.append(LineLink(
            row=row, bom_line_id=line["id"], product_id=product["id"],
            product_tmpl_id=template["id"], product_name=product["display_name"],
        ))
    return ExportedBom(
        bom_id=bom_id, bom_name=bom["display_name"],
        filename=f"odoo-bom-{bom_id}-{_slug(bom['display_name'])}.csv",
        content=buffer.getvalue().encode("utf-8"), links=links,
    )


def _unit_field(client: OdooClient) -> str:
    """Odoo 20 renamed the BOM line's unit field from ``product_uom_id`` to ``uom_id``."""
    fields = client.call("mrp.bom.line", "fields_get", attributes=["type"])
    return "uom_id" if "uom_id" in fields else "product_uom_id"


def _quantity(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()[:40] or "bom"
