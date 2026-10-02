"""Stored DigiKey user (three-legged) login, refreshed on demand.

Access tokens last about 30 minutes. Refresh tokens last about 90 days and
rotate on every refresh, so each new pair is saved before it is used. The file
lives outside the repository; errors never include token values.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_TOKEN_FILE = Path.home() / ".bom-obsolescence-digikey-tokens.json"
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_EARLY_REFRESH = timedelta(seconds=60)


class TokenStoreError(Exception):
    """A safe-to-report token problem with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DigiKeyTokenStore:
    def __init__(
        self,
        path: Path = DEFAULT_TOKEN_FILE,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        resolved = path.expanduser().resolve()
        if resolved.is_relative_to(_REPOSITORY_ROOT):
            raise TokenStoreError(
                "digikey_configuration_invalid",
                "The DigiKey token file must not be inside the repository.",
            )
        self.path = resolved
        self.clock = clock

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TokenStoreError(
                "digikey_pcn_login_missing",
                "No readable DigiKey user login is stored; run the DigiKey login again.",
            ) from exc
        if (
            not isinstance(data, dict)
            or not all(isinstance(data.get(k), str) and data[k] for k in ("access_token", "refresh_token", "obtained_at"))
            or not all(type(data.get(k)) is int and data[k] > 0 for k in ("expires_in", "refresh_token_expires_in"))
        ):
            raise TokenStoreError(
                "digikey_pcn_login_missing",
                "The stored DigiKey user login is incomplete; run the DigiKey login again.",
            )
        try:
            obtained = datetime.fromisoformat(data["obtained_at"])
        except ValueError as exc:
            raise TokenStoreError(
                "digikey_pcn_login_missing",
                "The stored DigiKey user login has an invalid timestamp; run the DigiKey login again.",
            ) from exc
        if obtained.utcoffset() is None:
            raise TokenStoreError(
                "digikey_pcn_login_missing",
                "The stored DigiKey user login has an invalid timestamp; run the DigiKey login again.",
            )
        return data

    def access_token_is_current(self, data: dict[str, Any]) -> bool:
        expires = _obtained(data) + timedelta(seconds=data["expires_in"])
        return self.clock() < expires - _EARLY_REFRESH

    def refresh_token_is_current(self, data: dict[str, Any]) -> bool:
        expires = _obtained(data) + timedelta(seconds=data["refresh_token_expires_in"])
        return self.clock() < expires - _EARLY_REFRESH

    def save(self, response: dict[str, Any]) -> dict[str, Any]:
        """Atomically replace the stored login with a token-endpoint response."""
        data = {
            "access_token": response.get("access_token"),
            "refresh_token": response.get("refresh_token"),
            "expires_in": response.get("expires_in"),
            "refresh_token_expires_in": response.get("refresh_token_expires_in"),
            "token_type": response.get("token_type", "Bearer"),
            "obtained_at": self.clock().isoformat(),
        }
        if (
            not all(isinstance(data[k], str) and data[k] for k in ("access_token", "refresh_token"))
            or not all(type(data[k]) is int and data[k] > 0 for k in ("expires_in", "refresh_token_expires_in"))
        ):
            raise TokenStoreError(
                "digikey_response_invalid",
                "DigiKey's token refresh response was incomplete.",
            )
        try:
            handle, temporary = tempfile.mkstemp(prefix=".digikey-tokens-", dir=self.path.parent)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(data, stream)
                # Best effort on Windows, where the home folder ACL is already per-user.
                os.chmod(temporary, 0o600)
                os.replace(temporary, self.path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as exc:
            # The old refresh token is already spent, so the user must log in again.
            raise TokenStoreError(
                "digikey_token_save_failed",
                "The refreshed DigiKey login could not be saved; run the DigiKey login again.",
            ) from exc
        return data


def _obtained(data: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(data["obtained_at"])
