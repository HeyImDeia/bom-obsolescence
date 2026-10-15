"""Local UI server (#24): upload, background job, progress, saved runs.

Everything runs in-process: the server binds 127.0.0.1 on a free port and the
coordinator is a fake (or the real one with a fake DigiKey client), so no test
reaches the network.
"""
import base64
import json
import re
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from http.client import HTTPConnection
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bom_scaffold.bom import reading as bom_reading
from bom_scaffold.assessment import requirement_options
from bom_scaffold.integration import assemble_run, coordinate_bom
from bom_scaffold.lifecycle import configure_evidence_researcher
from bom_scaffold.lifecycle.service import _default_digikey_client
from bom_scaffold.alternatives.finder import W4_LIVE_FLAG, live_calls_enabled
from bom_scaffold.ui_server import (
    STAGES, RunStore, UploadError, accepted_extensions, configure_research, enable_live_sources,
    safe_filename, start_server,
)
from bom_scaffold.odoo.client import OdooError
from tests.test_integration import _FakeDigiKey, _FakeModelRunner
from tests.test_odoo import UPLOAD, fake_coordinate as odoo_coordinate, odoo_with_bom


ROOT = Path(__file__).resolve().parents[1]


class LiveSourcesTests(unittest.TestCase):
    """Starting the server is the operator's opt-in for W4's network sources (#25)."""

    def test_the_server_opts_in_to_live_replacement_sources(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            enable_live_sources()
            self.assertTrue(live_calls_enabled())

    def test_an_explicit_opt_out_is_kept(self):
        with mock.patch.dict("os.environ", {W4_LIVE_FLAG: "0"}, clear=True):
            enable_live_sources()
            self.assertFalse(live_calls_enabled())
UI = ROOT / "ui"
W2_EXTENSIONS = [ext.lstrip(".") for ext in (*bom_reading.TEXT_DELIMITERS, *bom_reading.SPREADSHEET_EXTENSIONS)]
BOM = b"Manufacturer,Part Number,Qty\nTexas Instruments,OPA2350UA,1\nTexas Instruments,NE555P,2\n"


def fake_run(source, context):
    empty = {"status": "complete", "value": [], "issues": [], "evidence": []}
    run = assemble_run("run_fake", source, empty, [])
    run["context_seen"] = context  # lets a test see what the job passed on
    return run


class FakeCoordinator:
    """Records calls, reports progress and can pause mid-run."""

    def __init__(self, fail=False, hold=False):
        self.calls = []
        self.fail = fail
        self.release = threading.Event()
        if not hold:
            self.release.set()
        self.reached = threading.Event()

    def __call__(self, source, context, *, progress=None):
        self.calls.append((source, context))
        progress("reading", 0, 0)
        progress("identity", 1, 2)
        progress("lifecycle", 1, 2)
        self.reached.set()
        self.release.wait(5)
        if self.fail:
            raise RuntimeError("secret internal detail")
        return fake_run(source, context)


class ServerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.runs = Path(self._tmp.name) / "runs"
        self.coordinator = FakeCoordinator()
        self.server = None

    def tearDown(self):
        if self.server:
            self.server.close()
        self._tmp.cleanup()

    def start(self, coordinator=None, **options):
        self.server = start_server(RunStore(self.runs), coordinator or self.coordinator, port=0, **options)
        self.base = f"http://127.0.0.1:{self.server.port}"

    def request(self, path, body=None, headers=None, method=None):
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        req = Request(self.base + path, data=data, method=method, headers=headers or {})
        if data is not None and "Content-Type" not in (headers or {}):
            req.add_header("Content-Type", "application/json")
        try:
            with urlopen(req, timeout=10) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def get_json(self, path):
        status, _, body = self.request(path)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def upload(self, name="my bom.csv", content=BOM, requirements=None, notes=""):
        return self.request("/api/runs", {
            "filename": name, "content": base64.b64encode(content).decode(),
            "requirements": requirements or [], "notes": notes,
        })

    def wait_for(self, run_id, states=("complete", "failed")):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = self.get_json(f"/api/runs/{run_id}")
            if status["state"] in states:
                return status
            time.sleep(0.02)
        self.fail(f"run {run_id} never reached {states}")


class FileTypeTests(unittest.TestCase):
    def test_accepted_types_come_from_w2(self):
        self.assertEqual(accepted_extensions(), W2_EXTENSIONS)
        self.assertEqual(sorted(W2_EXTENSIONS), sorted(["csv", "tsv", "xlsx", "xlsm", "xls", "xlsb", "ods"]))

    def test_ui_fallback_list_and_file_picker_match_w2(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        found = re.search(r"let EXTS = \[([^\]]*)\]", app)
        self.assertIsNotNone(found, "app.js keeps a fallback EXTS list for mock mode")
        self.assertEqual(re.findall(r'"(\w+)"', found.group(1)), W2_EXTENSIONS)
        html = (UI / "index.html").read_text(encoding="utf-8")
        accept = re.search(r'id="file" accept="([^"]*)"', html).group(1)
        self.assertEqual(accept.split(","), ["." + ext for ext in W2_EXTENSIONS])

    def test_ui_fallback_requirements_match_w5(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        found = re.search(r"let REQUIREMENTS = \[(.*?)\];", app, re.DOTALL)
        self.assertIsNotNone(found, "app.js keeps a fallback REQUIREMENTS list for mock mode")
        pairs = re.findall(r'\{ key: "([^"]*)", label: "([^"]*)" \}', found.group(1))
        self.assertEqual([{"key": k, "label": l} for k, l in pairs], requirement_options())
        self.assertNotIn("SUGGESTIONS", app)
        self.assertNotIn("Available from at least one distributor", app)

    def test_ui_keeps_candidates_from_a_partial_search_visible(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        self.assertIn('c.status === "partial" && (c.value || []).length', app)
        self.assertIn('c.status === "partial" ? "search partial" : ""', app)
        self.assertIn('The search partially completed; the candidates found are shown below.', app)

    def test_ui_has_no_scope_selector(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        app = (UI / "app.js").read_text(encoding="utf-8")
        self.assertNotIn('id="scope"', html)
        self.assertNotIn("<legend>Scope</legend>", html)
        self.assertNotIn("SCOPES", app)
        self.assertNotIn('name="scope"', app)


class ResearchSetupTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)
        _default_digikey_client.cache_clear()

    def test_research_stays_off_without_digikey_settings(self):
        _default_digikey_client.cache_clear()
        with mock.patch.dict("os.environ", {"DIGIKEY_CLIENT_ID": ""}), \
                mock.patch("bom_scaffold.clients.digikey.load_environment"):
            self.assertIn("Evidence Researcher off", configure_research())

    def test_research_is_switched_on_from_the_settings(self):
        _default_digikey_client.cache_clear()
        settings = {"DIGIKEY_CLIENT_ID": "id", "DIGIKEY_CLIENT_SECRET": "secret", "DIGIKEY_ACCOUNT_ID": "account",
                    "NIMBLE_BASE_URL": "http://127.0.0.1:11434", "NIMBLE_MODEL": "nimble-test",
                    "VLLM_MODEL": "Qwen/Qwen3-8B-AWQ"}
        with mock.patch.dict("os.environ", settings), \
                mock.patch("bom_scaffold.clients.digikey.load_environment"), \
                mock.patch("bom_scaffold.clients.model_client.load_environment"), \
                mock.patch("bom_scaffold.ui_server.configure_evidence_researcher") as configure:
            self.assertEqual(configure_research(), "Evidence Researcher on: nimble-test at http://127.0.0.1:11434")
        from bom_scaffold.lifecycle.nimble_researcher import NimbleResearcher
        self.assertIsInstance(configure.call_args.args[0], NimbleResearcher)
        self.assertEqual(configure.call_args.args[0].ask.model, "nimble-test")

    def test_bad_nimble_settings_clear_a_previously_installed_runner(self):
        from bom_scaffold.lifecycle import invoke_evidence_researcher
        configure_evidence_researcher(_FakeModelRunner())
        with mock.patch("bom_scaffold.ui_server._default_digikey_client"), \
                mock.patch.dict("os.environ", {"NIMBLE_TIMEOUT_SECONDS": "invalid"}), \
                mock.patch("bom_scaffold.clients.model_client.load_environment"):
            self.assertIn("Evidence Researcher off", configure_research())
        request = {"subject": {"kind": "mpn", "value": "NE555P", "namespace": "Texas Instruments"},
                   "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
                   "known_evidence": [], "questions": ["What is the lifecycle status?"]}
        self.assertEqual(invoke_evidence_researcher(request)["issues"][-1]["code"],
                         "evidence_researcher_not_configured")


class SafeNameTests(unittest.TestCase):
    def test_keeps_a_plain_name(self):
        self.assertEqual(safe_filename("My BOM (rev 2).xlsx"), "My BOM (rev 2).xlsx")

    def test_strips_folders_and_traversal(self):
        for raw in ("../../evil.csv", "..\\..\\evil.csv", "C:\\temp\\evil.csv", "/etc/evil.csv"):
            with self.subTest(raw=raw):
                self.assertEqual(safe_filename(raw), "evil.csv")

    def test_replaces_odd_characters_and_hidden_prefix(self):
        self.assertEqual(safe_filename('.a<b>:"c|?*.CSV'), "a_b___c___.csv")

    def test_reserved_windows_names_are_prefixed(self):
        self.assertEqual(safe_filename("con.csv"), "_con.csv")

    def test_extension_must_be_a_w2_type(self):
        for raw in ("bom.json", "bom", "run.json", "report.html", "bom.csv.exe", ""):
            with self.subTest(raw=raw), self.assertRaises(UploadError) as caught:
                safe_filename(raw)
            self.assertEqual(caught.exception.status, 400)

    def test_long_names_keep_their_extension(self):
        name = safe_filename("x" * 500 + ".ods")
        self.assertTrue(name.endswith(".ods"))
        self.assertLessEqual(len(name), 120)


class RunStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name) / "runs"

    def tearDown(self):
        self._tmp.cleanup()

    def test_create_saves_the_upload_in_its_own_folder(self):
        store = RunStore(self.root)
        run_id = store.create("../bom.csv", BOM, ["Same package"], "lab")
        folder = self.root / run_id
        self.assertEqual((folder / "bom.csv").read_bytes(), BOM)
        request = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request["requirements"], ["Same package"])
        self.assertEqual(request["notes"], "lab")
        self.assertEqual(store.status(run_id)["state"], "queued")

    def test_unknown_or_unsafe_ids_are_not_found(self):
        store = RunStore(self.root)
        store.create("bom.csv", BOM, [], "")
        for run_id in ("..", "../runs", "x/y", "", "20260919-000000-000000-zzzz", "a" * 300):
            with self.subTest(run_id=run_id):
                self.assertIsNone(store.status(run_id))
                self.assertIsNone(store.result(run_id))
                self.assertIsNone(store.report(run_id))

    def test_unfinished_runs_from_an_earlier_server_are_marked_interrupted(self):
        store = RunStore(self.root)
        run_id = store.create("bom.csv", BOM, [], "")
        store.mark(run_id, "running")
        again = RunStore(self.root)
        self.assertEqual(again.status(run_id)["state"], "interrupted")

    def test_progress_never_returns_to_an_earlier_ui_stage(self):
        store = RunStore(self.root)
        run_id = store.create("bom.csv", BOM, [], "")
        store.mark(run_id, "running")
        for step in ("reading", "identity", "lifecycle", "research", "candidates", "lifecycle"):
            store.progress(run_id, step, 1, 2)
        self.assertEqual(store.status(run_id)["stage"], 4)

    def test_progress_reports_the_current_step_and_lines_at_risk(self):
        store = RunStore(self.root)
        run_id = store.create("bom.csv", BOM, [], "")
        store.mark(run_id, "running")
        for step, line in (("identity", 1), ("lifecycle", 1), ("candidates", 1), ("candidates", 1),
                           ("identity", 2), ("lifecycle", 2), ("identity", 3), ("lifecycle", 3),
                           ("candidates", 3), ("identity", 4)):
            store.progress(run_id, step, line, 5)
        status = store.status(run_id)
        self.assertEqual(status["stage"], 4)
        self.assertEqual(status["current_stage"], 1)
        self.assertEqual((status["done"], status["total"], status["flagged"]), (4, 5, 2))
        store.start_report(run_id)
        self.assertEqual(store.status(run_id)["current_stage"], 5)

    def test_list_is_newest_first_and_skips_stray_folders(self):
        store = RunStore(self.root)
        first = store.create("a.csv", BOM, [], "")
        second = store.create("b.csv", BOM, [], "")
        (self.root / "not-a-run").mkdir()
        ids = [item["run_id"] for item in store.list()]
        self.assertEqual(ids, sorted([first, second], reverse=True))


class ServerTests(ServerCase):
    def test_upload_progress_result_and_report(self):
        self.coordinator = FakeCoordinator(hold=True)
        self.start()
        status, _, body = self.upload(requirements=["Same package"], notes="From the lab.")
        self.assertEqual(status, 202, body)
        run_id = json.loads(body)["run_id"]

        self.assertTrue(self.coordinator.reached.wait(5))
        live = self.get_json(f"/api/runs/{run_id}")
        self.assertEqual(live["state"], "running")
        self.assertEqual(live["stage"], 2)
        self.assertEqual(live["stages"], ["done", "active", "active", "pending", "pending", "pending"])
        self.assertEqual(live["detail"], "Part 1 of 2")
        self.assertEqual(len(live["stages"]), len(STAGES))
        self.coordinator.release.set()

        done = self.wait_for(run_id)
        self.assertEqual(done["state"], "complete", done)
        self.assertEqual(done["stages"], ["done", "done", "done", "skipped", "skipped", "done"])
        self.assertEqual(done["filename"], "my bom.csv")

        source, context = self.coordinator.calls[0]
        self.assertEqual(Path(source), self.runs / run_id / "my bom.csv")
        self.assertEqual(context, {"scope": "replacement", "requirements": ["Same package"],
                                   "source_notes": "From the lab."})

        result = self.get_json(f"/api/runs/{run_id}/result")
        self.assertEqual(result["run"]["run_id"], "run_fake")
        self.assertEqual(result["meta"]["run_id"], run_id)
        status, headers, report = self.request(f"/api/runs/{run_id}/report")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertIn(b"<html", report)
        for name in ("my bom.csv", "run.json", "report.html", "request.json", "status.json"):
            self.assertTrue((self.runs / run_id / name).is_file(), name)

    def test_failed_run_reports_a_safe_message(self):
        self.start(FakeCoordinator(fail=True))
        run_id = json.loads(self.upload()[2])["run_id"]
        done = self.wait_for(run_id)
        self.assertEqual(done["state"], "failed")
        self.assertNotIn("secret", done["error"])
        status, _, _ = self.request(f"/api/runs/{run_id}/result")
        self.assertEqual(status, 404)

    def test_runs_are_listed_and_reopen_after_a_restart(self):
        self.start()
        run_id = json.loads(self.upload()[2])["run_id"]
        self.wait_for(run_id)
        self.server.close()
        self.start(FakeCoordinator())
        listed = self.get_json("/api/runs")["runs"]
        self.assertEqual([item["run_id"] for item in listed], [run_id])
        self.assertEqual(listed[0]["state"], "complete")
        self.assertEqual(self.get_json(f"/api/runs/{run_id}/result")["run"]["run_id"], "run_fake")

    def test_config_lists_w2_types_and_the_size_cap(self):
        self.start(max_upload_bytes=1234)
        config = self.get_json("/api/config")
        self.assertEqual(config["extensions"], W2_EXTENSIONS)
        self.assertEqual(config["max_bytes"], 1234)
        self.assertEqual(config["stages"], list(STAGES))
        self.assertEqual(config["requirements"], requirement_options())

    def test_rejected_uploads(self):
        self.start(max_upload_bytes=100)
        cases = [
            ("wrong type", self.upload(name="bom.json"), 400),
            ("too large", self.upload(content=b"x" * 101), 413),
            ("empty", self.upload(content=b""), 400),
            ("not json", self.request("/api/runs", b"{nope"), 400),
            ("bad base64", self.request("/api/runs", {"filename": "a.csv", "content": "***"}), 400),
            ("bad requirements", self.request("/api/runs", {
                "filename": "a.csv", "content": "YQ==", "requirements": "Same package"}), 400),
            ("form post", self.request("/api/runs", b"a=b", {"Content-Type": "application/x-www-form-urlencoded"}), 415),
        ]
        for label, (status, _, body), expected in cases:
            with self.subTest(label):
                self.assertEqual(status, expected, body)
                self.assertIn("error", json.loads(body))
        self.assertEqual(self.coordinator.calls, [])
        self.assertFalse(any(self.runs.iterdir()) if self.runs.exists() else False)

    def test_oversized_body_is_refused_before_reading(self):
        self.start(max_upload_bytes=100)
        connection = HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        try:
            # Claim a huge body but send none: the answer must not wait for it.
            connection.putrequest("POST", "/api/runs")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(10**9))
            connection.endheaders()
            self.assertEqual(connection.getresponse().status, 413)
        finally:
            connection.close()

    def test_traversal_and_unknown_paths_are_not_found(self):
        self.start()
        for path in ("/api/runs/..%2F..%2FREADME.md", "/api/runs/../../README.md/result",
                     "/..%2Fbom_scaffold%2Fsettings.py", "/../README.md", "/api/nothing",
                     "/api/runs/20260919-000000-000000-beef"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_foreign_host_header_is_refused(self):
        self.start()
        status, _, _ = self.request("/api/config", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_serves_the_ui(self):
        self.start()
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn(b"app.js", body)
        status, headers, _ = self.request("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])

    def test_binds_loopback_only(self):
        self.start()
        self.assertEqual(self.server.httpd.server_address[0], "127.0.0.1")


class RealCoordinatorTests(ServerCase):
    def tearDown(self):
        configure_evidence_researcher(None)
        super().tearDown()

    def test_real_coordinate_bom_with_fake_digikey(self):
        configure_evidence_researcher(_FakeModelRunner())
        with mock.patch("bom_scaffold.lifecycle.service._default_digikey_client",
                        return_value=_FakeDigiKey()):
            self.start(coordinate_bom)
            run_id = json.loads(self.upload()[2])["run_id"]
            done = self.wait_for(run_id)
        self.assertEqual(done["state"], "complete", done)
        self.assertEqual(done["stages"], ["done", "done", "done", "done", "skipped", "done"])
        self.assertEqual(done["line_count"], 2)
        run = self.get_json(f"/api/runs/{run_id}/result")["run"]
        self.assertEqual([p["lifecycle"]["value"]["lifecycle_label"] for p in run["parts"]], ["ACTIVE", "ACTIVE"])
        self.assertEqual(run["parts"][0]["line"]["source_file"], "my bom.csv")
        report = self.request(f"/api/runs/{run_id}/report")[2].decode()
        self.assertIn("OPA2350UA", report)


class ProgressHookTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_coordinate_bom_reports_each_step(self):
        events = []
        configure_evidence_researcher(_FakeModelRunner())
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bom.csv"
            path.write_bytes(BOM)
            with mock.patch("bom_scaffold.lifecycle.service._default_digikey_client",
                            return_value=_FakeDigiKey()):
                coordinate_bom(str(path), {"scope": "", "requirements": [], "source_notes": ""},
                               progress=lambda *event: events.append(event))
        self.assertEqual(events, [
            ("reading", 0, 0),
            ("identity", 1, 2), ("lifecycle", 1, 2), ("research", 1, 2),
            ("identity", 2, 2), ("lifecycle", 2, 2), ("research", 2, 2),
        ])


if __name__ == "__main__":
    unittest.main()


class SendToOdooTests(ServerCase):
    """POST /api/runs/<id>/odoo: a finished upload goes to Odoo as a BOM."""

    def start_with_odoo(self, coordinator=odoo_coordinate):
        self.odoo = odoo_with_bom()
        self.start(coordinator, odoo=lambda: self.odoo)

    def send(self, run_id):
        return self.request(f"/api/runs/{run_id}/odoo", b"", method="POST")

    def test_a_finished_upload_is_sent_and_its_result_links_to_odoo(self):
        self.start_with_odoo()
        run_id = json.loads(self.upload(content=UPLOAD)[2])["run_id"]
        self.assertEqual(self.wait_for(run_id)["state"], "complete")
        self.assertIsNone(self.get_json(f"/api/runs/{run_id}/result")["meta"]["odoo"])

        status, _, body = self.send(run_id)
        self.assertEqual(status, 200, body)
        sent = json.loads(body)
        self.assertEqual(self.odoo.records["mrp.bom"][sent["bom_id"]]["code"], f"UPLOAD-{run_id}")
        self.assertEqual((sent["pushed"]["products_updated"], sent["rows_skipped"]), (3, 1))
        self.assertEqual(self.get_json(f"/api/runs/{run_id}/result")["meta"]["odoo"],
                         {"bom_id": sent["bom_id"], "bom_name": sent["bom_name"], "bom_url": sent["bom_url"]})
        self.assertEqual(json.loads(self.send(run_id)[2])["bom_id"], sent["bom_id"])

    def test_odoo_settings_problems_come_back_as_a_message(self):
        def unconfigured():
            raise OdooError("odoo_not_configured", "ODOO_URL is not configured.")
        self.start(odoo_coordinate, odoo=unconfigured)
        run_id = json.loads(self.upload(content=UPLOAD)[2])["run_id"]
        self.wait_for(run_id)
        status, _, body = self.send(run_id)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "Odoo: ODOO_URL is not configured.")

    def test_only_a_finished_run_can_be_sent(self):
        self.coordinator = FakeCoordinator(hold=True)
        self.start_with_odoo(self.coordinator)
        run_id = json.loads(self.upload()[2])["run_id"]
        self.assertTrue(self.coordinator.reached.wait(5))
        self.assertEqual(self.send(run_id)[0], 409)
        self.coordinator.release.set()
        self.assertEqual(self.send("20260101-000000-000000-0000")[0], 404)
        self.assertEqual(self.send("..")[0], 404)

    def test_config_says_whether_odoo_is_set_up(self):
        self.start()
        settings = {"ODOO_URL": "https://odoo.test", "ODOO_DB": "db", "ODOO_USER": "me", "ODOO_API_KEY": "k"}
        with mock.patch.dict("os.environ", settings):
            self.assertTrue(self.get_json("/api/config")["odoo"])
        with mock.patch.dict("os.environ", dict(settings, ODOO_API_KEY="")):
            self.assertFalse(self.get_json("/api/config")["odoo"])
