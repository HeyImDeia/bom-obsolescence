"""Check Odoo bills of materials and write the findings back to Odoo.

Run from the repository root, with ODOO_URL, ODOO_DB, ODOO_USER and
ODOO_API_KEY in ~/.bom-obsolescence.env:

    python -m scripts.odoo_sync --setup            # once: add the fields and screens to Odoo
    python -m scripts.odoo_sync --list             # show the BOMs Odoo has
    python -m scripts.odoo_sync --bom 7            # check BOM 7 and write back
    python -m scripts.odoo_sync --bom 7 --full-checks   # also read change notices per line
    python -m scripts.odoo_sync --flagged          # check every BOM someone requested in Odoo

Each check is saved under runs/ like an upload in the web UI. In Odoo, every
component's product gets its lifecycle status, risk and last buy date, and the
BOM gets the report as an attachment plus a note in its chatter.
"""
from __future__ import annotations

import argparse
import functools
import sys
from pathlib import Path

from bom_scaffold.integration import coordinate_bom
from bom_scaffold.odoo.client import OdooClient, OdooError
from bom_scaffold.odoo.schema import ensure_fields
from bom_scaffold.odoo.views import ensure_views
from bom_scaffold.odoo.sync import check_bom
from bom_scaffold.settings import SettingsError, load_environment
from bom_scaffold.ui_server import (
    DEFAULT_RUNS_DIR, RunStore, configure_research, enable_live_sources,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Odoo BOMs for obsolescence and write back.")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--setup", action="store_true",
                        help="add the custom fields and screens to Odoo (run again after updates)")
    action.add_argument("--list", action="store_true", help="list Odoo's bills of materials")
    action.add_argument("--bom", type=int, action="append", metavar="ID",
                        help="check this BOM id (repeat for several)")
    action.add_argument("--flagged", action="store_true",
                        help="check the BOMs marked with Action > Request obsolescence check")
    parser.add_argument("--full-checks", action="store_true",
                        help="read change notices for every BOM line (one DigiKey call per line)")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR,
                        help="folder for saved runs (default: runs/ in the repository)")
    args = parser.parse_args(argv)
    try:
        load_environment()
    except SettingsError as error:
        print(f"Warning: {error}", file=sys.stderr)
    try:
        client = OdooClient.from_environment()
        if args.setup:
            created = ensure_fields(client)
            print(f"Added {len(created)} field(s): {', '.join(created)}" if created
                  else "All custom fields are already in Odoo.")
            for line in ensure_views(client):
                print(f"Screens: {line}")
            return 0
        if args.list:
            for bom in client.search_read("mrp.bom", [], ["display_name", "bom_line_ids"],
                                          order="id"):
                print(f"{bom['id']:>5}  {bom['display_name']}  ({len(bom['bom_line_ids'])} lines)")
            return 0
        enable_live_sources()
        print(configure_research())
        coordinate = (functools.partial(coordinate_bom, full_lines=True)
                      if args.full_checks else coordinate_bom)
        store = RunStore(args.runs_dir)
        bom_ids = args.bom or [row["id"] for row in client.search_read(
            "mrp.bom", [["x_check_obsolescence", "=", True]], ["id"], order="id")]
        if not bom_ids:
            print("No BOM is waiting for a check.")
        for bom_id in bom_ids:
            result = check_bom(client, bom_id, store, coordinate)
            pushed = result["pushed"]
            counts = ", ".join(f"{n} {level}" for level, n in pushed["risk_counts"].items())
            print(f"BOM {bom_id} ({result['bom_name']}): run {result['run_id']} "
                  f"{result['run_status']}; {pushed['products_updated']} products updated ({counts}).")
            for change in pushed["changes"]:
                print(f"  {change['product_name']}: {change['before'] or 'not checked'} -> {change['after']}")
        return 0
    except OdooError as error:
        print(f"Odoo: {error} [{error.code}]", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
