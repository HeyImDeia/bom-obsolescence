"""Check Odoo bills of materials and write the findings back to Odoo.

Run from the repository root, with ODOO_URL, ODOO_DB, ODOO_USER and
ODOO_API_KEY in ~/.bom-obsolescence.env:

    python -m scripts.odoo_sync --setup            # once: add the fields and screens to Odoo
    python -m scripts.odoo_sync --list             # show the BOMs Odoo has
    python -m scripts.odoo_sync --bom 7            # check BOM 7 and write back
    python -m scripts.odoo_sync --bom 7 --full-checks   # also read change notices per line
    python -m scripts.odoo_sync --flagged          # check every BOM someone requested in Odoo
    python -m scripts.odoo_sync --all-active       # re-check every active BOM (for a schedule)

Each check is saved under runs/ like an upload in the web UI. In Odoo, every
component's product gets its lifecycle status, risk and last buy date, and the
BOM gets the report as an attachment plus a note in its chatter.

``--all-active`` does nothing until ODOO_SCHEDULED_RECHECK=true. It keeps going when one BOM fails and exits with 1 at the end,
so a scheduled run shows the failure in its log. scripts/odoo/SCHEDULE.md
explains how to run it weekly.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from pathlib import Path

from bom_scaffold.integration import coordinate_bom
from bom_scaffold.odoo.client import OdooClient, OdooError
from bom_scaffold.odoo.schema import ensure_fields
from bom_scaffold.odoo.views import ensure_views
from bom_scaffold.odoo.sync import BomCheck, check_bom, recheck_all
from bom_scaffold.odoo.writeback import got_worse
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
    action.add_argument("--all-active", action="store_true",
                        help="re-check every active BOM (what the weekly schedule runs)")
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
        if args.all_active and not scheduled_recheck_on():
            print("Scheduled re-check is off. Set ODOO_SCHEDULED_RECHECK=true in "
                  "~/.bom-obsolescence.env to turn it on.")
            return 0
        enable_live_sources()
        print(configure_research())
        coordinate = (functools.partial(coordinate_bom, full_lines=True)
                      if args.full_checks else coordinate_bom)
        store = RunStore(args.runs_dir)
        if args.all_active:
            recheck = recheck_all(client, store, coordinate)
            worse = sum(_print_check(result) for result in recheck["checked"])
            for failure in recheck["failed"]:
                error = failure["error"]
                print(f"BOM {failure['bom_id']} ({failure['bom_name']}): FAILED: "
                      f"{error} [{error.code}]", file=sys.stderr)
            print(f"Checked {len(recheck['checked'])} BOM(s), {len(recheck['failed'])} failed, "
                  f"{worse} part(s) got worse.")
            return 1 if recheck["failed"] else 0
        bom_ids = args.bom or [row["id"] for row in client.search_read(
            "mrp.bom", [["x_check_obsolescence", "=", True]], ["id"], order="id")]
        if not bom_ids:
            print("No BOM is waiting for a check.")
        for bom_id in bom_ids:
            _print_check(check_bom(client, bom_id, store, coordinate))
        return 0
    except OdooError as error:
        print(f"Odoo: {error} [{error.code}]", file=sys.stderr)
        return 1


def scheduled_recheck_on() -> bool:
    """Off (false) unless ODOO_SCHEDULED_RECHECK says true, including when there is no .env."""
    value = os.environ.get("ODOO_SCHEDULED_RECHECK", "false")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _print_check(result: BomCheck) -> int:
    """Print one BOM's outcome; returns how many of its parts got worse."""
    pushed = result["pushed"]
    counts = ", ".join(f"{n} {level}" for level, n in pushed["risk_counts"].items())
    print(f"BOM {result['bom_id']} ({result['bom_name']}): run {result['run_id']} "
          f"{result['run_status']}; {pushed['products_updated']} products updated ({counts}).")
    worse = 0
    for change in pushed["changes"]:
        flag = ""
        if got_worse(change):
            worse += 1
            flag = "  [WORSE]"
        print(f"  {change['product_name']}: {change['before'] or 'not checked'} -> {change['after']}{flag}")
    return worse


if __name__ == "__main__":
    sys.exit(main())
