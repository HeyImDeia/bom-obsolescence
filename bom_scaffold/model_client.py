"""One Qwen/vLLM transport shared by both model-backed roles.

The roles own prompts and validation.  This module owns only endpoint settings,
HTTP transport, and the OpenAI-compatible response envelope so those details
cannot drift between otherwise independent workflows.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import os
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .w4_env import W4EnvironmentError, load_w4_environment


DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_MODEL = "Qwen/Qwen3-8B-AWQ"
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_COMPLETION_TOKENS = 1800
MAX_RESPONSE_BYTES = 100_000


class ModelClientError(Exception):
    """A safe model-boundary failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


@dataclass
class OpenAICompatibleClient:
    """Call the single-request vLLM server without role-specific policy."""

    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    api_key: str | None = field(default=None, repr=False)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    temperature: float = 0.0

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        url = urlsplit(self.base_url)
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.scheme not in ("https", "http")
            or (
                url.scheme == "http"
                and url.hostname not in ("127.0.0.1", "localhost", "::1")
            )
            or not 0 < self.timeout_seconds <= 120
        ):
            raise ValueError("Invalid model endpoint or timeout")

    @classmethod
    def from_environment(cls) -> "OpenAICompatibleClient":
        """Build from the one shared set of ``VLLM_*`` settings."""
        try:
            load_w4_environment()
        except W4EnvironmentError as exc:
            raise ModelClientError("model_configuration_invalid", str(exc)) from exc
        timeout_text = os.getenv("VLLM_TIMEOUT_SECONDS", "").strip()
        try:
            timeout = float(timeout_text) if timeout_text else DEFAULT_TIMEOUT_SECONDS
        except ValueError as exc:
            raise ModelClientError(
                "model_configuration_invalid",
                "VLLM_TIMEOUT_SECONDS must be a number.",
            ) from exc
        try:
            return cls(
                base_url=os.getenv("VLLM_BASE_URL", "").strip() or DEFAULT_BASE_URL,
                model=os.getenv("VLLM_MODEL", "").strip() or DEFAULT_MODEL,
                api_key=os.getenv("VLLM_API_KEY", "").strip() or None,
                timeout_seconds=timeout,
            )
        except (TypeError, ValueError) as exc:
            raise ModelClientError(
                "model_configuration_invalid",
                "VLLM endpoint settings or timeout are invalid.",
            ) from exc

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send one raw chat-completions request for a role-owned payload."""
        body = deepcopy(payload)
        body.setdefault("model", self.model)
        extra = body.pop("extra_body", {})
        if not isinstance(extra, dict):
            raise ModelClientError(
                "model_request_invalid", "The model request options are invalid."
            )
        body.update(extra)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with build_opener(_NoRedirect()).open(
                request, timeout=self.timeout_seconds
            ) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError("Model response exceeds the size limit")
            result = _parse_json(raw.decode("utf-8"))
            if not isinstance(result, dict):
                raise ValueError("Invalid model response envelope")
            return result
        except HTTPError as exc:
            raise ModelClientError(
                "model_request_failed",
                f"The model endpoint rejected the request with HTTP {exc.code}.",
            ) from exc
        except TimeoutError as exc:
            raise ModelClientError(
                "model_timeout", "The model request timed out."
            ) from exc
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ModelClientError(
                    "model_timeout", "The model request timed out."
                ) from exc
            raise ModelClientError(
                "model_unavailable", "The model endpoint could not be reached."
            ) from exc
        except (UnicodeDecodeError, ValueError) as exc:
            raise ModelClientError(
                "model_response_invalid", "The model endpoint returned invalid JSON."
            ) from exc
        except OSError as exc:
            raise ModelClientError(
                "model_unavailable", "The model endpoint could not be reached."
            ) from exc

    def complete_json(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        schema: Mapping[str, Any],
        schema_name: str,
        max_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
    ) -> Any:
        """Request strict structured output and decode the returned JSON value."""
        try:
            payload = self({
                "messages": list(messages),
                "temperature": self.temperature,
                "top_p": 0.8,
                "max_tokens": max_tokens,
                "extra_body": {
                    "top_k": 20,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "schema": dict(schema),
                        "strict": True,
                    },
                },
            })
        except ModelClientError as exc:
            if exc.code == "model_timeout":
                raise ModelClientError(
                    "model_unavailable", "The model endpoint could not be reached."
                ) from exc
            raise

        try:
            choice = payload["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelClientError(
                "model_response_invalid", "The model response had no completion."
            ) from exc
        if choice.get("finish_reason") == "length":
            raise ModelClientError(
                "model_output_truncated", "The model's answer was cut off at max_tokens."
            )

        text = re.sub(r"^<think>.*?</think>", "", content.strip(), flags=re.S).strip()
        try:
            return _parse_json(text)
        except ValueError as exc:
            raise ModelClientError(
                "model_response_invalid", "The model did not return valid JSON."
            ) from exc


def _parse_json(raw: str) -> Any:
    """Reject duplicate keys and non-finite numbers at the shared boundary."""
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(_: str) -> None:
        raise ValueError("Non-finite JSON number")

    try:
        return json.loads(
            raw, object_pairs_hook=pairs, parse_constant=invalid_constant
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid JSON") from exc


# One implementation, with the older role-facing name retained as an import alias.
VLLMClient = OpenAICompatibleClient


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MAX_COMPLETION_TOKENS",
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT_SECONDS",
    "ModelClientError",
    "OpenAICompatibleClient",
    "VLLMClient",
]
