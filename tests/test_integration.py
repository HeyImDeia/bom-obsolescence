import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bom_scaffold.integration import assemble_run, coordinate_bom
from bom_scaffold.digikey import DigiKeyError
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.reporting import render_report


def outcome(status="complete", value=None, issues=None, evidence=None):
    return {
        "status": status,
        "value": value,
        "issues": issues or [],
        "evidence": evidence or [],
    }


class AssembleRunTests(unittest.TestCase):
    def test_complete_parts_make_a_complete_run(self):
        line = {
            "line_id": "bom.csv#2",
            "source_file": "bom.csv",
            "source_location": "bom.csv row 2",
            "raw_cells": ["ABC123", "Example Semi"],
        }
        identity = {
            "line_id": line["line_id"],
            "observed": [],
            "candidates": [],
            "selected": {"kind": "mpn", "value": "ABC123", "namespace": "Example Semi"},
            "state": "resolved",
            "explanation": "The BOM supplied both fields.",
            "evidence_ids": [],
        }
        lifecycle = {
            "subject": identity["selected"],
            "state": "known",
            "lifecycle_label": "ACTIVE",
            "risk_level": "Low",
            "risk_summary": "Low: DigiKey lists the part as Active.",
            "explanation": "A light lookup found the exact part.",
            "evidence_ids": ["ev-status"],
        }
        evidence = {
            "evidence_id": "ev-status",
            "subject": identity["selected"],
            "claim": "DigiKey reports ProductStatus='Active'.",
            "source_locator": "https://example.test/ABC123",
            "publisher": "DigiKey",
            "retrieved_at": "2026-09-19T00:00:00+00:00",
            "published_on": None,
            "effective_on": None,
            "limitations": [],
        }
        part = {
            "line": line,
            "identity": outcome(value=identity),
            "lifecycle": outcome(value=lifecycle, evidence=[evidence]),
            "context": {"scope": "replacement", "requirements": [], "source_notes": ""},
            "candidates": outcome(status="not_attempted"),
            "assessments": {},
            "evidence": [evidence],
        }

        run = assemble_run(
            "run-1", "bom.csv", outcome(value=[line]), [part]
        )

        self.assertEqual(run["status"], "complete")
        self.assertEqual(run["parts"], [part])
        self.assertEqual(run["issues"], [])

    def test_dangling_evidence_references_become_visible_run_issues(self):
        line = {
            "line_id": "bom.csv#2",
            "source_file": "bom.csv",
            "source_location": "bom.csv row 2",
            "raw_cells": ["ABC123"],
        }
        identity = {
            "line_id": line["line_id"],
            "observed": [],
            "candidates": [],
            "selected": None,
            "state": "unresolved",
            "explanation": "No manufacturer was supplied.",
            "evidence_ids": ["ev-missing"],
        }
        part = {
            "line": line,
            "identity": outcome(value=identity),
            "lifecycle": outcome(status="not_attempted"),
            "context": {"scope": "replacement", "requirements": [], "source_notes": ""},
            "candidates": outcome(status="not_attempted"),
            "assessments": {},
            "evidence": [],
        }

        run = assemble_run("run-2", "bom.csv", outcome(value=[line]), [part])

        self.assertEqual(run["parts"][0]["identity"]["value"]["evidence_ids"], [])
        self.assertEqual(run["issues"][0]["code"], "evidence_reference_missing")
        self.assertIn("ev-missing", run["issues"][0]["message"])

    def test_status_distinguishes_complete_partial_failed_and_unsupported(self):
        complete_part = self._part("resolved", "complete")
        unresolved_part = self._part("unresolved", "not_attempted")
        failed_part = self._part("resolved", "failed")
        cases = (
            (outcome(value=[]), [complete_part], "complete"),
            (outcome(status="partial", value=[]), [complete_part], "partial"),
            (outcome(value=[]), [unresolved_part], "partial"),
            (outcome(value=[]), [complete_part, failed_part], "partial"),
            (outcome(value=[]), [failed_part], "failed"),
            (outcome(status="failed"), [], "failed"),
            (outcome(status="unsupported"), [], "unsupported"),
        )
        for ingestion, parts, expected in cases:
            with self.subTest(expected=expected, ingestion=ingestion["status"]):
                run = assemble_run("run-status", "bom.csv", ingestion, deepcopy(parts))
                self.assertEqual(run["status"], expected)

    @staticmethod
    def _part(identity_state, lifecycle_status):
        line = {
            "line_id": "bom.csv#2",
            "source_file": "bom.csv",
            "source_location": "bom.csv row 2",
            "raw_cells": ["ABC123"],
        }
        selected = (
            {"kind": "mpn", "value": "ABC123", "namespace": "Example Semi"}
            if identity_state == "resolved" else None
        )
        identity = {
            "line_id": line["line_id"], "observed": [], "candidates": [],
            "selected": selected, "state": identity_state,
            "explanation": "test", "evidence_ids": [],
        }
        lifecycle_value = None
        if lifecycle_status == "complete":
            lifecycle_value = {
                "subject": selected, "state": "known", "lifecycle_label": "ACTIVE",
                "risk_level": "Low", "risk_summary": "Low: test", "explanation": "test",
                "evidence_ids": [],
            }
        return {
            "line": line,
            "identity": outcome(value=identity),
            "lifecycle": outcome(status=lifecycle_status, value=lifecycle_value),
            "context": {"scope": "replacement", "requirements": [], "source_notes": ""},
            "candidates": outcome(status="not_attempted"),
            "assessments": {}, "evidence": [],
        }


