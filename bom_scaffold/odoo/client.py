"""The one Odoo client: Odoo's external JSON-RPC API over the standard library.

Odoo's ``/jsonrpc`` endpoint with ``execute_kw`` works the same on Odoo
Online, Odoo.sh and self-hosted servers (versions 16 to 19), so the sync does
not depend on how the company hosts Odoo. Odoo 19 also offers the newer
``/json/2`` API; only ``_rpc`` would change to use it.

The API key stands in for the password. It never appears in raised errors.
"""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..settings import load_environment


class OdooError(Exception):
    """A safe-to-report Odoo failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class OdooClient:
    def __init__(
        self, url: str, database: str, login: str, api_key: str,
        *, timeout_seconds: float = 30.0,
    ) -> None:
        self.url = url.rstrip("/")
        self.database = database
        self.login = login
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._uid: int | None = None

    @classmethod
    def from_environment(cls) -> "OdooClient":
        load_environment()
        values = {name: os.environ.get(name, "").strip()
                  for name in ("ODOO_URL", "ODOO_DB", "ODOO_USER", "ODOO_API_KEY")}
        for name, value in values.items():
            if not value:
                raise OdooError("odoo_not_configured", f"{name} is not configured.")
        try:
            timeout = float(os.environ.get("ODOO_TIMEOUT_SECONDS", "30"))
        except ValueError:
            timeout = 30.0
        return cls(values["ODOO_URL"], values["ODOO_DB"], values["ODOO_USER"],
                   values["ODOO_API_KEY"], timeout_seconds=timeout)

    @property
    def uid(self) -> int:
        if self._uid is None:
            uid = self._rpc("common", "authenticate",
                            [self.database, self.login, self._api_key, {}])
            if not isinstance(uid, int) or uid <= 0:
                raise OdooError("odoo_authentication_failed",
                                "Odoo rejected the configured user or API key.")
            self._uid = uid
        return self._uid

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        """``model.method(*args, **kwargs)`` on the server, as the configured user."""
        return self._rpc("object", "execute_kw", [
            self.database, self.uid, self._api_key, model, method, list(args), kwargs,
        ])

    def search_read(self, model: str, domain: list, fields: list[str], **kwargs: Any) -> list[dict]:
        return self.call(model, "search_read", domain, fields=fields, **kwargs)

    def read(self, model: str, ids: list[int], fields: list[str]) -> list[dict]:
        return self.call(model, "read", ids, fields=fields) if ids else []

    def create(self, model: str, values: dict[str, Any]) -> int:
        return self.call(model, "create", values)

    def write(self, model: str, ids: list[int], values: dict[str, Any]) -> bool:
        return self.call(model, "write", ids, values) if ids else True

    def server_version(self) -> dict[str, Any]:
        """Odoo's ``common.version`` answer; needs no login."""
        answer = self._rpc("common", "version", [])
        return answer if isinstance(answer, dict) else {}

    def installed(self, module: str) -> bool:
        return bool(self.search_read(
            "ir.module.module", [["name", "=", module], ["state", "=", "installed"]], ["id"],
        ))

    def _rpc(self, service: str, method: str, args: list) -> Any:
        body = json.dumps({
            "jsonrpc": "2.0", "method": "call", "id": 1,
            "params": {"service": service, "method": method, "args": args},
        }).encode("utf-8")
        request = Request(f"{self.url}/jsonrpc", data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json",
        })
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            if exc.code == 404:
                raise OdooError("odoo_not_found",
                                "Odoo's JSON-RPC endpoint was not found at ODOO_URL.") from exc
            if exc.code >= 500:
                raise OdooError("odoo_unavailable", "Odoo is temporarily unavailable.") from exc
            raise OdooError("odoo_request_failed",
                            f"Odoo rejected the request with HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise OdooError("odoo_connection_failed", "Odoo could not be reached.") from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OdooError("odoo_response_invalid", "Odoo returned an invalid JSON response.") from exc
        if not isinstance(payload, dict):
            raise OdooError("odoo_response_invalid", "Odoo returned an unexpected response shape.")
        if "error" in payload:
            raise _server_error(payload["error"])
        return payload.get("result")


def _server_error(error: Any) -> OdooError:
    """Map Odoo's error envelope to a code; the server's message is safe to show."""
    data = error.get("data", {}) if isinstance(error, dict) else {}
    name = str(data.get("name", ""))
    message = str(data.get("message") or (error.get("message") if isinstance(error, dict) else "")
                  or "Odoo reported an error.")
    if name.endswith("AccessDenied"):
        return OdooError("odoo_authentication_failed",
                         "Odoo rejected the configured user or API key.")
    if name.endswith("AccessError"):
        return OdooError("odoo_access_denied", message)
    if name.endswith(("ValidationError", "UserError", "MissingError")):
        return OdooError("odoo_rejected", message)
    return OdooError("odoo_request_failed", message)
