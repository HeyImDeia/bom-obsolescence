"""The custom fields the sync reads and writes, created through the API.

Odoo has no manufacturer part number field and nowhere to keep a lifecycle
finding, so ``ensure_fields`` adds them as manual ``x_`` fields, the same kind
Odoo Studio makes. No Odoo module has to be installed, so this works on Odoo
Online too. Running it again only adds what is missing.
"""
from __future__ import annotations

from typing import Any

from .client import OdooClient, OdooError

RISK_LEVELS = ("High", "Medium", "Low", "Unknown")

# model -> [(name, label, type, extra)]
FIELDS: dict[str, list[tuple[str, str, str, dict[str, Any]]]] = {
    "product.template": [
        ("x_mpn", "Manufacturer Part Number", "char", {}),
        ("x_manufacturer", "Manufacturer", "char", {}),
        ("x_lifecycle_label", "Lifecycle Status", "char", {}),
        ("x_obsolescence_risk", "Obsolescence Risk", "selection", {}),
        ("x_risk_summary", "Obsolescence Summary", "text", {}),
        ("x_replacements", "Replacement Candidates", "html", {}),
        ("x_last_buy_date", "Last Buy Date", "date", {}),
        ("x_obsolescence_checked_at", "Obsolescence Checked At", "datetime", {}),
        ("x_obsolescence_run_id", "Obsolescence Run", "char", {}),
    ],
    "mrp.bom": [
        ("x_check_obsolescence", "Check Obsolescence", "boolean", {}),
        ("x_obsolescence_checked_at", "Obsolescence Checked At", "datetime", {}),
        ("x_obsolescence_run_id", "Obsolescence Run", "char", {}),
    ],
    # Read-only mirrors of the component's finding, so BOM lines can show it.
    "mrp.bom.line": [
        ("x_obsolescence_risk", "Obsolescence Risk", "selection",
         {"related": "product_id.x_obsolescence_risk", "readonly": True, "store": False}),
        ("x_lifecycle_label", "Lifecycle Status", "char",
         {"related": "product_id.x_lifecycle_label", "readonly": True, "store": False}),
    ],
}


def missing_fields(client: OdooClient) -> list[str]:
    """``model.field`` for each custom field Odoo does not have yet."""
    names = sorted({name for fields in FIELDS.values() for name, *_ in fields})
    have = {(row["model"], row["name"]) for row in client.search_read(
        "ir.model.fields", [["model", "in", list(FIELDS)], ["name", "in", names]], ["model", "name"],
    )}
    return [f"{model}.{name}" for model, fields in FIELDS.items() for name, *_ in fields
            if (model, name) not in have]


def ensure_fields(client: OdooClient) -> list[str]:
    """Create the missing fields; returns ``model.field`` for each one created."""
    created: list[str] = []
    for model, fields in FIELDS.items():
        models = client.search_read("ir.model", [["model", "=", model]], ["id"])
        if not models:
            app = "Manufacturing" if model.startswith("mrp.") else "Inventory"
            raise OdooError("odoo_app_missing",
                            f"Odoo has no {model} model; install the {app} app first.")
        model_id = models[0]["id"]
        existing = {
            row["name"] for row in client.search_read(
                "ir.model.fields",
                [["model", "=", model], ["name", "in", [name for name, *_ in fields]]],
                ["name"],
            )
        }
        for name, label, kind, extra in fields:
            if name in existing:
                continue
            values: dict[str, Any] = {
                "model_id": model_id, "model": model, "name": name, "field_description": label,
                "ttype": kind, "state": "manual", **extra,
            }
            if kind == "selection":
                values["selection_ids"] = [
                    [0, 0, {"value": level, "name": level, "sequence": index}]
                    for index, level in enumerate(RISK_LEVELS)
                ]
            client.create("ir.model.fields", values)
            created.append(f"{model}.{name}")
    return created

