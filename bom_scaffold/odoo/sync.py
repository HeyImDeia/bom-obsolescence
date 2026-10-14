"""Check one Odoo BOM end to end: export, investigate, save, write back.

The run goes through the same ``RunStore`` and ``JobRunner`` as an upload in
the web UI, so it is saved under ``runs/`` and shows up in the UI's history.
``odoo.json`` next to it records which Odoo BOM and lines the rows came from.
``recheck_all`` does the same for every active BOM, for a scheduled re-check.
"""
from __future__ import annotations

import json
from typing import TypedDict

from ..ui_server import Coordinate, JobRunner, RunStore
from .bom_source import export_bom
from .client import OdooClient, OdooError
from .schema import missing_fields
from .writeback import PushSummary, push_run


class BomFailure(TypedDict):
    bom_id: int
    bom_name: str
    error: OdooError


class Recheck(TypedDict):
    checked: list["BomCheck"]
    failed: list[BomFailure]


class BomCheck(TypedDict):
    bom_id: int
    bom_name: str
    run_id: str
    run_status: str | None
    pushed: PushSummary


def check_bom(
    client: OdooClient, bom_id: int, store: RunStore, coordinate: Coordinate,
    *, requirements: list[str] | None = None, notes: str = "",
) -> BomCheck:
    missing = missing_fields(client)
    if missing:  # caught before the investigation, not when writing back after it
        raise OdooError("odoo_setup_outdated", f"Odoo is missing {', '.join(missing)}; "
                        "run python -m scripts.odoo_sync --setup first.")
    exported = export_bom(client, bom_id)
    run_id = store.create(exported["filename"], exported["content"], requirements or [],
                          notes or f"From Odoo BOM {bom_id}: {exported['bom_name']}")
    (store.root / run_id / "odoo.json").write_text(json.dumps({
        "url": client.url, "database": client.database, "bom_id": bom_id,
        "bom_name": exported["bom_name"], "links": exported["links"],
    }, indent=1), encoding="utf-8")
    runner = JobRunner(store, coordinate)
    try:
        runner.run_now(run_id)
    finally:
        runner.close()
    status = store.status(run_id) or {}
    run = store.result(run_id)
    if status.get("state") != "complete" or run is None:
        raise OdooError("odoo_run_failed", status.get("error") or f"Run {run_id} did not complete.")
    pushed = push_run(client, run_id, run, exported["links"], bom_id, store.report(run_id))
    return BomCheck(bom_id=bom_id, bom_name=exported["bom_name"], run_id=run_id,
                    run_status=run.get("status"), pushed=pushed)


def recheck_all(client: OdooClient, store: RunStore, coordinate: Coordinate) -> Recheck:
    """Check every active BOM that has lines; one failing BOM does not stop the rest.

    Odoo leaves archived BOMs out of searches by default.
    """
    boms = client.search_read("mrp.bom", [["bom_line_ids", "!=", False]],
                              ["display_name"], order="id")
    checked: list[BomCheck] = []
    failed: list[BomFailure] = []
    for bom in boms:
        try:
            checked.append(check_bom(client, bom["id"], store, coordinate))
        except OdooError as error:
            failed.append(BomFailure(bom_id=bom["id"], bom_name=bom["display_name"], error=error))
    return Recheck(checked=checked, failed=failed)
