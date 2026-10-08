"""Write one finished run back onto the Odoo products and BOM it came from.

Each product template gets the lifecycle finding of its BOM row. The BOM gets
the HTML report and ``run.json`` as attachments and one chatter note. Pushing
the same run again rewrites the same fields and finds the attachments already
there, so it creates nothing twice.

A row whose identity is not resolved, or that has no lifecycle finding, is
written as ``Unknown`` with the reason, never as Low.
"""
from __future__ import annotations

import base64
import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any, TypedDict

from ..contracts import PartResult, RunResult
from .bom_source import LineLink
from .client import OdooClient

RISK_ORDER = {"Low": 0, "Unknown": 1, "Medium": 2, "High": 3}


class RiskChange(TypedDict):
    product_tmpl_id: int
    product_name: str
    before: str | None
    after: str


class PushSummary(TypedDict):
    products_updated: int
    risk_counts: dict[str, int]
    changes: list[RiskChange]
    attachments_created: int


def finding(part: PartResult) -> dict[str, Any]:
    """The Odoo field values for one BOM row's result (``False`` clears a field)."""
    identity = part["identity"]["value"]
    lifecycle = part["lifecycle"]["value"]
    if identity and identity["state"] == "resolved" and lifecycle:
        return {
            "x_obsolescence_risk": lifecycle["risk_level"],
            "x_lifecycle_label": lifecycle["lifecycle_label"] or False,
            "x_risk_summary": lifecycle["risk_summary"],
            "x_last_buy_date": lifecycle.get("last_buy_date") or False,
        }
    issues = part["lifecycle"]["issues"] or part["identity"]["issues"]
    reason = issues[0]["message"] if issues else "No lifecycle finding was produced."
    return {
        "x_obsolescence_risk": "Unknown",
        "x_lifecycle_label": False,
        "x_risk_summary": f"Not assessed: {reason}",
        "x_last_buy_date": False,
    }


def push_run(
    client: OdooClient, run_id: str, run: RunResult, links: list[LineLink], bom_id: int,
    report_html: str | None, *, now: datetime | None = None,
) -> PushSummary:
    """``run_id`` is the run's folder under ``runs/``, so Odoo users can find it."""
    checked_at = _odoo_datetime(now or datetime.now(timezone.utc))
    by_row = {link["row"]: link for link in links}
    templates = {row["id"]: row for row in client.read(
        "product.template", sorted({link["product_tmpl_id"] for link in links}),
        ["x_obsolescence_risk", "x_manufacturer"],
    )}
    counts: Counter[str] = Counter()
    changes: list[RiskChange] = []
    updated: set[int] = set()
    for part in run["parts"]:
        link = by_row.get(_row(part))
        if link is None:
            continue
        values = finding(part) | {
            "x_obsolescence_checked_at": checked_at,
            "x_obsolescence_run_id": run_id,
        }
        template_id = link["product_tmpl_id"]
        before = templates.get(template_id, {}).get("x_obsolescence_risk") or None
        manufacturer = _confirmed_manufacturer(part)
        if manufacturer and not templates.get(template_id, {}).get("x_manufacturer"):
            values["x_manufacturer"] = manufacturer
        client.write("product.template", [template_id], values)
        after = values["x_obsolescence_risk"]
        counts[after] += 1
        updated.add(template_id)
        if before != after:
            changes.append(RiskChange(product_tmpl_id=template_id,
                                      product_name=link["product_name"],
                                      before=before, after=after))

    attachments = _attach(client, bom_id, run_id, run, report_html)
    if attachments:
        client.call("mrp.bom", "message_post", [bom_id],
                    body=_note(run_id, run, counts), attachment_ids=attachments,
                    message_type="comment", subtype_xmlid="mail.mt_note")
    client.write("mrp.bom", [bom_id], {
        "x_obsolescence_run_id": run_id,
        "x_obsolescence_checked_at": checked_at,
        "x_check_obsolescence": False,
    })
    return PushSummary(products_updated=len(updated), risk_counts=dict(counts),
                       changes=changes, attachments_created=len(attachments))


def got_worse(change: RiskChange) -> bool:
    return RISK_ORDER[change["after"]] > RISK_ORDER.get(change["before"] or "Low", 0)


def _row(part: PartResult) -> int | None:
    _, _, number = part["line"]["line_id"].rpartition("#")
    return int(number) if number.isdigit() else None


def _confirmed_manufacturer(part: PartResult) -> str | None:
    identity = part["identity"]["value"]
    if identity and identity["state"] == "resolved" and identity["selected"]:
        return identity["selected"]["namespace"]
    return None


def _attach(
    client: OdooClient, bom_id: int, run_id: str, run: RunResult, report_html: str | None,
) -> list[int]:
    """Create the run's attachments on the BOM; [] when this run was pushed before."""
    files = {f"obsolescence-{run_id}.json": (
        json.dumps(run, ensure_ascii=False, indent=1).encode("utf-8"), "application/json")}
    if report_html is not None:
        files[f"obsolescence-{run_id}.html"] = (report_html.encode("utf-8"), "text/html")
    existing = client.search_read("ir.attachment", [
        ["res_model", "=", "mrp.bom"], ["res_id", "=", bom_id], ["name", "in", list(files)],
    ], ["name"])
    if existing:
        return []
    return [
        client.create("ir.attachment", {
            "name": name, "type": "binary", "mimetype": mimetype,
            "datas": base64.b64encode(content).decode("ascii"),
            "res_model": "mrp.bom", "res_id": bom_id,
        })
        for name, (content, mimetype) in files.items()
    ]


def _note(run_id: str, run: RunResult, counts: Counter[str]) -> str:
    tally = ", ".join(f"{counts[level]} {level}" for level in ("High", "Medium", "Low", "Unknown")
                      if counts[level])
    return (f"Obsolescence check {run_id} ({run['status']}): {tally or 'no parts'}. "
            "The full report is attached. Replacement candidates still need engineering review.")


def _odoo_datetime(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
