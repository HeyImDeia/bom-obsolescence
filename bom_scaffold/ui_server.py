"""Local web server for the UI (#24): upload a BOM, run it, reopen saved runs.

    python -m bom_scaffold.ui_server            # then open http://127.0.0.1:8765/

Standard library only. It binds 127.0.0.1 and refuses other Host headers, so
nothing outside this computer can reach it. One run at a time goes through
``coordinate_bom`` on a background thread (the coordinator keeps one shared
DigiKey client and model, so runs never overlap); the UI asks for progress
every 2 seconds. Each run gets its own folder under the runs directory (default
``runs/`` at the repository root, ignored by git) holding the uploaded BOM,
``request.json``, ``status.json``, ``run.json`` and ``report.html``. Old runs
are kept and listed.

API (JSON unless noted):
    GET  /api/config              accepted file types (from W2), size cap, stages,
                                  requirements [{key, label}] (from W5)
    POST /api/runs                {filename, content (base64), requirements, notes};
                                  requirements are W5 keys or free text (not
                                  checked automatically)
    GET  /api/runs                saved runs, newest first
    GET  /api/runs/<id>           state and progress of one run
    GET  /api/runs/<id>/result    {meta, run}: the saved RunResult
    GET  /api/runs/<id>/report    the HTML report (text/html)
    POST /api/runs/<id>/odoo      send a finished run to Odoo as a BOM with its
                                  findings (see odoo/upload.py); answers what was sent
Everything else is a file from ui/.
"""
from __future__ import annotations

import argparse
import base64
import functools
import binascii
import json
import mimetypes
import os
import re
import sys
import threading
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from .alternatives.finder import W4_LIVE_FLAG
from .assessment import requirement_options
from .bom.reading import SPREADSHEET_EXTENSIONS, TEXT_DELIMITERS
from .contracts import AssessmentContext, RunResult
from .clients.digikey import DigiKeyError
from .integration import Progress, coordinate_bom
from .lifecycle import configure_evidence_researcher
from .lifecycle.nimble_researcher import NimbleResearcher
from .lifecycle.service import _default_digikey_client
from .lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources
from .clients.model_client import DecisionModelClient, ModelClientError
from .odoo.client import OdooClient, OdooError
from .odoo.upload import send_run, sent_to
from .reporting import render_report
from .settings import SettingsError, load_environment

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = REPO_ROOT / "ui"
DEFAULT_RUNS_DIR = REPO_ROOT / "runs"
DEFAULT_PORT = 8765
HOST = "127.0.0.1"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_REQUIREMENTS = 50
MAX_REQUIREMENT_CHARS = 300
MAX_NOTES_CHARS = 4000
MAX_NAME_CHARS = 120
# The UI's six stages, in order. The coordinator's progress steps map onto the
# first four; replacement discovery is not part of coordinate_bom yet, so that
# stage shows as skipped; the server builds the report itself.
STAGES = (
    "Reading the file",
    "Preparing part identities",
    "Looking up lifecycle status",
    "Researching gaps and conflicts",
    "Finding replacement candidates",
    "Running checks and building the report",
)
_STEP_STAGE = {"reading": 0, "identity": 1, "lifecycle": 2, "research": 3, "candidates": 4}
_PER_PART = (1, 2, 3)
_REPORT_STAGE = 5
_FINISHED = frozenset({"complete", "failed", "interrupted"})
_RUN_ID = re.compile(r"\d{8}-\d{6}-\d{6}-[0-9a-f]{4}")
_SEND_TO_ODOO = re.compile(r"/api/runs/([^/]+)/odoo")
# What the operator can fix in the settings or in Odoo; anything else is Odoo failing.
_ODOO_SETUP_ERRORS = frozenset({"odoo_not_configured", "odoo_setup_outdated", "odoo_nothing_to_send"})
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9 ._()\-]")
_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(10)} | {f"lpt{i}" for i in range(10)}
)

Coordinate = Callable[..., RunResult]
OdooFactory = Callable[[], OdooClient]


def odoo_configured() -> bool:
    return all(os.environ.get(name, "").strip()
               for name in ("ODOO_URL", "ODOO_DB", "ODOO_USER", "ODOO_API_KEY"))


