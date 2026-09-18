"""Shared offline transport doubles for the W4 client tests.

Every client in this project talks to the network through ``urlopen`` in its
own module, so a test replaces that name and inspects what would have been
sent. Nothing here opens a socket.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.request import Request


class FakeResponse:
    """The slice of an HTTP response the clients actually use."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class FakeClient:
    """Base for the source doubles: canned answers, recorded calls.

    An answer may be a payload, an exception to raise, or a mapping from the
    first argument to either, so one double can serve several parts.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def _answer(self, name: str, key: Any, canned: Any, args: tuple, kwargs: dict) -> Any:
        self.calls.append((name, args, kwargs))
        if isinstance(canned, dict) and not _looks_like_payload(canned):
            canned = canned.get(key)
        if canned is None:
            raise AssertionError(f"{name} double has no answer for {key!r}")
        if isinstance(canned, Exception):
            raise canned
        if callable(canned):
            return canned(*args, **kwargs)
        return canned


def _looks_like_payload(value: dict) -> bool:
    """Tell a canned payload from a per-argument mapping of answers."""
    return any(
        key in value
        for key in ("Product", "ProductSubstitutes", "Products", "data", "FilterOptions")
    )


class FakeDigiKey(FakeClient):
    """Stands in for DigiKeyClient with the four methods W4 uses."""

    def __init__(
        self,
        *,
        product_details: Any = None,
        substitutions: Any = None,
        keyword_search: Any = None,
        filter_options: Any = None,
    ) -> None:
        super().__init__()
        self._product_details = product_details
        self._substitutions = substitutions
        self._keyword_search = keyword_search
        self._filter_options = filter_options

    def product_details(self, product_number: str) -> Any:
        return self._answer(
            "product_details", product_number, self._product_details, (product_number,), {}
        )

    def substitutions(self, product_number: str, *, includes: str | None = None) -> Any:
        return self._answer(
            "substitutions",
            product_number,
            self._substitutions,
            (product_number,),
            {"includes": includes},
        )

    def keyword_search(self, keywords: str, **kwargs: Any) -> Any:
        return self._answer(
            "keyword_search", keywords, self._keyword_search, (keywords,), kwargs
        )

    def category_filter_options(self, keywords: str, **kwargs: Any) -> Any:
        return self._answer(
            "category_filter_options",
            kwargs.get("category_id"),
            self._filter_options,
            (keywords,),
            kwargs,
        )


class FakeNexar(FakeClient):
    """Stands in for NexarClient.similar_parts."""

    def __init__(self, *, similar_parts: Any = None) -> None:
        super().__init__()
        self._similar_parts = similar_parts

    def similar_parts(
        self, mpn: str, manufacturer: str | None = None, limit: int = 1
    ) -> Any:
        return self._answer(
            "similar_parts",
            mpn,
            self._similar_parts,
            (mpn, manufacturer),
            {"limit": limit},
        )


class FakeModel:
    """Stands in for VLLMClient: canned answers, recorded requests.

    A queued item may be a decoded answer or an exception to raise, so a test
    can drive the endpoint-down path without a socket.
    """

    def __init__(self, *answers: Any, model: str = "Qwen/Qwen3-8B-AWQ") -> None:
        self.answers = list(answers)
        self.model = model
        self.requests: list[dict[str, Any]] = []

    def complete_json(
        self,
        messages: Any,
        *,
        schema: Any,
        schema_name: str,
        max_tokens: int = 1200,
    ) -> Any:
        self.requests.append(
            {
                "messages": list(messages),
                "schema": schema,
                "schema_name": schema_name,
                "max_tokens": max_tokens,
            }
        )
        if not self.answers:
            raise AssertionError(f"FakeModel has no answer left for {schema_name}")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def prompt(self) -> str:
        """The last user message, for size and content assertions."""
        return self.requests[-1]["messages"][-1]["content"]

    @property
    def last_schema(self) -> Any:
        return self.requests[-1]["schema"]


class RecordingTransport:
    """Return queued payloads or raise queued exceptions, recording requests.

    A queued item may be a dict (encoded as JSON), raw ``bytes``/``str`` for
    malformed-body cases, or an exception to raise instead of answering.
    """

    def __init__(self, *queued: object) -> None:
        self.queued = list(queued)
        self.requests: list[Request] = []

    def __call__(self, request: Request, timeout: float | None = None) -> FakeResponse:
        self.requests.append(request)
        item = self.queued.pop(0) if self.queued else {}
        if isinstance(item, Exception):
            raise item
        if isinstance(item, bytes):
            return FakeResponse(item)
        if isinstance(item, str):
            return FakeResponse(item.encode("utf-8"))
        return FakeResponse(json.dumps(item).encode("utf-8"))

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]

    def method(self, index: int) -> str:
        return self.requests[index].get_method()

    def text(self, index: int) -> str:
        data = self.requests[index].data or b""
        return data.decode("utf-8")

    def json_body(self, index: int) -> Any:
        return json.loads(self.text(index))

    def header(self, index: int, name: str) -> str | None:
        return self.requests[index].get_header(name)
