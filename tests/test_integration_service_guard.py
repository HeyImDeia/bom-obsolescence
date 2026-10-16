"""A service that fails twice in one run is not called again (#23).

Offline. DigiKey (lifecycle), the Evidence Researcher and the Alternative
Finder are doubles that fail on demand and count their calls; the Nexar case
drives the default finder with W4's entry point replaced.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bom_scaffold.alternatives.finder import Sources
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.integration import assemble_run, coordinate_bom
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.reporting import render_report
from bom_scaffold.alternatives.cache import W4Cache

MAKER = "Texas Instruments"
# Four BOM part numbers W2 resolves; candidates are named NEW1, NEW2, ...
A, B, C, D = "LM2904DR", "TL072CDR", "NE5532DR", "LM358DR"
OBSOLETE = {A: "Obsolete", B: "Obsolete", C: "Obsolete"}


def outcome(status="complete", value=None, issues=None, evidence=None):
    return {
        "status": status, "value": value,
        "issues": issues or [], "evidence": evidence or [],
    }


def identity(mpn):
    return {"kind": "mpn", "value": mpn, "namespace": MAKER}


def issue(code, message="A test failure."):
    return {"kind": "operational", "code": code, "message": message, "scope": "test"}


def codes(issues):
    return [item["code"] for item in issues]


def unavailable(issues):
    return [item for item in issues if item["code"] == "service_unavailable"]


class _DigiKey:
    """W3's DigiKey double: ``failing`` MPNs hit the rate limit, ``unknown`` have no record."""

    can_fetch_pcns = True

    def __init__(self, statuses=None, *, failing=(), unknown=(), pcn_error=None):
        self.statuses = statuses or {}
        self.failing = set(failing)
        self.unknown = set(unknown)
        self.pcn_error = pcn_error
        self.product_calls = []
        self.pcn_calls = []

    def product_details(self, product_number, manufacturer_id=None):
        self.product_calls.append(product_number)
        if product_number in self.failing:
            raise DigiKeyError("digikey_rate_limited", "DigiKey's request limit was reached.")
        if product_number in self.unknown:
            raise DigiKeyNoRecord("digikey_no_record", "DigiKey returned no matching record.")
        return {"Product": {
            "ManufacturerProductNumber": product_number,
            "Manufacturer": {"Name": MAKER},
            "ProductStatus": {"Status": self.statuses.get(product_number, "Active")},
            "ProductUrl": f"https://example.test/{product_number}",
            "ProductVariations": [{"DigiKeyProductNumber": f"{product_number}-ND"}],
        }}

    def keyword_search(self, keywords):
        return {"ExactMatches": [], "Products": []}

    def product_change_notifications(self, product_number):
        self.pcn_calls.append(product_number)
        if self.pcn_error:
            raise self.pcn_error
        return {"DigiKeyPartNumber": product_number, "ProductChangeNotifications": []}


class _Researcher:
    """Evidence Researcher double that fails with ``code`` and records its subjects."""

    def __init__(self, code="evidence_researcher_output_invalid"):
        self.code = code
        self.subjects = []

    def invoke(self, request):
        self.subjects.append(request["subject"]["value"])
        return outcome(status="failed", issues=[issue(self.code)])


def temperature(evidence_id, mpn, claim):
    return {
        "evidence_id": evidence_id, "subject": identity(mpn), "claim": claim,
        "source_locator": f"https://example.test/{mpn}", "publisher": "DigiKey",
        "retrieved_at": "2026-09-19T00:00:00+00:00", "published_on": None,
        "effective_on": None, "limitations": [],
    }


