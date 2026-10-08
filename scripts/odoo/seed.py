"""Load a demo BOM into a development Odoo so the sync has something to check.

    python -m scripts.odoo.seed

Adds the custom fields, five components with their manufacturer part numbers
(the parts of the shared sample run "pcn-candidate-bom.csv": two obsolete, three
active) and one BOM, "OBS-DEMO". Running it again changes nothing. Point it
only at a development database: it creates products.
"""
from __future__ import annotations

import sys

from bom_scaffold.odoo.client import OdooClient, OdooError
from bom_scaffold.odoo.schema import ensure_fields

BOM_CODE = "OBS-DEMO"
COMPONENTS = [
    ("LED bar graph driver", "LM3914N-1/NOPB", "Texas Instruments", 1),
    ("5 V linear regulator", "MC7805CT", "onsemi", 1),
    ("Audio power amplifier", "LM386N-1/NOPB", "Texas Instruments", 1),
    ("555 timer", "NE555P", "Texas Instruments", 2),
    ("Dual JFET op amp", "TL072CDR", "Texas Instruments", 1),
]


def main() -> int:
    try:
        client = OdooClient.from_environment()
        ensure_fields(client)
        existing = client.search_read("mrp.bom", [["code", "=", BOM_CODE]], ["id"])
        if existing:
            print(f"BOM {BOM_CODE} is already there (id {existing[0]['id']}).")
            return 0
        lines = []
        for name, mpn, manufacturer, quantity in COMPONENTS:
            template = client.create("product.template", {
                "name": name, "type": "consu", "x_mpn": mpn, "x_manufacturer": manufacturer,
            })
            variant = client.search_read("product.product", [["product_tmpl_id", "=", template]], ["id"])
            lines.append([0, 0, {"product_id": variant[0]["id"], "product_qty": quantity}])
        board = client.create("product.template", {"name": "Obsolescence demo board", "type": "consu"})
        bom = client.create("mrp.bom", {
            "product_tmpl_id": board, "code": BOM_CODE, "product_qty": 1, "bom_line_ids": lines,
        })
        print(f"Created BOM {BOM_CODE} (id {bom}). Check it with: python -m scripts.odoo_sync --bom {bom}")
        return 0
    except OdooError as error:
        print(f"Odoo: {error} [{error.code}]", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