class UploadError(Exception):
    """A rejected request, with the HTTP status and a message safe to show."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def accepted_extensions() -> list[str]:
    """W2's readable file types, without dots, in W2's own order."""
    return [ext.lstrip(".") for ext in (*TEXT_DELIMITERS, *SPREADSHEET_EXTENSIONS)]


def safe_filename(raw: str) -> str:
    """A plain file name for the upload: no folders, odd characters or other types."""
    name = re.split(r"[\\/]", str(raw))[-1].strip()
    name = _UNSAFE_CHARS.sub("_", name).lstrip(". ")
    stem, dot, ext = name.rpartition(".")
    if not dot or ext.lower() not in accepted_extensions():
        allowed = ", ".join("." + e for e in accepted_extensions())
        raise UploadError(400, f"Only these file types can be read: {allowed}.")
    ext = ext.lower()
    stem = stem.rstrip(". ")[: MAX_NAME_CHARS - len(ext) - 2] or "bom"
    if stem.split(".")[0].lower() in _RESERVED:
        stem = "_" + stem
    return f"{stem}.{ext}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, value: Any) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class RunStore:
    """Run folders on disk plus the live progress of the run in this process."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._live: dict[str, dict[str, Any]] = {}
        self._last = datetime.min.replace(tzinfo=timezone.utc)
        for run_id in self._ids():
            saved = _read_json(self.root / run_id / "status.json") or {}
            if saved.get("state") not in _FINISHED:
                self.mark(run_id, "interrupted",
                          error="The server stopped before this run finished. Upload the file again.")

    def _ids(self) -> list[str]:
        return sorted((p.name for p in self.root.iterdir() if p.is_dir() and _RUN_ID.fullmatch(p.name)),
                      reverse=True)

    def folder(self, run_id: str) -> Path | None:
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            return None
        folder = self.root / run_id
        return folder if (folder / "request.json").is_file() else None

    def create(self, filename: str, content: bytes, requirements: list[str], notes: str) -> str:
        name = safe_filename(filename)
        with self._lock:  # ids sort in creation order, even within one clock tick
            self._last = max(datetime.now(timezone.utc), self._last + timedelta(microseconds=1))
            run_id = f"{self._last:%Y%m%d-%H%M%S-%f}-{uuid4().hex[:4]}"
        folder = self.root / run_id
        folder.mkdir()
        (folder / name).write_bytes(content)
        _write_json(folder / "request.json", {
            "run_id": run_id, "filename": name, "created_at": _now(),
            "requirements": requirements, "notes": notes,
        })
        self.mark(run_id, "queued")
        return run_id

    def request(self, run_id: str) -> dict[str, Any] | None:
        folder = self.folder(run_id)
        return _read_json(folder / "request.json") if folder else None

    def mark(self, run_id: str, state: str, **fields: Any) -> None:
        """Record a state change on disk; progress in between stays in memory."""
        status = {"state": state, "updated_at": _now(), **fields}
        _write_json(self.root / run_id / "status.json", status)
        with self._lock:
            if state in _FINISHED:
                self._live.pop(run_id, None)
            else:
                self._live.setdefault(run_id, _progress_state()).update(status)

    def progress(self, run_id: str, step: str, done: int, total: int) -> None:
        stage = _STEP_STAGE.get(step)
        if stage is None:
            return
        with self._lock:
            live = self._live.setdefault(run_id, _progress_state())
            live.update(stage=max(stage, live["stage"] or 0), current=stage, done=done, total=total)
            live["seen"].add(stage)
            if step == "candidates":  # only High and Medium risk parts get a replacement search
                live["flagged"].add(done)

    def start_report(self, run_id: str) -> list[int]:
        """Move the live run to the report stage; return the stages it went through."""
        with self._lock:
            live = self._live.setdefault(run_id, _progress_state())
            live["stage"] = live["current"] = _REPORT_STAGE
            return sorted(live["seen"])

    def status(self, run_id: str) -> dict[str, Any] | None:
        request = self.request(run_id)
        if request is None:
            return None
        with self._lock:
            live = self._live.get(run_id)
            live = dict(live, seen=set(live["seen"]), flagged=set(live["flagged"])) if live else None
        saved = live or _read_json(self.root / run_id / "status.json") or {"state": "interrupted"}
        return _describe(request, saved)

    def list(self) -> list[dict[str, Any]]:
        return [status for status in map(self.status, self._ids()) if status is not None]

    def save(self, run_id: str, run: RunResult, report: str | None) -> None:
        folder = self.root / run_id
        _write_json(folder / "run.json", run)
        if report is not None:
            (folder / "report.html").write_text(report, encoding="utf-8")

    def result(self, run_id: str) -> Any:
        folder = self.folder(run_id)
        return _read_json(folder / "run.json") if folder else None

    def report(self, run_id: str) -> str | None:
        folder = self.folder(run_id)
        if folder is None or not (folder / "report.html").is_file():
            return None
        return (folder / "report.html").read_text(encoding="utf-8")