class _Finder:
    """Alternative Finder double: one candidate per original from ``replacements``.

    ``issues`` are added to every pass, as W4 reports a degraded source or model.
    Each candidate's temperature range is narrower than its original's, so under a
    temperature requirement it fails that check and goes to the near-miss pass.
    """

    def __init__(self, replacements=None, issues=()):
        self.replacements = replacements or {}
        self.issues = list(issues)
        self.first_pass = []
        self.near_miss = []

    def __call__(self, request):
        status = "partial" if self.issues else "complete"
        if request.get("candidates") and request.get("checks"):
            self.near_miss.append(request["original"]["value"])
            ids = [c["candidate_id"] for c in request["candidates"]]
            return outcome(status=status, issues=list(self.issues), value={
                "candidates": request["candidates"],
                "explanations": {i: "Near miss." for i in ids},
                "missing_information": {i: [] for i in ids},
                "unresolved_questions": [],
            })
        original = request["original"]
        self.first_pass.append(original["value"])
        mpn = self.replacements.get(original["value"])
        narrow = [temperature(
            f"ev-{mpn}-temp", mpn, "Operating temperature 0°C to 70°C",
        )] if mpn else []
        candidates = [{
            "candidate_id": f"cand_{mpn}", "original": original,
            "proposed": identity(mpn), "reason": f"{mpn} is a cross.",
            "specifications": narrow, "evidence_ids": [narrow[0]["evidence_id"]],
        }] if mpn else []
        wide = [temperature(
            f"ev-{original['value']}-temp", original["value"],
            "Operating temperature -40°C to 85°C",
        )] if mpn else []
        return outcome(status=status, issues=list(self.issues), evidence=narrow + wide, value={
            "candidates": candidates,
            "explanations": {c["candidate_id"]: c["reason"] for c in candidates},
            "missing_information": {c["candidate_id"]: [] for c in candidates},
            "unresolved_questions": [],
        })


def run_bom(mpns, digikey, finder, *, researcher=None, requirements=()):
    """Run coordinate_bom on a BOM of ``mpns``; ``finder=None`` keeps the default one.

    ``digikey`` is W3's client, or the exception raised when it is built.
    """
    configure_evidence_researcher(researcher or _Researcher())
    client = (
        {"side_effect": digikey} if isinstance(digikey, Exception)
        else {"return_value": digikey}
    )
    finder_argument = {"alternative_finder": finder} if finder else {}
    with TemporaryDirectory() as folder:
        path = Path(folder) / "bom.csv"
        path.write_text(
            "Manufacturer,Manufacturer Part Number,Qty\n"
            + "".join(f"{MAKER},{mpn},1\n" for mpn in mpns),
            encoding="utf-8",
        )
        with mock.patch(
            "bom_scaffold.lifecycle.service._default_digikey_client", **client,
        ):
            return coordinate_bom(str(path), {
                "scope": "replacement", "requirements": list(requirements),
                "source_notes": "",
            }, **finder_argument)


class DigiKeyTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_two_failures_stop_further_digikey_calls(self):
        mpns = [A, B, C, D]
        digikey = _DigiKey(failing=mpns)

        run = run_bom(mpns, digikey, _Finder())

        self.assertEqual(digikey.product_calls, [A, B])
        for part in run["parts"][2:]:
            lifecycle = part["lifecycle"]
            self.assertEqual(lifecycle["status"], "not_attempted")
            (skipped,) = unavailable(lifecycle["issues"])
            self.assertIn("DigiKey", skipped["message"])
            self.assertIn("request limit was reached", skipped["message"])
            self.assertIn("digikey_rate_limited", skipped["message"])
            self.assertEqual(skipped["scope"], f"line:{part['line']['line_id']}")
        self.assertEqual(run["status"], "partial")
        (stopped,) = [i for i in run["issues"] if i["code"] == "service_stopped"]
        self.assertIn("DigiKey", stopped["message"])
        markdown = render_report(run, "markdown")["value"]
        self.assertIn("service_unavailable", markdown)
        self.assertIn("service_stopped", markdown)

    def test_other_services_keep_working_after_digikey_stops(self):
        # The candidates' lifecycle lookups fail; the originals' succeed.
        digikey = _DigiKey(OBSOLETE, failing=["NEW1", "NEW2"])
        finder = _Finder({A: "NEW1", B: "NEW2", C: "NEW3"})

        run = run_bom([A, B, C], digikey, finder, requirements=["temperature_range"])

        self.assertEqual(digikey.product_calls, [A, "NEW1", B, "NEW2"])
        # The near-miss pass needs only the model, so it still runs.
        self.assertEqual(finder.near_miss, [A, B])
        self.assertEqual(finder.first_pass, [A, B])
        self.assertEqual(run["parts"][2]["lifecycle"]["status"], "not_attempted")
        self.assertEqual(run["status"], "partial")

    def test_a_new_run_starts_fresh(self):
        digikey = _DigiKey(failing=[A, B, C])

        run_bom([A, B, C], digikey, _Finder())
        run_bom([A, B, C], digikey, _Finder())

        self.assertEqual(digikey.product_calls, [A, B, A, B])

    def test_change_notice_failures_stop_only_change_notices(self):
        digikey = _DigiKey(
            OBSOLETE,
            pcn_error=DigiKeyError(
                "digikey_rate_limited", "DigiKey's request limit was reached.",
            ),
        )
        finder = _Finder({A: "NEW1", B: "NEW2", C: "NEW3"})

        run = run_bom([A, B, C], digikey, finder)

        self.assertEqual(digikey.pcn_calls, ["NEW1-ND", "NEW2-ND"])
        self.assertEqual(digikey.product_calls, [A, "NEW1", B, "NEW2", C, "NEW3"])
        check = run["parts"][2]["assessments"]["cand_NEW3"]["value"]["lifecycle"]
        self.assertIn("digikey_pcn_skipped", codes(check["issues"]))
        (skipped,) = unavailable(check["issues"])
        self.assertIn("DigiKey change notices", skipped["message"])
        self.assertEqual(run["status"], "partial")


class ModelTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_two_finder_model_failures_skip_the_finder_but_not_digikey(self):
        digikey = _DigiKey(OBSOLETE)
        finder = _Finder(issues=[issue(
            "model_unavailable", "The model endpoint could not be reached.",
        )])

        run = run_bom([A, B, C], digikey, finder)

        self.assertEqual(finder.first_pass, [A, B])
        self.assertEqual(digikey.product_calls, [A, B, C])
        third = run["parts"][2]
        self.assertEqual(third["lifecycle"]["value"]["risk_level"], "High")
        self.assertEqual(third["candidates"]["status"], "not_attempted")
        (skipped,) = unavailable(third["candidates"]["issues"])
        self.assertIn("The model", skipped["message"])
        self.assertIn("could not be reached", skipped["message"])
        self.assertEqual(run["status"], "partial")

    def test_two_researcher_transport_failures_skip_research_and_finder(self):
        statuses = {**OBSOLETE, "NEW1": "Obsolete", "NEW2": "Obsolete"}
        digikey = _DigiKey(statuses)
        researcher = _Researcher("evidence_researcher_transport_failed")
        finder = _Finder({A: "NEW1", B: "NEW2", C: "NEW3"})

        run = run_bom(
            [A, B, C], digikey, finder, researcher=researcher, requirements=["temperature_range"],
        )

        self.assertEqual(researcher.subjects, ["NEW1", "NEW2"])
        # Line 2's near-miss pass came after the second failure.
        self.assertEqual(finder.near_miss, [A])
        self.assertEqual(finder.first_pass, [A, B])
        self.assertIn(C, digikey.product_calls)
        near = unavailable(run["parts"][1]["candidates"]["issues"])
        self.assertEqual(len(near), 1)
        self.assertIn("The model", near[0]["message"])


class NotAnOutageTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_not_found_answers_do_not_stop_digikey(self):
        mpns = [A, B, C, D]
        digikey = _DigiKey(unknown=mpns)

        run = run_bom(mpns, digikey, _Finder())

        self.assertEqual(digikey.product_calls, mpns)
        self.assertNotIn("service_stopped", codes(run["issues"]))
        for part in run["parts"]:
            self.assertEqual(unavailable(part["lifecycle"]["issues"]), [])

    def test_bad_answers_and_missing_configuration_do_not_stop_a_service(self):
        statuses = {**OBSOLETE, "NEW1": "Obsolete", "NEW2": "Obsolete", "NEW3": "Obsolete"}
        digikey = _DigiKey(statuses)
        researcher = _Researcher("evidence_researcher_output_invalid")
        finder = _Finder({A: "NEW1", B: "NEW2", C: "NEW3"}, issues=[
            issue("model_response_invalid"), issue("model_configuration_invalid"),
            issue("nexar_configuration_missing"), issue("digikey_request_failed"),
        ])

        run = run_bom([A, B, C], digikey, finder, researcher=researcher)

        self.assertEqual(finder.first_pass, [A, B, C])
        self.assertEqual(researcher.subjects, ["NEW1", "NEW2", "NEW3"])
        self.assertNotIn("service_stopped", codes(run["issues"]))

    def test_missing_digikey_configuration_does_not_stop_digikey(self):
        missing = DigiKeyError(
            "digikey_configuration_missing", "DIGIKEY_CLIENT_ID is not set.",
        )

        run = run_bom([A, B, C], missing, _Finder())

        for part in run["parts"]:
            issues = part["lifecycle"]["issues"]
            self.assertIn("digikey_configuration_missing", codes(issues))
            self.assertEqual(unavailable(issues), [])
        self.assertNotIn("service_stopped", codes(run["issues"]))


class NexarTests(unittest.TestCase):
    """The default finder: W4's entry point is replaced so its sources can be seen."""

    def tearDown(self):
        configure_evidence_researcher(None)

    def test_two_nexar_failures_withhold_nexar_from_the_finder(self):
        seen = []

        def build_sources(cache):
            return Sources(cache=cache, digikey=object(), nexar=object()), []

        def invoke(request, *, sources, cache):
            seen.append((sources.digikey is not None, sources.nexar is not None))
            failed = [issue("nexar_rate_limited", "Nexar's request limit was reached.")]
            return outcome(status="partial", issues=failed if sources.nexar else [], value={
                "candidates": [], "explanations": {},
                "missing_information": {}, "unresolved_questions": [],
            })

        integration = "bom_scaffold.integration."
        with mock.patch(integration + "build_sources", build_sources), \
                mock.patch(integration + "invoke_alternative_finder", invoke), \
                mock.patch(integration + "W4Cache", lambda: W4Cache(":memory:")):
            run = run_bom([A, B, C], _DigiKey(OBSOLETE), None)

        # DigiKey stays in every pass; Nexar is left out of the third.
        self.assertEqual(seen, [(True, True), (True, True), (True, False)])
        (skipped,) = unavailable(run["parts"][2]["candidates"]["issues"])
        self.assertIn("Nexar", skipped["message"])
        self.assertIn("request limit was reached", skipped["message"])
        (stopped,) = [i for i in run["issues"] if i["code"] == "service_stopped"]
        self.assertTrue(stopped["message"].startswith("Nexar failed twice"))
        self.assertEqual(run["status"], "partial")


class AssembleRunTests(unittest.TestCase):
    def test_a_stopped_service_makes_an_otherwise_complete_run_partial(self):
        stopped = {
            "kind": "operational", "code": "service_stopped",
            "message": "Nexar failed twice in this run.", "scope": "run:r1",
        }
        run = assemble_run("r1", "bom.csv", outcome(value=[]), [], run_issues=[stopped])

        self.assertEqual(run["status"], "partial")
        self.assertIn(stopped, run["issues"])


if __name__ == "__main__":
    unittest.main()
