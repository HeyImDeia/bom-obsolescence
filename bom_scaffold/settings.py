"""Load operator-owned settings without mixing them with generated tokens.

Every service adapter reads the same private file, while an already-set process
environment remains authoritative.  Keeping parsing here prevents one
workstream from silently accepting a different set of settings from another.
The loader only reads; refreshed DigiKey user tokens belong to
``digikey_tokens.py`` and its separate machine-written JSON file.

``W4_LIVE_CALLS`` is deliberately absent: it is a per-run network opt-in, set
in the shell or by ``alternatives.smoke --live``, never left switched on in a file.
"""
from __future__ import annotations

import os
from pathlib import Path


DEFAULT_ENV_FILE = Path.home() / ".bom-obsolescence.env"
ENV_KEYS = frozenset(
    {
        "DIGIKEY_ACCOUNT_ID",
        "DIGIKEY_CLIENT_ID",
        "DIGIKEY_CLIENT_SECRET",
        "DIGIKEY_CURRENCY",
        "DIGIKEY_LANGUAGE",
        "DIGIKEY_SANDBOX",
        "DIGIKEY_SITE",
        "DIGIKEY_THREE_LEGGED_ACCESS_TOKEN",
        "DIGIKEY_TIMEOUT_SECONDS",
        "DIGIKEY_TOKEN_FILE",
        "NEXAR_CLIENT_ID",
        "NEXAR_CLIENT_SECRET",
        "NEXAR_LIVE_CALLS",
        "NEXAR_SCOPE",
        "NEXAR_TIMEOUT_SECONDS",
        "NIMBLE_BASE_URL",
        "NIMBLE_MODEL",
        "NIMBLE_TIMEOUT_SECONDS",
        "ODOO_API_KEY",
        "ODOO_DB",
        "ODOO_SCHEDULED_RECHECK",
        "ODOO_TIMEOUT_SECONDS",
        "ODOO_URL",
        "ODOO_USER",
        "SOURCES_CACHE_PATH",
        "VLLM_API_KEY",
        "VLLM_BASE_URL",
        "VLLM_MODEL",
        "VLLM_TIMEOUT_SECONDS",
        "W4_CACHE_PATH",
    }
)


class SettingsError(Exception):
    """A safe-to-report settings failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def load_environment(path: Path | None = None) -> None:
    """Add known file settings that are absent from the real environment."""
    source = path or DEFAULT_ENV_FILE
    if not source.exists():
        return
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SettingsError(
            "settings_invalid",
            f"Settings could not be read from {source}.",
        ) from exc

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name not in ENV_KEYS or not value or name in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            os.environ[name] = value
