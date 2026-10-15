"""Odoo integration, offline: a fake Odoo for the sync, a fake urlopen for the client."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from bom_scaffold.bom.ingestion import ingest_bom, prepare_identity
from bom_scaffold.integration import assemble_run
from bom_scaffold.odoo.bom_source import export_bom
from bom_scaffold.odoo.client import OdooClient, OdooError
from bom_scaffold.odoo.schema import FIELDS, ensure_fields
from bom_scaffold.odoo.sync import check_bom, recheck_all
from bom_scaffold.odoo.upload import send_run, sent_to
from bom_scaffold.odoo.views import PREFIX, REQUEST_CHECK_CODE, VIEWS, ensure_views
from bom_scaffold.odoo.writeback import finding, got_worse, push_run, replacements
from bom_scaffold.settings import load_environment
from bom_scaffold.ui_server import RunStore

from .support import FakeResponse

NOW = datetime(2026, 10, 8, 9, 30, tzinfo=timezone.utc)


class FakeOdoo:
    """An in-memory Odoo with the slice of the ORM the sync uses."""

    url = "http://odoo.test"
    database = "test"

    def __init__(self, records: dict[str, dict[int, dict]], version: object = 18) -> None:
        self.records = {model: {i: dict(r) for i, r in rows.items()} for model, rows in records.items()}
        self.posts: list[tuple[str, list[int], dict]] = []
        self.version = version
        self._next = 1000

    def server_version(self):
        return {"server_version_info": [self.version, 0, 0, "final", 0, ""]}

    def search_read(self, model, domain, fields, **kwargs):
        rows = [{"id": i, **r} for i, r in sorted(self.records.get(model, {}).items())
                if all(_matches(r, i, clause) for clause in domain)]
        return [{"id": r["id"], **{f: r.get(f, False) for f in fields}} for r in rows]

    def read(self, model, ids, fields):
        rows = self.records.get(model, {})
        return [{"id": i, **{f: rows[i].get(f, False) for f in fields}} for i in ids if i in rows]

    def create(self, model, values):
        self._next += 1
        created = self._next
        self.records.setdefault(model, {})[created] = dict(values)
        if model == "product.template":  # Odoo makes the variant along with the template
            self._next += 1
            self.records.setdefault("product.product", {})[self._next] = {
                "display_name": values.get("name"), "product_tmpl_id": [created, values.get("name")]}
        return created

    def write(self, model, ids, values):
        for i in ids:
            self.records[model][i].update(values)
        return True

    def call(self, model, method, *args, **kwargs):
        if method == "fields_get":
            return {name: {} for row in self.records.get(model, {}).values() for name in row}
        assert method == "message_post", method
        self.posts.append((model, args[0], kwargs))
        return 1


def _matches(record, record_id, clause):
    field, op, value = clause
    actual = record_id if field == "id" else record.get(field, False)
    if op == "!=":
        return (actual or False) != value  # Odoo: an empty x2many is False
    if op == "=ilike":  # no wildcards in the tests' values
        return isinstance(actual, str) and actual.casefold() == value.casefold()
    if isinstance(actual, list) and len(actual) == 2 and isinstance(actual[1], str):
        actual = actual[0]  # a many2one compares by its id
    return actual == value if op == "=" else actual in value


def odoo_with_bom() -> FakeOdoo:
    return FakeOdoo({
        "mrp.bom": {7: {"display_name": "Bar graph board", "bom_line_ids": [11, 12, 13]}},
        "mrp.bom.line": {
            11: {"product_id": [101, "LM3914 driver"], "product_qty": 1.0, "product_uom_id": [1, "Units"]},
            12: {"product_id": [102, "NE555 timer"], "product_qty": 2.0, "product_uom_id": [1, "Units"]},
            13: {"product_id": [103, "Front panel screw"], "product_qty": 4.5, "product_uom_id": False},
        },
        "product.product": {
            101: {"display_name": "LM3914 driver", "product_tmpl_id": [201, "LM3914 driver"]},
            102: {"display_name": "NE555 timer", "product_tmpl_id": [202, "NE555 timer"]},
            103: {"display_name": "Front panel screw", "product_tmpl_id": [203, "Front panel screw"]},
        },
        "product.template": {
            201: {"x_mpn": "LM3914N-1/NOPB", "x_manufacturer": "Texas Instruments",
                  "x_obsolescence_risk": "Low"},
            202: {"x_mpn": "NE555P", "x_manufacturer": False, "x_obsolescence_risk": False},
            203: {"x_mpn": False, "x_manufacturer": False, "x_obsolescence_risk": False},
        },
        "ir.model.fields": dict(enumerate(
            ({"model": model, "name": name} for model, fields in FIELDS.items() for name, *_ in fields),
            start=1)),
    })


def outcome(value, status="complete", issues=None):
    return {"status": status, "value": value, "issues": issues or [], "evidence": []}


def lifecycle(mpn, label, risk, **extra):
    return outcome({
        "subject": {"kind": "mpn", "value": mpn, "namespace": "Texas Instruments"},
        "state": "known", "lifecycle_label": label, "risk_level": risk,
        "risk_summary": f"{risk}: DigiKey lists this part as {label}.", "explanation": "",
        "evidence_ids": [], **extra,
    })


RISKS = {
    "LM3914N-1/NOPB": lifecycle("LM3914N-1/NOPB", "OBSOLETE", "High", last_buy_date="2018-12-19"),
    "NE555P": lifecycle("NE555P", "ACTIVE", "Low"),
}


def fake_coordinate(source, context, *, progress=None):
    """Real ingestion and identity; canned lifecycle per part number."""
    ingestion = ingest_bom(source)
    parts = []
    for line in ingestion["value"]:
        identity = prepare_identity(line, [])
        value = identity["value"] or {}
        selected = value.get("selected") or {}
        if not selected and [c["value"] for c in value.get("candidates", [])] == ["NE555P"]:
            # what the coordinator does when DigiKey confirms the one manufacturer
            selected = {"kind": "mpn", "value": "NE555P", "namespace": "Texas Instruments"}
            identity["value"] = {**value, "selected": selected, "state": "resolved"}
        found = RISKS.get(selected.get("value")) or outcome(None, "not_attempted", [{
            "kind": "uncertainty", "code": "identity_unresolved", "scope": line["line_id"],
            "message": "No manufacturer part number could be read from this row.",
        }])
        parts.append({
            "line": line, "identity": identity, "lifecycle": found, "context": context,
            "candidates": outcome([]), "assessments": {}, "evidence": [],
        })
    return assemble_run("run_fake", source, ingestion, parts)


class ExportTests(unittest.TestCase):
    def test_bom_round_trips_through_ingestion_with_row_links(self):
        exported = export_bom(odoo_with_bom(), 7)
        self.assertEqual(exported["filename"], "odoo-bom-7-bar-graph-board.csv")
        self.assertEqual([(l["row"], l["bom_line_id"], l["product_tmpl_id"]) for l in exported["links"]],
                         [(2, 11, 201), (3, 12, 202), (4, 13, 203)])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / exported["filename"]
            path.write_bytes(exported["content"])
            lines = ingest_bom(str(path))["value"]
        self.assertEqual([line["line_id"].rpartition("#")[2] for line in lines], ["2", "3", "4"])
        first = prepare_identity(lines[0], [])["value"]
        self.assertEqual((first["state"], first["selected"]["value"], first["selected"]["namespace"]),
                         ("resolved", "LM3914N-1/NOPB", "Texas Instruments"))
        self.assertIsNone(prepare_identity(lines[2], [])["value"]["selected"])

    def test_quantities_and_units_are_written_plainly(self):
        text = export_bom(odoo_with_bom(), 7)["content"].decode()
        self.assertEqual(text.splitlines()[0], "Manufacturer,Manufacturer Part Number,Description,Qty,Unit")
        self.assertIn(",NE555P,NE555 timer,2,Units", text)
        self.assertTrue(text.splitlines()[3].endswith("Front panel screw,4.5,"))

    def test_odoo_20_unit_field_is_read(self):
        odoo = odoo_with_bom()
        for line in odoo.records["mrp.bom.line"].values():
            line["uom_id"] = line.pop("product_uom_id")
        self.assertIn(",NE555P,NE555 timer,2,Units", export_bom(odoo, 7)["content"].decode())

    def test_missing_bom_is_reported(self):
        with self.assertRaises(OdooError) as caught:
            export_bom(odoo_with_bom(), 99)
        self.assertEqual(caught.exception.code, "odoo_bom_missing")


class WritebackTests(unittest.TestCase):
    def setUp(self):
        self.odoo = odoo_with_bom()
        exported = export_bom(self.odoo, 7)
        self.links = exported["links"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / exported["filename"]
            path.write_bytes(exported["content"])
            self.run_result = fake_coordinate(str(path), {})

    def push(self):
        return push_run(self.odoo, "20261008-093000-000000-abcd", self.run_result, self.links, 7,
                        "<html>report</html>", now=NOW)

    def test_products_get_their_findings(self):
        summary = self.push()
        templates = self.odoo.records["product.template"]
        self.assertEqual(
            {k: templates[201][k] for k in ("x_obsolescence_risk", "x_lifecycle_label", "x_last_buy_date",
                                            "x_obsolescence_checked_at", "x_obsolescence_run_id")},
            {"x_obsolescence_risk": "High", "x_lifecycle_label": "OBSOLETE",
             "x_last_buy_date": "2018-12-19", "x_obsolescence_checked_at": "2026-10-08 09:30:00",
             "x_obsolescence_run_id": "20261008-093000-000000-abcd"},
        )
        self.assertEqual((templates[202]["x_obsolescence_risk"], templates[202]["x_last_buy_date"]),
                         ("Low", False))
        self.assertEqual(templates[203]["x_obsolescence_risk"], "Unknown")
        self.assertTrue(templates[203]["x_risk_summary"].startswith("Not assessed: "))
        self.assertEqual(summary["risk_counts"], {"High": 1, "Low": 1, "Unknown": 1})
        self.assertEqual(summary["products_updated"], 3)

    def test_confirmed_manufacturer_fills_only_an_empty_field(self):
        self.odoo.records["product.template"][201]["x_manufacturer"] = "TI"
        self.push()
        templates = self.odoo.records["product.template"]
        self.assertEqual(templates[201]["x_manufacturer"], "TI")
        self.assertEqual(templates[202]["x_manufacturer"], "Texas Instruments")

    def test_risk_changes_are_reported_and_ranked(self):
        changes = {c["product_tmpl_id"]: c for c in self.push()["changes"]}
        self.assertEqual((changes[201]["before"], changes[201]["after"]), ("Low", "High"))
        self.assertEqual(changes[202]["before"], None)
        self.assertTrue(got_worse(changes[201]))
        self.assertFalse(got_worse({**changes[201], "before": "High", "after": "Medium"}))

    def test_bom_gets_report_note_and_cleared_flag(self):
        self.odoo.records["mrp.bom"][7]["x_check_obsolescence"] = True
        summary = self.push()
        attachments = self.odoo.records["ir.attachment"].values()
        self.assertEqual(sorted(a["name"] for a in attachments), [
            "obsolescence-20261008-093000-000000-abcd.html", "obsolescence-20261008-093000-000000-abcd.json",
        ])
        html = next(a for a in attachments if a["name"].endswith(".html"))
        self.assertEqual(base64.b64decode(html["datas"]), b"<html>report</html>")
        self.assertEqual(summary["attachments_created"], 2)
        model, ids, post = self.odoo.posts[0]
        self.assertEqual((model, ids, post["subtype_xmlid"]), ("mrp.bom", [7], "mail.mt_note"))
        self.assertIn("1 High, 1 Low, 1 Unknown", post["body"])
        self.assertEqual(len(post["attachment_ids"]), 2)
        bom = self.odoo.records["mrp.bom"][7]
        self.assertFalse(bom["x_check_obsolescence"])
        self.assertEqual(bom["x_obsolescence_run_id"], "20261008-093000-000000-abcd")

    def test_pushing_the_same_run_again_creates_nothing_new(self):
        self.push()
        again = self.push()
        self.assertEqual(again["attachments_created"], 0)
        self.assertEqual(len(self.odoo.records["ir.attachment"]), 2)
        self.assertEqual(len(self.odoo.posts), 1)

    def test_replacements_list_each_candidate_with_its_link_and_status(self):
        part = self.run_result["parts"][0]
        original = part["identity"]["value"]["selected"]
        proposed = {"kind": "mpn", "value": "LM3914N-1", "namespace": "Texas Instruments"}
        page = {"evidence_id": "ev_1", "subject": proposed, "claim": "Direct substitute",
                "source_locator": "/en/products/detail/texas-instruments/LM3914N-1/1",
                "publisher": "DigiKey", "retrieved_at": "2026-10-08T09:30:00+00:00",
                "published_on": None, "effective_on": None, "limitations": []}
        part["candidates"] = outcome([
            {"candidate_id": "c1", "original": original, "proposed": proposed,
             "reason": "DigiKey lists it as a 'Direct' substitute & has <5 in stock.",
             "specifications": [{**page, "subject": original, "source_locator": "https://other"}, page],
             "evidence_ids": ["ev_1"]},
            {"candidate_id": "c2", "original": original,
             "proposed": {"kind": "mpn", "value": "LM3915N", "namespace": None},
             "reason": "Similar.", "specifications": [], "evidence_ids": []},
        ])
        part["assessments"] = {"c1": outcome({
            "technical_status": "incompatible", "checks_failed": ["Package differs."],
            "lifecycle": lifecycle("LM3914N-1", "ACTIVE", "Low"),
        })}
        self.assertEqual(replacements(part), (
            "<p>Suggestions only: each needs engineering review before use.</p><ul>"
            '<li><b><a href="https://www.digikey.com/en/products/detail/texas-instruments/LM3914N-1/1"'
            ' target="_blank" rel="noopener noreferrer">LM3914N-1</a></b> (Texas Instruments): '
            "DigiKey lists it as a &#x27;Direct&#x27; substitute &amp; has &lt;5 in stock. "
            "Lifecycle: ACTIVE, Low risk. Failed: Package differs.</li>"
            "<li><b>LM3915N</b>: Similar.</li></ul>"
        ))
        self.push()
        self.assertEqual(self.odoo.records["product.template"][201]["x_replacements"],
                         replacements(part))

    def test_the_original_part_and_repeats_are_not_listed(self):
        part = self.run_result["parts"][0]
        original = part["identity"]["value"]["selected"]

        def suggest(mpn, maker):
            return {"candidate_id": mpn, "original": original, "reason": f"{mpn}.",
                    "proposed": {"kind": "mpn", "value": mpn, "namespace": maker},
                    "specifications": [], "evidence_ids": []}

        part["candidates"] = outcome([suggest("LM3914N-1/NOPB", "Texas Instruments"),
                                      suggest("lm3914n-1/nopb", "Texas Instruments")])
        self.assertEqual(replacements(part), "<p>The only suggestion was this same part, "
                                             "so no replacement is listed.</p>")
        part["candidates"]["value"] += [suggest("LM3914N", "TI"), suggest("LM3914N", "TI"),
                                        suggest("LM3914N", "Rochester")]
        self.assertEqual(replacements(part).count("<li>"), 2)

    def test_a_part_without_candidates_says_why(self):
        part = self.run_result["parts"][1]
        part["candidates"] = outcome([], "not_attempted", [{
            "kind": "uncertainty", "code": "alternatives_not_searched", "scope": "",
            "message": "No alternatives were searched: the risk level is Low.",
        }])
        self.assertEqual(replacements(part),
                         "<p>No alternatives were searched: the risk level is Low.</p>")
        self.push()
        self.assertEqual(self.odoo.records["product.template"][203]["x_replacements"],
                         "<p>No replacement candidates were found.</p>")

    def test_unresolved_identity_is_unknown_even_with_a_lifecycle_value(self):
        part = self.run_result["parts"][0]
        part["identity"]["value"]["state"] = "ambiguous"
        self.assertEqual(finding(part)["x_obsolescence_risk"], "Unknown")


MODELS = {1: {"model": "product.template"}, 2: {"model": "mrp.bom"}, 3: {"model": "mrp.bom.line"}}


class SchemaTests(unittest.TestCase):
    def odoo(self):
        return FakeOdoo({"ir.model": MODELS})

    def test_fields_are_created_once(self):
        odoo = self.odoo()
        created = ensure_fields(odoo)
        self.assertEqual(len(created), sum(len(fields) for fields in FIELDS.values()))
        self.assertEqual(ensure_fields(odoo), [])
        risk = next(f for f in odoo.records["ir.model.fields"].values() if f["name"] == "x_obsolescence_risk")
        self.assertEqual((risk["ttype"], risk["state"], risk["model_id"]), ("selection", "manual", 1))
        self.assertEqual([c[2]["value"] for c in risk["selection_ids"]], ["High", "Medium", "Low", "Unknown"])
        line_risk = next(f for f in odoo.records["ir.model.fields"].values()
                         if f["model"] == "mrp.bom.line" and f["name"] == "x_obsolescence_risk")
        self.assertEqual((line_risk["related"], line_risk["store"]), ("product_id.x_obsolescence_risk", False))

    def test_missing_manufacturing_app_is_named(self):
        odoo = FakeOdoo({"ir.model": {1: {"model": "product.template"}}})
        with self.assertRaises(OdooError) as caught:
            ensure_fields(odoo)
        self.assertEqual(caught.exception.code, "odoo_app_missing")
        self.assertIn("Manufacturing", str(caught.exception))


XML_IDS = [
    "product.product_template_form_view", "product.product_template_tree_view",
    "product.product_template_search_view", "mrp.mrp_bom_form_view", "mrp.menu_mrp_root",
]


def odoo_for_views(version=18, xml_ids=XML_IDS):
    data = {500 + n: {"module": x.partition(".")[0], "name": x.partition(".")[2], "res_id": 50 + n}
            for n, x in enumerate(xml_ids)}
    return FakeOdoo({"ir.model": MODELS, "ir.model.data": data}, version=version)


class ViewsTests(unittest.TestCase):
    def test_screens_are_created_on_their_parents(self):
        odoo = odoo_for_views()
        done = ensure_views(odoo)
        self.assertTrue(all(line.startswith("created ") for line in done), done)
        views = {v["name"]: v for v in odoo.records["ir.ui.view"].values()}
        self.assertEqual(sorted(views), sorted(f"{PREFIX}: {name}" for name, *_ in VIEWS))
        bom_form = views[f"{PREFIX}: BOM form"]
        self.assertEqual((bom_form["model"], bom_form["inherit_id"], bom_form["mode"]),
                         ("mrp.bom", 53, "extension"))
        action_id, action = next(iter(odoo.records["ir.actions.act_window"].items()))
        self.assertEqual((action["res_model"], action["view_mode"]), ("product.template", "list,form"))
        menu = next(iter(odoo.records["ir.ui.menu"].values()))
        self.assertEqual((menu["parent_id"], menu["action"]), (54, f"ir.actions.act_window,{action_id}"))
        server = next(iter(odoo.records["ir.actions.server"].values()))
        self.assertEqual((server["binding_model_id"], server["state"], server["code"]),
                         (2, "code", REQUEST_CHECK_CODE))

    def test_running_setup_again_updates_instead_of_copying(self):
        odoo = odoo_for_views()
        ensure_views(odoo)
        again = ensure_views(odoo)
        self.assertTrue(all(line.startswith("updated ") for line in again), again)
        for model in ("ir.ui.view", "ir.actions.act_window", "ir.ui.menu", "ir.actions.server"):
            self.assertEqual(len(odoo.records[model]), len(VIEWS) if model == "ir.ui.view" else 1, model)

    def test_screens_use_only_fields_the_setup_creates(self):
        standard = {"name", "code", "bom_line_ids", "product_id"}
        for name, model, _, arch in VIEWS:
            with self.subTest(view=name):
                tree = ElementTree.fromstring(arch)  # also proves the XML is well formed
                used = {f.get("name") for f in tree.iter("field")}
                line_fields = {n for n, *_ in FIELDS["mrp.bom.line"]}
                own = {n for n, *_ in FIELDS[model]} | (line_fields if model == "mrp.bom" else set())
                self.assertLessEqual(used - standard, own)

    def test_older_odoo_gets_tree_view_mode(self):
        for version, mode in ((17, "tree,form"), ("saas~18", "list,form"), (19, "list,form")):
            with self.subTest(version=version):
                odoo = odoo_for_views(version=version)
                ensure_views(odoo)
                self.assertEqual(next(iter(odoo.records["ir.actions.act_window"].values()))["view_mode"], mode)

    def test_missing_manufacturing_screens_are_named(self):
        odoo = odoo_for_views(xml_ids=XML_IDS[:3])
        with self.assertRaises(OdooError) as caught:
            ensure_views(odoo)
        self.assertEqual(caught.exception.code, "odoo_view_missing")
        self.assertIn("mrp", str(caught.exception))


class CheckBomTests(unittest.TestCase):
    def test_a_check_is_saved_like_an_upload_and_written_back(self):
        odoo = odoo_with_bom()
        with tempfile.TemporaryDirectory() as folder:
            store = RunStore(Path(folder))
            result = check_bom(odoo, 7, store, fake_coordinate)
            run_folder = Path(folder) / result["run_id"]
            self.assertTrue((run_folder / "odoo-bom-7-bar-graph-board.csv").is_file())
            self.assertTrue((run_folder / "report.html").is_file())
            saved = json.loads((run_folder / "odoo.json").read_text())
            self.assertEqual((saved["bom_id"], len(saved["links"])), (7, 3))
            self.assertEqual(store.status(result["run_id"])["state"], "complete")
        self.assertEqual(result["pushed"]["products_updated"], 3)
        self.assertEqual(odoo.records["product.template"][201]["x_obsolescence_run_id"], result["run_id"])

    def test_an_outdated_setup_stops_before_the_investigation(self):
        odoo = odoo_with_bom()
        fields = odoo.records["ir.model.fields"]
        del fields[next(i for i, row in fields.items() if row["name"] == "x_replacements")]
        investigated = []
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(OdooError) as caught:
                check_bom(odoo, 7, RunStore(Path(folder)),
                          lambda *args, **kwargs: investigated.append(args))
        self.assertEqual(caught.exception.code, "odoo_setup_outdated")
        self.assertIn("product.template.x_replacements", str(caught.exception))
        self.assertEqual(investigated, [])

    def test_a_failed_run_writes_nothing(self):
        odoo = odoo_with_bom()

        def broken(source, context, *, progress=None):
            raise RuntimeError("boom")

        with tempfile.TemporaryDirectory() as folder, patch("sys.stderr"):
            with self.assertRaises(OdooError) as caught:
                check_bom(odoo, 7, RunStore(Path(folder)), broken)
        self.assertEqual(caught.exception.code, "odoo_run_failed")
        self.assertNotIn("x_obsolescence_run_id", odoo.records["product.template"][201])


UPLOAD = b"""Reference,Manufacturer,Manufacturer Part Number,Description,Qty
U1,Texas Instruments,LM3914N-1/NOPB,Bar graph driver,1
U2,onsemi,MC7805CT,5 V regulator,1
U3,Texas Instruments,NE555P,Timer,2
H1,,,Front panel screw,4
"""
RUN_ID = "20261015-120000-000000-abcd"


class SendUploadTests(unittest.TestCase):
    """A run uploaded in the web UI, sent to Odoo as a BOM."""

    def setUp(self):
        self.odoo = odoo_with_bom()
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def send(self, content=UPLOAD):
        path = self.folder / "my bom.csv"
        path.write_bytes(content)
        run = fake_coordinate(str(path), {})
        return send_run(self.odoo, self.folder, RUN_ID, run, "my bom.csv", "<html>report</html>", now=NOW)

    def test_rows_become_a_bom_of_matching_and_new_products(self):
        sent = self.send()
        boms = self.odoo.records["mrp.bom"]
        self.assertEqual(boms[sent["bom_id"]]["code"], f"UPLOAD-{RUN_ID}")
        lines = [row for row in self.odoo.records["mrp.bom.line"].values()
                 if row.get("bom_id") == sent["bom_id"]]
        templates = self.odoo.records["product.template"]
        new = next(i for i, row in templates.items() if row.get("x_mpn") == "MC7805CT")
        variant = next(i for i, row in self.odoo.records["product.product"].items()
                       if row["product_tmpl_id"][0] == new)
        self.assertEqual([(row["product_id"], row["product_qty"]) for row in lines],
                         [(101, 1.0), (variant, 1.0), (102, 2.0)])
        self.assertEqual((templates[new]["name"], templates[new]["x_manufacturer"]),
                         ("5 V regulator", "onsemi"))
        self.assertEqual((sent["products_created"], sent["rows_skipped"]), (1, 1))
        self.assertEqual(templates[201]["x_obsolescence_risk"], "High")
        self.assertEqual(templates[202]["x_obsolescence_risk"], "Low")
        self.assertEqual(templates[new]["x_obsolescence_risk"], "Unknown")
        self.assertEqual(sent["pushed"]["products_updated"], 3)
        self.assertEqual(sent["bom_url"], f"http://odoo.test/web#model=mrp.bom&id={sent['bom_id']}&view_type=form")
        self.assertEqual(sent_to(self.folder), {"bom_id": sent["bom_id"], "bom_name": sent["bom_name"],
                                                "bom_url": sent["bom_url"]})

    def test_a_worksheet_upload_is_sent_row_for_row(self):
        from openpyxl import Workbook
        book = Workbook()
        sheet = book.active
        sheet.title = "BOM rev B"
        for row in (["Bar graph board"], [], ["Manufacturer", "Manufacturer Part Number", "Qty"],
                    ["Texas Instruments", "NE555P", 3], ["Texas Instruments", "LM3914N-1/NOPB", 1]):
            sheet.append(row)
        path = self.folder / "board.xlsx"
        book.save(path)
        run = fake_coordinate(str(path), {})
        self.assertNotRegex(run["parts"][0]["line"]["line_id"], r"#\d+$")  # a sheet-qualified row
        sent = send_run(self.odoo, self.folder, RUN_ID, run, "board.xlsx", None, now=NOW)
        lines = [(row["product_id"], row["product_qty"]) for row in self.odoo.records["mrp.bom.line"].values()
                 if row.get("bom_id") == sent["bom_id"]]
        self.assertEqual(lines, [(102, 3.0), (101, 1.0)])
        self.assertEqual(sent["pushed"]["products_updated"], 2)
        self.assertEqual(self.odoo.records["product.template"][201]["x_obsolescence_risk"], "High")

    def test_sending_again_updates_the_same_bom(self):
        first = self.send()
        counts = {model: len(rows) for model, rows in self.odoo.records.items()}
        again = self.send()
        self.assertEqual(again["bom_id"], first["bom_id"])
        self.assertEqual(again["products_created"], 0)
        self.assertEqual({model: len(rows) for model, rows in self.odoo.records.items()}, counts)

    def test_a_deleted_bom_is_made_again(self):
        first = self.send()
        del self.odoo.records["mrp.bom"][first["bom_id"]]
        self.assertNotEqual(self.send()["bom_id"], first["bom_id"])

    def test_the_manufacturer_decides_between_products_with_one_part_number(self):
        self.odoo.records["product.template"][204] = {"x_mpn": "ne555p", "x_manufacturer": "Texas Instruments"}
        self.odoo.records["product.product"][104] = {"display_name": "TI timer", "product_tmpl_id": [204, "TI timer"]}
        sent = self.send()
        lines = [row["product_id"] for row in self.odoo.records["mrp.bom.line"].values()
                 if row.get("bom_id") == sent["bom_id"]]
        self.assertIn(104, lines)
        self.assertNotIn(102, lines)

    def test_a_run_from_odoo_goes_back_to_its_own_bom(self):
        exported = export_bom(self.odoo, 7)
        (self.folder / "odoo.json").write_text(json.dumps({
            "url": self.odoo.url, "database": self.odoo.database, "bom_id": 7,
            "bom_name": "Bar graph board", "links": exported["links"]}))
        path = self.folder / exported["filename"]
        path.write_bytes(exported["content"])
        run = fake_coordinate(str(path), {})
        boms = len(self.odoo.records["mrp.bom"])
        sent = send_run(self.odoo, self.folder, RUN_ID, run, exported["filename"], None, now=NOW)
        self.assertEqual((sent["bom_id"], sent["pushed"]["products_updated"]), (7, 3))
        self.assertEqual(len(self.odoo.records["mrp.bom"]), boms)

    def test_rows_without_a_part_number_are_not_sent(self):
        boms = len(self.odoo.records["mrp.bom"])
        with self.assertRaises(OdooError) as caught:
            self.send(b"Reference,Description,Qty\nH1,Front panel screw,4\n")
        self.assertEqual(caught.exception.code, "odoo_nothing_to_send")
        self.assertEqual(len(self.odoo.records["mrp.bom"]), boms)
        self.assertIsNone(sent_to(self.folder))

    def test_an_outdated_setup_sends_nothing(self):
        fields = self.odoo.records["ir.model.fields"]
        del fields[next(i for i, row in fields.items() if row["name"] == "x_mpn")]
        boms = len(self.odoo.records["mrp.bom"])
        with self.assertRaises(OdooError) as caught:
            self.send()
        self.assertEqual(caught.exception.code, "odoo_setup_outdated")
        self.assertEqual(len(self.odoo.records["mrp.bom"]), boms)


class RecheckAllTests(unittest.TestCase):
    def odoo(self):
        odoo = odoo_with_bom()
        odoo.records["mrp.bom"][8] = {"display_name": "Empty board", "bom_line_ids": []}
        odoo.records["mrp.bom"][9] = {"display_name": "Broken board", "bom_line_ids": [99]}
        return odoo

    def test_every_bom_with_lines_is_checked_and_a_failure_does_not_stop_the_rest(self):
        odoo = self.odoo()
        with tempfile.TemporaryDirectory() as folder:
            recheck = recheck_all(odoo, RunStore(Path(folder)), fake_coordinate)
        self.assertEqual([check["bom_id"] for check in recheck["checked"]], [7])
        self.assertEqual([(f["bom_id"], f["bom_name"]) for f in recheck["failed"]],
                         [(9, "Broken board")])
        self.assertEqual(odoo.records["mrp.bom"][7]["x_obsolescence_run_id"],
                         recheck["checked"][0]["run_id"])
        self.assertNotIn("x_obsolescence_run_id", odoo.records["mrp.bom"][8])

    def test_a_second_pass_reports_no_changes_and_attaches_only_its_own_run(self):
        odoo = odoo_with_bom()
        with tempfile.TemporaryDirectory() as folder:
            store = RunStore(Path(folder))
            first = recheck_all(odoo, store, fake_coordinate)
            attachments = len(odoo.records["ir.attachment"])
            second = recheck_all(odoo, store, fake_coordinate)
        self.assertTrue(any(got_worse(c) for c in first["checked"][0]["pushed"]["changes"]))
        self.assertEqual(second["checked"][0]["pushed"]["changes"], [])
        self.assertEqual(len(odoo.records["ir.attachment"]), attachments + 2)


class ScheduleSwitchTests(unittest.TestCase):
    def test_the_scheduled_recheck_is_off_unless_switched_on(self):
        from scripts.odoo_sync import main
        with patch.dict("os.environ", {"ODOO_SCHEDULED_RECHECK": "false"}), \
                patch("scripts.odoo_sync.load_environment"), \
                patch("scripts.odoo_sync.OdooClient.from_environment", return_value=odoo_with_bom()), \
                patch("scripts.odoo_sync.recheck_all") as recheck, patch("sys.stdout"):
            self.assertEqual(main(["--all-active"]), 0)
        recheck.assert_not_called()

    def test_the_switch_is_off_without_a_settings_file(self):
        from scripts.odoo_sync import scheduled_recheck_on
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", clear=True), \
                patch("bom_scaffold.settings.DEFAULT_ENV_FILE", Path(folder) / "missing.env"):
            load_environment()
            self.assertFalse(scheduled_recheck_on())
            os.environ["ODOO_SCHEDULED_RECHECK"] = "true"
            self.assertTrue(scheduled_recheck_on())


class ClientTests(unittest.TestCase):
    def client(self):
        return OdooClient("http://odoo.test/", "prod", "bot@example.com", "secret-key")

    def test_authenticates_once_then_calls_execute_kw(self):
        sent = []

        def fake_urlopen(request, timeout):
            sent.append(json.loads(request.data))
            result = 5 if len(sent) == 1 else [{"id": 7}]
            return FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode())

        client = self.client()
        with patch("bom_scaffold.odoo.client.urlopen", side_effect=fake_urlopen):
            self.assertEqual(client.search_read("mrp.bom", [], ["id"]), [{"id": 7}])
            client.search_read("mrp.bom", [], ["id"])
        self.assertEqual(sent[0]["params"], {"service": "common", "method": "authenticate",
                                             "args": ["prod", "bot@example.com", "secret-key", {}]})
        self.assertEqual(sent[1]["params"]["args"],
                         ["prod", 5, "secret-key", "mrp.bom", "search_read", [[]], {"fields": ["id"]}])
        self.assertEqual(len(sent), 3)

    def test_rejected_login_and_server_errors_have_codes_without_the_key(self):
        cases = [
            ({"result": False}, "odoo_authentication_failed"),
            ({"error": {"message": "Odoo Server Error",
                        "data": {"name": "odoo.exceptions.AccessDenied", "message": "Access Denied"}}},
             "odoo_authentication_failed"),
        ]
        for body, code in cases:
            with self.subTest(code=code), patch(
                "bom_scaffold.odoo.client.urlopen",
                return_value=FakeResponse(json.dumps(body).encode()),
            ):
                with self.assertRaises(OdooError) as caught:
                    self.client().uid
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("secret-key", str(caught.exception))

    def test_access_error_keeps_odoos_message(self):
        client = self.client()
        client._uid = 5
        body = {"error": {"data": {"name": "odoo.exceptions.AccessError",
                                   "message": "You are not allowed to modify 'Field'."}}}
        with patch("bom_scaffold.odoo.client.urlopen", return_value=FakeResponse(json.dumps(body).encode())):
            with self.assertRaises(OdooError) as caught:
                client.create("ir.model.fields", {})
        self.assertEqual(caught.exception.code, "odoo_access_denied")
        self.assertIn("not allowed", str(caught.exception))

    def test_http_failures(self):
        for status, code in ((404, "odoo_not_found"), (502, "odoo_unavailable"), (400, "odoo_request_failed")):
            error = HTTPError("http://odoo.test/jsonrpc", status, "x", {}, None)
            with self.subTest(status=status), patch("bom_scaffold.odoo.client.urlopen", side_effect=error):
                with self.assertRaises(OdooError) as caught:
                    self.client().uid
                self.assertEqual(caught.exception.code, code)

    def test_settings_are_required(self):
        with patch.dict("os.environ", {"ODOO_URL": "http://odoo.test"}, clear=True), \
                patch("bom_scaffold.odoo.client.load_environment"):
            with self.assertRaises(OdooError) as caught:
                OdooClient.from_environment()
        self.assertEqual(caught.exception.code, "odoo_not_configured")
        self.assertIn("ODOO_DB", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