class _FakeDigiKey:
    can_fetch_pcns = False

    def __init__(self):
        self.product_calls = []
        self.pcn_calls = []

    def product_details(self, product_number):
        self.product_calls.append(product_number)
        return {"Product": {
            "ManufacturerProductNumber": product_number,
            "Manufacturer": {"Name": "Texas Instruments"},
            "ProductStatus": {"Status": "Active"},
            "ProductUrl": f"https://example.test/{product_number}",
            "EndOfLife": False,
            "Discontinued": False,
            "ProductVariations": [{"DigiKeyProductNumber": f"{product_number}-ND"}],
        }}

    def product_change_notifications(self, product_number):
        self.pcn_calls.append(product_number)
        raise AssertionError("the coordinator must not request PCNs")


class _FakeModelRunner:
    def __init__(self):
        self.requests = []

    def invoke(self, request):
        self.requests.append(request)
        return outcome(status="failed", issues=[{
            "kind": "operational", "code": "unexpected-model-call",
            "message": "the light lookup should skip model research",
            "scope": "research",
        }])


class _FailingDigiKey(_FakeDigiKey):
    def product_details(self, product_number):
        self.product_calls.append(product_number)
        raise DigiKeyError("digikey_rate_limited", "The test quota is exhausted.")


class CoordinateBomTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_small_bom_reaches_markdown_and_html_offline(self):
        fake_digikey = _FakeDigiKey()
        fake_model = _FakeModelRunner()
        configure_evidence_researcher(fake_model)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bom.csv"
            path.write_text(
                "Manufacturer,Part Number,Qty\n"
                "Texas Instruments,OPA2350UA,1\n"
                "Texas Instruments,NE555P,2\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "ignored input scope",
                    "requirements": ["temperature_range"],
                    "source_notes": "Use only for the lab build.",
                })

        self.assertEqual(fake_digikey.product_calls, ["OPA2350UA", "NE555P"], run)
        self.assertEqual(fake_digikey.pcn_calls, [])
        self.assertEqual(fake_model.requests, [])
        self.assertEqual(len(run["parts"]), 2)
        self.assertEqual(run["parts"][0]["context"]["scope"], "replacement")
        self.assertEqual(
            run["parts"][0]["context"]["source_notes"],
            "Use only for the lab build.",
        )
        for format_name in ("markdown", "html"):
            with self.subTest(format_name=format_name):
                report = render_report(run, format_name)
                self.assertEqual(report["status"], "complete")
                self.assertIn("OPA2350UA", report["value"])
                self.assertIn("NE555P", report["value"])

    def test_rejected_and_unresolved_rows_are_reported_without_lookup(self):
        fake_digikey = _FakeDigiKey()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "mixed.csv"
            path.write_text(
                "Manufacturer,Manufacturer Part Number,Qty\n"
                "Texas Instruments,OPA2350UA,1\n"
                ",NE555P,1\n"
                "Manufacturer,Manufacturer Part Number,Qty\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        self.assertEqual(fake_digikey.product_calls, ["OPA2350UA"])
        self.assertEqual(run["status"], "partial")
        report = render_report(run, "markdown")["value"]
        self.assertIn("repeated_header_row", report)
        self.assertIn("ambiguous", report)
        self.assertIn("lifecycle_blocked_by_identity", report)

    def test_failed_lookup_and_model_are_reported_instead_of_raised(self):
        fake_digikey = _FailingDigiKey()
        fake_model = _FakeModelRunner()
        configure_evidence_researcher(fake_model)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "failed.csv"
            path.write_text(
                "Manufacturer,Manufacturer Part Number,Qty\n"
                "Texas Instruments,OPA2350UA,1\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        self.assertEqual(run["status"], "failed")
        self.assertEqual(len(fake_model.requests), 1)
        report = render_report(run, "markdown")["value"]
        self.assertIn("digikey_rate_limited", report)
        self.assertIn("unexpected-model-call", report)


if __name__ == "__main__":
    unittest.main()