def _progress_state() -> dict[str, Any]:
    return {"stage": None, "current": None, "done": 0, "total": 0, "seen": set(), "flagged": set()}


def _stage_marks(state: str, stage: int | None, seen: set[int]) -> list[str]:
    """pending / active / done / skipped for each UI stage."""
    if state == "complete":
        return ["done" if i in seen or i == _REPORT_STAGE else "skipped" for i in range(len(STAGES))]
    if stage is None:
        return ["pending"] * len(STAGES)
    marks = []
    for i in range(len(STAGES)):
        if stage in _PER_PART and i in _PER_PART and (i in seen or i == stage):
            marks.append("active")  # every part goes through these three in turn
        elif i == stage:
            marks.append("active")
        elif i < stage:
            marks.append("done" if i in seen else "skipped")
        else:
            marks.append("pending")
    return marks


def _describe(request: dict[str, Any], saved: dict[str, Any]) -> dict[str, Any]:
    state = saved.get("state", "interrupted")
    stage = saved.get("stage")
    done, total = saved.get("done", 0), saved.get("total", 0)
    seen = set(saved.get("seen", ())) or set(saved.get("stages_seen", ()))
    detail = ""
    if state == "queued":
        detail = "Waiting to start (runs go one at a time)."
    elif stage in _PER_PART and total:
        detail = f"Part {done} of {total}"
    fraction = {"complete": 1.0}.get(state, 0.0)
    if state == "running" and stage is not None:
        if stage in _PER_PART and total:
            fraction = 0.1 + 0.8 * (done - 1 + _PER_PART.index(stage) / 3) / total
        else:
            fraction = {0: 0.05, 4: 0.9, 5: 0.95}.get(stage, 0.1)
    return {
        "run_id": request["run_id"],
        "filename": request["filename"],
        "created_at": request["created_at"],
        "requirements": request.get("requirements", []),
        "notes": request.get("notes", ""),
        "state": state,
        "stage": len(STAGES) if state == "complete" else stage,
        "stages": _stage_marks(state, stage, seen),
        # For the loading scene: the step the run is on now (it can go back to an earlier
        # stage for the next part), the line being checked, and how many lines were at risk.
        "current_stage": saved.get("current") if state == "running" else None,
        "done": done,
        "total": total,
        "flagged": len(saved.get("flagged", ())),
        "detail": detail,
        "fraction": round(fraction, 3),
        "error": saved.get("error"),
        "run_status": saved.get("run_status"),
        "line_count": saved.get("line_count"),
        "has_report": saved.get("has_report", False),
    }


class JobRunner:
    """Runs one BOM at a time on a background thread."""

    def __init__(self, store: RunStore, coordinate: Coordinate, log: bool = True) -> None:
        self.store = store
        self.coordinate = coordinate
        self.log = log
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bom-run")

    def submit(self, run_id: str) -> None:
        self._pool.submit(self._run, run_id)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def run_now(self, run_id: str) -> None:
        """Run a queued job on the calling thread, for command-line callers."""
        self._run(run_id)

    def _run(self, run_id: str) -> None:
        store = self.store
        request = store.request(run_id) or {}
        folder = store.root / run_id
        context = AssessmentContext(
            scope="replacement",
            requirements=list(request.get("requirements", [])),
            source_notes=request.get("notes", ""),
        )
        store.mark(run_id, "running")

        def progress(step: str, done: int, total: int) -> None:
            store.progress(run_id, step, done, total)

        hook: Progress = progress
        try:
            run = self.coordinate(str(folder / request["filename"]), context, progress=hook)
            seen = store.start_report(run_id)
            rendered = render_report(run, "html")
            report = rendered["value"] if rendered["status"] == "complete" else None
            store.save(run_id, run, report if isinstance(report, str) else None)
            store.mark(run_id, "complete", run_status=run.get("status"),
                       line_count=len(run.get("parts", [])), has_report=report is not None,
                       stages_seen=seen)
        except Exception as exc:  # the job must always end in a saved state
            if self.log:
                traceback.print_exc(file=sys.stderr)
            store.mark(run_id, "failed", error=(
                f"The run stopped with an unexpected {type(exc).__name__}. "
                "Details are in the server window."
            ))


