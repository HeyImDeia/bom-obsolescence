"""Check one Odoo BOM end to end: export, investigate, save, write back.

The run goes through the same ``RunStore`` and ``JobRunner`` as an upload in
the web UI, so it is saved under ``runs/`` and shows up in the UI's history.
``odoo.json`` next to it records which Odoo BOM and lines the rows came from.
"""
from __future__ import annotations

import json
from typing import TypedDict

from ..ui_server import Coordinate, JobRunner, RunStore
from .bom_source import export_bom
from .client import OdooClient, OdooError
from .writeback import PushSummary, push_run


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
