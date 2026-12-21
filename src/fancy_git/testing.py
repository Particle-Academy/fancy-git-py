"""Test doubles for code that uses this package or one of its adapters."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .http import HttpRequest, HttpResponse
from .process import ProcessResult


class StubProcessRunner:
    """Answers from a queue of stdout texts (or errors to raise) and records every command."""

    def __init__(self, outputs: Iterable[str | Exception] = ()) -> None:
        self._outputs = list(outputs)
        self.calls: list[list[str]] = []
        self.timeouts: list[float | None] = []

    def run(self, command: Sequence[str], timeout: float | None = None) -> ProcessResult:
        self.calls.append(list(command))
        self.timeouts.append(timeout)
        output = self._outputs.pop(0) if self._outputs else ""
        if isinstance(output, Exception):
            raise output
        return ProcessResult(output)


class UnexpectedRequest(BaseException):
    """More requests than answers. Not an `Exception`, so an adapter cannot retry it away."""


class FakeTransport:
    """Answers from a queue of responses (or errors to raise) and records every request."""

    def __init__(self, answers: Iterable[HttpResponse | Exception] = ()) -> None:
        self._answers = list(answers)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self._answers:
            raise UnexpectedRequest(f"no answer queued for {request.method} {request.url}")
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def json_response(body: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> HttpResponse:
    return HttpResponse(status, {"Content-Type": "application/json", **(headers or {})}, json.dumps(body).encode())