class _Handler(BaseHTTPRequestHandler):
    server_version = "BomObsolescenceUI/1"
    app: "UiServer"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib name)
        # Progress polls every 2 seconds would drown out everything else.
        if self.app.log_requests and not (self.command == "GET" and self.path.startswith("/api/runs/")):
            super().log_message(format, *args)

    def _host_ok(self) -> bool:
        port = self.app.port
        allowed = {f"{HOST}:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() in allowed:
            return True
        self._send_json(403, {"error": "This server only answers requests addressed to this computer."})
        return False

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _not_found(self) -> None:
        self._send_json(404, {"error": "Not found."})

    def do_GET(self) -> None:  # noqa: N802 (stdlib name)
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        if path == "/api/config":
            self._send_json(200, {
                "extensions": accepted_extensions(),
                "max_bytes": self.app.max_upload_bytes,
                "stages": list(STAGES),
                "requirements": requirement_options(),
                "poll_seconds": 2,
                "odoo": odoo_configured(),
            })
            return
        if path == "/api/runs":
            self._send_json(200, {"runs": self.app.store.list()})
            return
        if path.startswith("/api/"):
            self._api_run(path)
            return
        self._static(path)

    def _api_run(self, path: str) -> None:
        parts = path.split("/")  # ["", "api", "runs", id, (what)]
        if len(parts) not in (4, 5) or parts[2] != "runs":
            self._not_found()
            return
        store, run_id = self.app.store, parts[3]
        what = parts[4] if len(parts) == 5 else ""
        status = store.status(run_id)
        if status is None:
            self._not_found()
        elif what == "":
            self._send_json(200, status)
        elif what == "result":
            run = store.result(run_id) if status["state"] == "complete" else None
            if run is None:
                self._not_found()
            else:
                meta = dict(status, odoo=sent_to(store.folder(run_id)))
                self._send_json(200, {"meta": meta, "run": run})
        elif what == "report":
            report = store.report(run_id)
            if report is None:
                self._not_found()
            else:
                self._send(200, report.encode("utf-8"), "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                })
        else:
            self._not_found()

    def _static(self, path: str) -> None:
        relative = unquote(path).lstrip("/") or "index.html"
        root = self.app.ui_dir.resolve()
        try:
            target = (root / relative).resolve()
        except (OSError, ValueError):
            self._not_found()
            return
        if not target.is_relative_to(root) or not target.is_file():
            self._not_found()
            return
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind.endswith("javascript"):
            kind += "; charset=utf-8"
        self._send(200, target.read_bytes(), kind)

    def do_POST(self) -> None:  # noqa: N802 (stdlib name)
        if not self._host_ok():
            return
        path = urlsplit(self.path).path
        sending = _SEND_TO_ODOO.fullmatch(path)
        if sending:
            self._send_to_odoo(sending.group(1))
            return
        if path != "/api/runs":
            self._not_found()
            return
        try:
            run_id = self._accept_upload()
        except UploadError as error:
            self.close_connection = True
            self._send_json(error.status, {"error": error.message})
            return
        self.app.jobs.submit(run_id)
        self._send_json(202, {"run_id": run_id})

    def _send_to_odoo(self, run_id: str) -> None:
        store = self.app.store
        status = store.status(run_id)
        if status is None:
            self._not_found()
            return
        run = store.result(run_id) if status["state"] == "complete" else None
        if run is None:
            self._send_json(409, {"error": "Only a finished run can be sent to Odoo."})
            return
        try:
            with self.app.odoo_lock:  # two clicks must not make two BOMs
                sent = send_run(self.app.odoo(), store.root / run_id, run_id, run,
                                status["filename"], store.report(run_id))
        except OdooError as error:
            self._send_json(400 if error.code in _ODOO_SETUP_ERRORS else 502,
                            {"error": f"Odoo: {error}", "code": error.code})
            return
        self._send_json(200, sent)

    def _accept_upload(self) -> str:
        cap = self.app.max_upload_bytes
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise UploadError(415, "Send the upload as JSON.")
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise UploadError(411, "The upload has no length.") from None
        # base64 grows the file by a third; the rest is requirements and notes.
        if length < 0 or length > (cap + 2) // 3 * 4 + 256 * 1024:
            raise UploadError(413, "The file is larger than the upload limit.")
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise UploadError(400, "The upload is not valid JSON.") from None
        if not isinstance(body, dict):
            raise UploadError(400, "The upload is not valid JSON.")
        filename = body.get("filename")
        encoded = body.get("content")
        requirements = body.get("requirements", [])
        notes = body.get("notes", "")
        if not isinstance(filename, str) or not isinstance(encoded, str):
            raise UploadError(400, "The upload needs a file name and file content.")
        safe_filename(filename)  # reject the type before decoding anything
        if (not isinstance(requirements, list) or len(requirements) > MAX_REQUIREMENTS
                or not all(isinstance(r, str) and len(r) <= MAX_REQUIREMENT_CHARS for r in requirements)):
            raise UploadError(400, f"Requirements must be a list of at most {MAX_REQUIREMENTS} short texts.")
        if not isinstance(notes, str) or len(notes) > MAX_NOTES_CHARS:
            raise UploadError(400, f"Notes must be text of at most {MAX_NOTES_CHARS} characters.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise UploadError(400, "The file content could not be decoded.") from None
        if not content:
            raise UploadError(400, "The file is empty.")
        if len(content) > cap:
            raise UploadError(413, "The file is larger than the upload limit.")
        requirements = [r.strip() for r in requirements if r.strip()]
        return self.app.store.create(filename, content, requirements, notes.strip())


class UiServer:
    """The HTTP server, its run store and its job thread, started together."""

    def __init__(self, store: RunStore, coordinate: Coordinate, port: int,
                 ui_dir: Path, max_upload_bytes: int, log_requests: bool,
                 odoo: OdooFactory = OdooClient.from_environment) -> None:
        self.store = store
        self.odoo = odoo
        self.odoo_lock = threading.Lock()
        self.log_requests = log_requests
        self.jobs = JobRunner(store, coordinate, log=log_requests)
        self.ui_dir = Path(ui_dir)
        self.max_upload_bytes = max_upload_bytes
        handler = type("Handler", (_Handler,), {"app": self})
        self.httpd = ThreadingHTTPServer((HOST, port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="ui-server", daemon=True)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.jobs.close()


def start_server(store: RunStore, coordinate: Coordinate = coordinate_bom, *, port: int = DEFAULT_PORT,
                 ui_dir: Path = UI_DIR, max_upload_bytes: int = MAX_UPLOAD_BYTES,
                 log_requests: bool = False,
                 odoo: OdooFactory = OdooClient.from_environment) -> UiServer:
    """Start serving on a background thread; ``port=0`` picks a free port."""
    server = UiServer(store, coordinate, port, ui_dir, max_upload_bytes, log_requests, odoo)
    server._thread.start()
    return server


def enable_live_sources() -> None:
    """Let W4 reach DigiKey and Nexar, unless the operator set the flag already.

    ``W4_LIVE_CALLS`` keeps tests and development offline; starting the server
    is the opt-in, as ``alternatives.smoke --live`` is. ``W4_LIVE_CALLS=0`` still opts out.
    """
    os.environ.setdefault(W4_LIVE_FLAG, "true")


def configure_research() -> str:
    """Switch on the Nimble Evidence Researcher from the settings.

    It shares the lookups' DigiKey client, so a part's lookup and its research
    spend one change-notice call between them. Returns a line for the console.
    """
    configure_evidence_researcher(None)
    try:
        client = _default_digikey_client()
        model = DecisionModelClient.from_environment()
    except (DigiKeyError, ModelClientError) as error:
        return f"Evidence Researcher off: {error}"
    configure_evidence_researcher(NimbleResearcher(
        model, DigiKeyLifecycleSources(client), DIGIKEY_SOURCE_HOSTS,
    ))
    return f"Evidence Researcher on: {model.model} at {model.base_url}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Serve the BOM obsolescence UI on this computer only.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR,
                        help="folder for saved runs (default: runs/ in the repository)")
    parser.add_argument("--open", action="store_true", help="open the UI in the default browser")
    parser.add_argument("--full-checks", action="store_true",
                        help="read change notices for every BOM line, not only the top replacement "
                             "(one DigiKey change-notice call per line; DigiKey allows 50 per window)")
    args = parser.parse_args(argv)
    try:
        load_environment()  # the same settings file every client reads
    except SettingsError as error:
        print(f"Warning: {error}", file=sys.stderr)
    enable_live_sources()
    print(configure_research())
    coordinate = functools.partial(coordinate_bom, full_lines=True) if args.full_checks else coordinate_bom
    print("Change notices: read for every BOM line." if args.full_checks
          else "Change notices: read for the top replacement candidate only (--full-checks reads them for every line).")
    server = start_server(RunStore(args.runs_dir), coordinate, port=args.port, log_requests=True)
    print(f"Serving the UI at {server.url} (runs saved in {args.runs_dir}). Press Ctrl+C to stop.")
    if args.open:
        webbrowser.open(server.url)
    try:
        server._thread.join()
    except KeyboardInterrupt:
        print("Stopping.")
    finally:
        server.close()


if __name__ == "__main__":
    main()
