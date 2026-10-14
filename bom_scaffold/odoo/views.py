"""What Odoo users see: the screens, filter, menu and action for the findings.

Like the fields, these are created through the API as records (inherited
views, a window action, a menu, a server action), so no Odoo module is needed
and Odoo Online works too. ``ensure_views`` finds each record by name and
rewrites it, so running setup again picks up changes here instead of adding
copies.

- Product form: an "Obsolescence" tab with the part identity, latest finding and
  replacement candidates.
- Product list and search: MPN and risk columns, and an "At obsolescence risk" filter.
- BOM form: when it was last checked, and each line's risk as a coloured badge.
- Manufacturing > Obsolescence: every component at High or Medium risk.
- BOM Action menu: "Request obsolescence check", which ticks the box that
  ``python -m scripts.odoo_sync --flagged`` looks for.
"""
from __future__ import annotations

from typing import Any

from .client import OdooClient, OdooError

PREFIX = "BOM obsolescence"

_RISK_BADGE = (
    'widget="badge" readonly="1"'
    " decoration-danger=\"x_obsolescence_risk == 'High'\""
    " decoration-warning=\"x_obsolescence_risk == 'Medium'\""
    " decoration-success=\"x_obsolescence_risk == 'Low'\""
    " decoration-muted=\"x_obsolescence_risk == 'Unknown'\""
)

# (name, model, parent view xml id, arch)
VIEWS: list[tuple[str, str, str, str]] = [
    ("product form", "product.template", "product.product_template_form_view", f"""
<data>
  <xpath expr="//notebook" position="inside">
    <page string="Obsolescence" name="x_obsolescence">
      <group>
        <group string="Part identity">
          <field name="x_mpn"/>
          <field name="x_manufacturer"/>
        </group>
        <group string="Latest check">
          <field name="x_obsolescence_risk" {_RISK_BADGE}/>
          <field name="x_lifecycle_label" readonly="1"/>
          <field name="x_last_buy_date" readonly="1"/>
          <field name="x_obsolescence_checked_at" readonly="1"/>
          <field name="x_obsolescence_run_id" readonly="1"/>
        </group>
      </group>
      <group string="Summary">
        <field name="x_risk_summary" nolabel="1" colspan="2" readonly="1"/>
      </group>
      <group string="Replacement candidates">
        <field name="x_replacements" nolabel="1" colspan="2" readonly="1"/>
      </group>
    </page>
  </xpath>
</data>"""),
    ("product list", "product.template", "product.product_template_tree_view", f"""
<data>
  <xpath expr="//field[@name='name']" position="after">
    <field name="x_mpn" optional="show"/>
    <field name="x_obsolescence_risk" optional="show" {_RISK_BADGE}/>
    <field name="x_last_buy_date" optional="hide"/>
  </xpath>
</data>"""),
    ("product search", "product.template", "product.product_template_search_view", """
<data>
  <xpath expr="//field[@name='name']" position="after">
    <field name="x_mpn"/>
  </xpath>
  <xpath expr="//search" position="inside">
    <separator/>
    <filter name="x_at_obsolescence_risk" string="At obsolescence risk"
            domain="[('x_obsolescence_risk', 'in', ['High', 'Medium'])]"/>
    <filter name="x_obsolescence_unknown" string="Obsolescence unknown"
            domain="[('x_obsolescence_risk', '=', 'Unknown')]"/>
    <filter name="x_group_obsolescence_risk" string="Obsolescence risk"
            context="{'group_by': 'x_obsolescence_risk'}"/>
  </xpath>
</data>"""),
    ("BOM form", "mrp.bom", "mrp.mrp_bom_form_view", f"""
<data>
  <xpath expr="//field[@name='code']" position="after">
    <field name="x_check_obsolescence" readonly="1"/>
    <field name="x_obsolescence_checked_at" readonly="1"/>
    <field name="x_obsolescence_run_id" readonly="1"/>
  </xpath>
  <xpath expr="//field[@name='bom_line_ids']//field[@name='product_id']" position="after">
    <field name="x_obsolescence_risk" optional="show" {_RISK_BADGE}/>
    <field name="x_lifecycle_label" optional="hide"/>
  </xpath>
</data>"""),
]

REQUEST_CHECK_CODE = "records.write({'x_check_obsolescence': True})"


def ensure_views(client: OdooClient) -> list[str]:
    """Create or refresh every screen change; returns what was created or updated."""
    done: list[str] = []
    for name, model, parent, arch in VIEWS:
        # No "type": an inherited view takes its parent's.
        done.append(_upsert(client, "ir.ui.view", {
            "name": f"{PREFIX}: {name}", "model": model, "inherit_id": _xml_id(client, parent),
            "mode": "extension", "arch": arch.strip(), "priority": 99,
        })[0])

    note, action_id = _upsert(client, "ir.actions.act_window", {
        "name": f"{PREFIX}: at-risk components", "res_model": "product.template",
        "view_mode": "list,form" if _major_version(client) >= 18 else "tree,form",
        "domain": "[('x_obsolescence_risk', 'in', ['High', 'Medium'])]",
        # Not grouped by default: Odoo shows groups collapsed, so the list looked empty.
        "context": "{}",
        "help": "<p>No component is at High or Medium obsolescence risk. "
                "Run a check on a bill of materials to fill this list.</p>",
    })
    done.append(note)
    done.append(_upsert(client, "ir.ui.menu", {
        "name": "Obsolescence", "parent_id": _xml_id(client, "mrp.menu_mrp_root"),
        "action": f"ir.actions.act_window,{action_id}", "sequence": 90,
    }, keys=("name", "parent_id"))[0])
    bom_model = _model_id(client, "mrp.bom")
    done.append(_upsert(client, "ir.actions.server", {
        "name": "Request obsolescence check", "model_id": bom_model,
        "binding_model_id": bom_model, "binding_type": "action",
        "state": "code", "code": REQUEST_CHECK_CODE,
    })[0])
    return done


def _upsert(
    client: OdooClient, model: str, values: dict[str, Any], keys: tuple[str, ...] = ("name",),
) -> tuple[str, int]:
    """Create the record matching ``values`` on ``keys``, or rewrite it if it is there."""
    found = client.search_read(model, [[key, "=", values[key]] for key in keys], ["id"])
    if found:
        client.write(model, [found[0]["id"]], values)
        return f"updated {model} '{values['name']}'", found[0]["id"]
    record_id = client.create(model, values)
    return f"created {model} '{values['name']}'", record_id


def _xml_id(client: OdooClient, xml_id: str) -> int:
    module, _, name = xml_id.partition(".")
    rows = client.search_read("ir.model.data", [["module", "=", module], ["name", "=", name]],
                              ["res_id"])
    if not rows:
        raise OdooError("odoo_view_missing",
                        f"Odoo has no {xml_id}; is the {module} app installed?")
    return rows[0]["res_id"]


def _model_id(client: OdooClient, model: str) -> int:
    rows = client.search_read("ir.model", [["model", "=", model]], ["id"])
    if not rows:
        raise OdooError("odoo_app_missing", f"Odoo has no {model} model.")
    return rows[0]["id"]


def _major_version(client: OdooClient) -> int:
    """18 for "18.0" and for Odoo Online's "saas~18.2"."""
    info = client.server_version().get("server_version_info") or [0]
    try:
        return int(str(info[0]).rpartition("~")[2])
    except ValueError:
        return 0
