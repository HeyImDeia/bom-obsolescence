import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bom_scaffold.integration import (
    _needs_alternatives, _withdrawn_lifecycle, assemble_run, coordinate_bom,
)
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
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

    def __init__(self, keyword_products=None):
        self.product_calls = []
        self.keyword_calls = []
        self.pcn_calls = []
        self.keyword_products = keyword_products or []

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

    def keyword_search(self, keywords):
        self.keyword_calls.append(keywords)
        return {
            "ExactMatches": self.keyword_products,
            "Products": list(self.keyword_products),
        }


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


_MISMATCH_TEXT = (
    "ev-other: source subject {\"value\": \"OPA2350UA-Q1\"} differs from the "
    "requested subject. Source: https://example.test/OPA2350UA-Q1"
)


class _MismatchModelRunner:
    """Evidence Researcher that finds a status but also a source for another part."""

    def __init__(self):
        self.requests = []

    def invoke(self, request):
        self.requests.append(request)
        subject = request["subject"]
        finding = {
            "evidence_id": "ev-research-status",
            "subject": subject,
            "claim": "DigiKey reports ProductStatus='Active'.",
            "source_locator": f"https://example.test/{subject['value']}",
            "publisher": "DigiKey",
            "retrieved_at": "2026-09-19T00:00:00+00:00",
            "published_on": None,
            "effective_on": None,
            "limitations": [],
        }
        return outcome(value={
            "findings": [finding], "conflicts": [], "missing_information": [],
            "limitations": [], "unresolved_questions": [],
            "identity_mismatches": [_MISMATCH_TEXT],
        }, evidence=[finding])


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

    def test_full_lines_read_change_notices_for_every_line(self):
        class NoticeDigiKey(_FakeDigiKey):
            can_fetch_pcns = True

            def product_change_notifications(self, product_number):
                self.pcn_calls.append(product_number)
                raise DigiKeyNoRecord("digikey_no_record", "No change notices.")

        fake_digikey = NoticeDigiKey()
        configure_evidence_researcher(_FakeModelRunner())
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
                run = coordinate_bom(str(path), {"scope": "replacement", "requirements": [], "source_notes": ""}, full_lines=True)

        self.assertEqual(fake_digikey.pcn_calls, ["OPA2350UA-ND", "NE555P-ND"], run)
        self.assertEqual(len(run["parts"]), 2)

    def test_missing_manufacturer_is_confirmed_by_one_exact_keyword_search(self):
        fake_digikey = _FakeDigiKey(keyword_products=[{
            "ManufacturerProductNumber": "OPA2350UA",
            "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
            "ProductUrl": "https://example.test/OPA2350UA",
        }])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "missing-maker.csv"
            path.write_text(
                "Part Number,Qty\n"
                "OPA2350UA,1\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        identity = run["parts"][0]["identity"]
        self.assertEqual(fake_digikey.keyword_calls, ["OPA2350UA"])
        self.assertEqual(fake_digikey.product_calls, ["OPA2350UA"])
        self.assertEqual(fake_digikey.pcn_calls, [])
        self.assertEqual(identity["value"]["state"], "resolved")
        self.assertEqual(
            identity["value"]["selected"]["namespace"], "Texas Instruments",
        )
        report = render_report(run, "markdown")["value"]
        self.assertIn(
            "manufacturer taken from DigiKey, not from your BOM", report,
        )

    def test_only_missing_manufacturer_only_lines_use_keyword_search(self):
        fake_digikey = _FakeDigiKey(keyword_products=[{
            "ManufacturerProductNumber": "OPA2350UA",
            "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
            "ProductUrl": "https://example.test/OPA2350UA",
        }])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "mixed-identities.csv"
            path.write_text(
                "Manufacturer,Part Number,Qty\n"
                ",OPA2350UA,1\n"
                ",MIC5332-SSYMT TR,1\n"
                "Texas Instruments,NE555P,1\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        self.assertEqual(fake_digikey.keyword_calls, ["OPA2350UA"])
        self.assertEqual(fake_digikey.product_calls, ["OPA2350UA", "NE555P"])
        self.assertEqual(fake_digikey.pcn_calls, [])
        self.assertEqual(
            [part["identity"]["value"]["state"] for part in run["parts"]],
            ["resolved", "ambiguous", "resolved"],
        )

    def test_several_keyword_manufacturers_stay_ambiguous_with_choices_shown(self):
        fake_digikey = _FakeDigiKey(keyword_products=[
            {
                "ManufacturerProductNumber": "2N7002",
                "Manufacturer": {"Id": 1727, "Name": "Nexperia"},
                "ProductUrl": "https://example.test/nexperia/2N7002",
            },
            {
                "ManufacturerProductNumber": "2N7002",
                "Manufacturer": {"Id": 488, "Name": "onsemi"},
                "ProductUrl": "https://example.test/onsemi/2N7002",
            },
        ])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ambiguous-maker.csv"
            path.write_text("Part Number,Qty\n2N7002,1\n", encoding="utf-8")
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        identity = run["parts"][0]["identity"]
        self.assertEqual(fake_digikey.keyword_calls, ["2N7002"])
        self.assertEqual(fake_digikey.product_calls, [])
        self.assertEqual(fake_digikey.pcn_calls, [])
        self.assertEqual(identity["value"]["state"], "ambiguous")
        self.assertEqual(
            [candidate["namespace"] for candidate in identity["value"]["candidates"]],
            ["Nexperia", "onsemi"],
        )
        report = render_report(run, "markdown")["value"]
        self.assertIn(
            "Identity choices: 2N7002 (Nexperia); 2N7002 (onsemi)", report,
        )

    def test_keyword_search_without_exact_mpn_leaves_line_ambiguous(self):
        fake_digikey = _FakeDigiKey(keyword_products=[{
            "ManufacturerProductNumber": "LM358DR2G",
            "Manufacturer": {"Id": 488, "Name": "onsemi"},
            "ProductUrl": "https://example.test/onsemi/LM358DR2G",
        }])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "no-maker-found.csv"
            path.write_text("Part Number,Qty\nLM358DR,1\n", encoding="utf-8")
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        identity = run["parts"][0]["identity"]
        self.assertEqual(fake_digikey.keyword_calls, ["LM358DR"])
        self.assertEqual(fake_digikey.product_calls, [])
        self.assertEqual(fake_digikey.pcn_calls, [])
        self.assertEqual(identity["value"]["state"], "ambiguous")
        self.assertIn(
            "manufacturer_not_confirmed",
            [issue["code"] for issue in identity["issues"]],
        )
        self.assertEqual(run["parts"][0]["lifecycle"]["status"], "not_attempted")

    def test_a_bracket_note_falls_back_to_the_bare_part_number(self):
        # The candidate keeps its bracket note (rule 9A), so the exact search matches
        # nothing; the line is asked again without the note, and the bare code resolves.
        class BracketDigiKey(_FakeDigiKey):
            def keyword_search(self, keywords):
                self.keyword_calls.append(keywords)
                hits = [] if keywords == "CH340T(SSOP20W)" else [{
                    "ManufacturerProductNumber": "CH340T",
                    "Manufacturer": {"Id": 1234, "Name": "WCH"},
                    "ProductUrl": "https://example.test/CH340T",
                }]
                return {"ExactMatches": hits, "Products": list(hits)}

        fake_digikey = BracketDigiKey()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bracket-note.csv"
            path.write_text("Part Number,Qty\nCH340T(SSOP20W),1\n", encoding="utf-8")
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        identity = run["parts"][0]["identity"]
        self.assertEqual(fake_digikey.keyword_calls, ["CH340T(SSOP20W)", "CH340T"])
        # The lifecycle lookup runs on the value the line resolved to, not the candidate.
        self.assertEqual(fake_digikey.product_calls, ["CH340T"])
        self.assertEqual(identity["value"]["state"], "resolved")
        self.assertEqual(identity["value"]["selected"],
                         {"kind": "mpn", "value": "CH340T", "namespace": "WCH"})
        self.assertIn('asked for "CH340T", the candidate "CH340T(SSOP20W)"',
                      identity["value"]["explanation"])

    def test_a_failed_search_is_not_retried_for_a_bracket_note(self):
        # A rate limit means the search never ran, so a second subject would only
        # fail again and count twice against the service guard.
        class FailingSearchDigiKey(_FakeDigiKey):
            def keyword_search(self, keywords):
                self.keyword_calls.append(keywords)
                raise DigiKeyError("digikey_rate_limited", "The test quota is exhausted.")

        fake_digikey = FailingSearchDigiKey()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bracket-note.csv"
            path.write_text("Part Number,Qty\nCH340T(SSOP20W),1\n", encoding="utf-8")
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        self.assertEqual(fake_digikey.keyword_calls, ["CH340T(SSOP20W)"])
        self.assertEqual(run["parts"][0]["identity"]["value"]["state"], "ambiguous")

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

    def test_researcher_identity_mismatch_makes_a_wrong_part_line(self):
        fake_digikey = _FailingDigiKey()
        fake_model = _MismatchModelRunner()
        configure_evidence_researcher(fake_model)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "wrong-part.csv"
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

        part = run["parts"][0]
        identity = part["identity"]
        self.assertEqual(len(fake_model.requests), 1)
        self.assertEqual(identity["value"]["state"], "ambiguous")
        self.assertIsNone(identity["value"]["selected"])
        self.assertIn("OPA2350UA", [c["value"] for c in identity["value"]["candidates"]])
        reported = [i for i in identity["issues"] if i["code"] == "identity_mismatch_reported"]
        self.assertEqual(len(reported), 1)
        self.assertIn("OPA2350UA-Q1", reported[0]["message"])

        lifecycle = part["lifecycle"]
        self.assertEqual(lifecycle["status"], "partial")
        self.assertIsNotNone(lifecycle["value"])
        self.assertIn("ev-research-status", [e["evidence_id"] for e in lifecycle["evidence"]])
        self.assertIn("lifecycle_identity_withdrawn", [i["code"] for i in lifecycle["issues"]])

        self.assertFalse(_needs_alternatives(identity))
        self.assertEqual(part["candidates"]["status"], "not_attempted")
        self.assertEqual(
            [i["code"] for i in part["candidates"]["issues"]],
            ["alternatives_skipped_identity_mismatch"],
        )
        self.assertEqual(run["status"], "partial")
        report = render_report(run, "markdown")["value"]
        self.assertIn("OPA2350UA-Q1", report)
        self.assertIn("lifecycle_identity_withdrawn", report)

    def test_lines_without_a_mismatch_still_need_alternatives(self):
        fake_digikey = _FakeDigiKey()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bom.csv"
            path.write_text(
                "Manufacturer,Part Number,Qty\nTexas Instruments,NE555P,1\n",
                encoding="utf-8",
            )
            with mock.patch(
                "bom_scaffold.lifecycle.service._default_digikey_client",
                return_value=fake_digikey,
            ):
                run = coordinate_bom(str(path), {
                    "scope": "replacement", "requirements": [], "source_notes": "",
                })

        part = run["parts"][0]
        self.assertTrue(_needs_alternatives(part["identity"]))
        self.assertEqual(
            [i["code"] for i in part["candidates"]["issues"]],
            ["alternatives_not_attempted"],
        )


class WrongPartLifecycleTests(unittest.TestCase):
    """The adapter step that marks a kept lifecycle result as possibly for another part."""

    def test_complete_lifecycle_becomes_partial_with_a_warning(self):
        line = AssembleRunTests._part("resolved", "complete")["line"]
        lifecycle = AssembleRunTests._part("resolved", "complete")["lifecycle"]

        marked = _withdrawn_lifecycle(lifecycle, line)

        self.assertEqual(marked["status"], "partial")
        self.assertEqual(marked["value"], lifecycle["value"])
        self.assertEqual(lifecycle["status"], "complete")
        warning = marked["issues"][-1]
        self.assertEqual(warning["code"], "lifecycle_identity_withdrawn")
        self.assertEqual(warning["scope"], "line:bom.csv#2")
        self.assertEqual(warning["source_location"], "bom.csv row 2")

    def test_failed_lifecycle_stays_failed(self):
        part = AssembleRunTests._part("resolved", "failed")

        marked = _withdrawn_lifecycle(part["lifecycle"], part["line"])

        self.assertEqual(marked["status"], "failed")
        self.assertEqual(marked["issues"][-1]["code"], "lifecycle_identity_withdrawn")


if __name__ == "__main__":
    unittest.main()
