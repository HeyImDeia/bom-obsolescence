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
