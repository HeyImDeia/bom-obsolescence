"""Load W4's own settings from the user's private environment file.

W3's DigiKey client owns the ``DIGIKEY_*`` names and ignores everything else,
so W4 reads its Nexar and vLLM settings through this separate loader rather
than widening W3's whitelist. Values already present in the process
environment always win. Nothing here is written back to disk or logged.
"""
from __future__ import annotations

import os
from pathlib import Path


DEFAULT_ENV_FILE = Path.home() / ".bom-obsolescence.env"
W4_ENV_KEYS = frozenset(
    {
        "NEXAR_CLIENT_ID",
        "NEXAR_CLIENT_SECRET",
        "NEXAR_LIVE_CALLS",
        "NEXAR_SCOPE",
        "NEXAR_TIMEOUT_SECONDS",
        "W4_CACHE_PATH",
        "VLLM_API_KEY",
        "VLLM_BASE_URL",
        "VLLM_MODEL",
        "VLLM_TIMEOUT_SECONDS",
    }
)


class W4EnvironmentError(Exception):
    """A safe-to-report settings failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def load_w4_environment(path: Path | None = None) -> None:
    """Load known W4 settings from the user's private local file.

    Only the names in ``W4_ENV_KEYS`` are read, so this loader can never
    shadow or rewrite W3's ``DIGIKEY_*`` settings.
    """
    source = path or DEFAULT_ENV_FILE
    if not source.exists():
        return
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise W4EnvironmentError(
            "w4_configuration_invalid",
            f"W4 settings could not be read from {source}.",
        ) from exc

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name not in W4_ENV_KEYS or not value or name in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            os.environ[name] = value
