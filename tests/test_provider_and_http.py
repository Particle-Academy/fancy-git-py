"""The provider contract, the registry and the HTTP seam. Nothing here opens a connection."""

from __future__ import annotations

import http.client
import io
import urllib.request
from typing import Any

import pytest

from fancy_git import GitError, GitErrorCode, GitProvider, IssueProvider, ProviderRegistry, supports_issues
from fancy_git.http import (
    HttpRequest,
    HttpResponse,
    HttpTransport,
    TransportError,
    UrllibTransport,
    origin_of,
    path_segment,
    require_base_url,
    require_token,
    scrub,
)
from fancy_git.process import ProcessRunner, SubprocessRunner
from fancy_git.testing import FakeTransport, StubProcessRunner, UnexpectedRequest, json_response


class Host:
    def __init__(self, kind: str, prefix: str) -> None:
        self.kind = kind
        self.prefix = prefix

    def identify(self, remote: Any) -> Any:
        if not remote["fetchUrl"].startswith(self.prefix):
            return None
        return {"provider": self.kind, "owner": "o", "name": self.prefix}

    def repository(self, ref: Any) -> Any: ...
    def list_reviews(self, ref: Any, query: Any = None) -> Any: ...
    def get_review(self, ref: Any, number: int) -> Any: ...
    def create_review(self, ref: Any, input: Any) -> Any: ...
    def compare(self, ref: Any, base: str, head: str) -> Any: ...
    def checks(self, ref: Any, revision: str) -> Any: ...


class Tracker(Host):
    def list_issues(self, ref: Any, query: Any = None) -> Any: ...
    def get_issue(self, ref: Any, number: int) -> Any: ...
    def create_issue(self, ref: Any, input: Any) -> Any: ...
    def update_issue(self, ref: Any, number: int, input: Any) -> Any: ...
    def comment_on_issue(self, ref: Any, number: int, body: str) -> Any: ...


def test_the_registry_finds_the_first_adapter_that_recognises_a_remote() -> None:
    first, second, replacement = Host("a", "https://a"), Host("b", "https://"), Host("a", "https://a")
    registry = ProviderRegistry().register(first).register(second)
    assert registry.get("b") is second
    assert registry.get("c") is None
    found = registry.identify({"fetchUrl": "https://a/x"})
    assert found is not None
    assert found.provider is first
    assert found.ref["provider"] == "a"
    assert registry.identify({"fetchUrl": "https://z/x"}) == (
        second,
        {"provider": "b", "owner": "o", "name": "https://"},
    )
    assert registry.identify({"fetchUrl": "git@z:x"}) is None
    # Registering the same kind again replaces it and keeps its place.
    found = registry.register(replacement).identify({"fetchUrl": "https://a/x"})
    assert found is not None
    assert found.provider is replacement


def test_issue_tracking_is_a_separate_capability() -> None:
    assert isinstance(Host("a", ""), GitProvider)
    assert not supports_issues(Host("a", ""))
    assert isinstance(Tracker("a", ""), IssueProvider)
    assert supports_issues(Tracker("a", ""))


def test_the_doubles_meet_the_protocols() -> None:
    assert isinstance(SubprocessRunner(), ProcessRunner)
    assert isinstance(StubProcessRunner(), ProcessRunner)
    assert isinstance(UrllibTransport(), HttpTransport)
    assert isinstance(FakeTransport(), HttpTransport)


def test_the_fake_transport_answers_in_order_and_runs_dry_loudly() -> None:
    fake = FakeTransport([json_response({"a": 1}, 201), OSError("down")])
    request = HttpRequest("GET", "https://h/x", {"Authorization": "Bearer hunter2"}, b"hunter2")
    assert fake.send(request).status == 201
    with pytest.raises(OSError, match="down"):
        fake.send(request)
    with pytest.raises(UnexpectedRequest):
        fake.send(request)
    assert len(fake.requests) == 3
    assert "hunter2" not in repr(request)


def test_response_headers() -> None:
    response = HttpResponse(404, [("Link", "a"), ("X", "1"), ("link", "b")], b"body")
    assert (response.header("LINK"), response.has_header("x"), response.header("none")) == ("a, b", True, "")
    assert response.reason == "Not Found"
    assert repr(response) == "HttpResponse(404, 4 bytes)"


# ---------------------------------------------------------- the urllib transport


class FakeOpener:
    """Stands where urllib would open a connection."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.opened: list[urllib.request.Request] = []

    def open(self, request: urllib.request.Request, timeout: float) -> Any:
        self.opened.append(request)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class Raw(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200) -> None:
        super().__init__(body)
        self.status, self.reason = status, "R"
        self.headers = http.client.HTTPMessage()
        self.headers["X-A"] = "1"


def transport(answer: Any, **options: Any) -> tuple[UrllibTransport, FakeOpener]:
    made = UrllibTransport(**options)
    opener = FakeOpener(answer)
    made._opener = opener  # type: ignore[assignment]
    return made, opener


def test_a_request_is_sent_as_given() -> None:
    sender, opener = transport(Raw(b"hello", 302))
    response = sender.send(HttpRequest("PATCH", "https://h/x?y=1", {"PRIVATE-TOKEN": "t"}, b"{}"))
    assert (response.status, response.reason, response.body, response.header("x-a")) == (302, "R", b"hello", "1")
    (sent,) = opener.opened
    assert (sent.get_method(), sent.full_url, sent.data) == ("PATCH", "https://h/x?y=1", b"{}")
    assert sent.get_header("Private-token") == "t"


def test_only_https_is_sent() -> None:
    sender, opener = transport(Raw(b""))
    for url in ("http://h/x", "file:///etc/passwd", "ftp://h/x", "data:,x", "//h/x", ""):
        with pytest.raises(GitError) as caught:
            sender.send(HttpRequest("GET", url))
        assert caught.value.code is GitErrorCode.INVALID_ARGUMENT
    assert opener.opened == []
    kinds = UrllibTransport()._opener.handle_open
    assert set(kinds) <= {"https", "http", "all", *urllib.request.getproxies()}


def test_nothing_in_the_opener_follows_a_redirect() -> None:
    opener = UrllibTransport()._opener
    assert not [handler for handler in opener.handlers if isinstance(handler, urllib.request.HTTPRedirectHandler)]
    processors = opener.process_response["https"]
    assert len(processors) == 1
    answer: Any = object()
    assert processors[0].https_response(None, answer) is answer


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (TimeoutError(), "timed out after 30 seconds"),
        (urllib.error.URLError(TimeoutError()), "timed out after 30 seconds"),
        (urllib.error.URLError(OSError("refused")), "refused"),
        (ConnectionResetError(), "ConnectionResetError"),
        (ValueError("Invalid header value b'Bearer hunter2'"), "invalid exchange (ValueError)"),
        (http.client.BadStatusLine("hunter2"), "invalid exchange (BadStatusLine)"),
    ],
)
def test_a_failure_names_no_header_and_chains_nothing(failure: BaseException, message: str) -> None:
    sender, _ = transport(failure)
    with pytest.raises(TransportError) as caught:
        sender.send(HttpRequest("GET", "https://h/x", {"Authorization": "Bearer hunter2"}))
    assert str(caught.value) == message
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_header_value_with_a_newline_is_not_quoted_back() -> None:
    """The real http.client path: it rejects the header before it would connect."""
    connection = http.client.HTTPSConnection("h.invalid")
    connection.putrequest("GET", "/")
    with pytest.raises(ValueError, match="hunter2"):  # the control: its message holds the value
        connection.putheader("Authorization", "Bearer hunter2\nx")


def test_a_response_over_the_limit_is_refused() -> None:
    assert transport(Raw(b"x" * 100), max_response_bytes=100)[0].send(HttpRequest("GET", "https://h/")).body
    with pytest.raises(TransportError, match="larger than 99 bytes"):
        transport(Raw(b"x" * 100), max_response_bytes=99)[0].send(HttpRequest("GET", "https://h/"))


def test_a_slow_response_meets_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 1.0, 100.0])
    monkeypatch.setattr("fancy_git.http.time.monotonic", lambda: next(clock))
    raw = Raw(b"abc")
    raw.read1 = lambda size=-1: raw.read(1)  # type: ignore[method-assign]
    with pytest.raises(TransportError, match="timed out after 30 seconds"):
        transport(raw)[0].send(HttpRequest("GET", "https://h/"))


def test_transport_limits_are_checked() -> None:
    for bad in ({"timeout": 0}, {"timeout": float("nan")}, {"max_response_bytes": 0}):
        with pytest.raises(GitError):
            UrllibTransport(**bad)  # type: ignore[arg-type]


# --------------------------------------------------------- what adapters check with


@pytest.mark.parametrize(
    "url",
    [
        "",
        "h",
        "http://h",
        "HTTP://h",
        "ftp://h",
        "https://",
        "https:///x",
        "https://u:p@h",
        "https://u@h",
        "https://h?x",
        "https://h#x",
        "https://h/x?y",
        "https://h/a/../b",
        "https://h/./b",
        "https://h/...",
        "https://h/%2e%2e",
        "https://h//x",
        "https://h/x y",
        "https://h\\x",
        "https://h\n",
        " https://h",
        "https://-h",
        "https://h-",
        "https://h..i",
        "https://h.",
        "https://h:0",
        "https://h:65536",
        "https://h:x",
        "https://[::1",
        "https://[g::]",
        "https://hé",
        "//h",
        "https:h",
        "https:/h",
        "https://[::1]x",
    ],
)
def test_a_base_url_that_could_move_a_credential_is_refused_and_not_echoed(url: str) -> None:
    with pytest.raises(GitError) as caught:
        require_base_url(url, "Test")
    assert caught.value.code is GitErrorCode.INVALID_ARGUMENT
    assert len(url) < 5 or url not in str(caught.value)


@pytest.mark.parametrize("url", ["https://u:p@h", "https://u@h", "https://u:secret-pass@h/x"])
def test_a_base_url_with_credentials_is_refused_as_one(url: str) -> None:
    with pytest.raises(GitError) as caught:
        require_base_url(url, "Test")
    assert caught.value.message == "The Test base URL must not contain credentials."
    assert "secret-pass" not in repr(caught.value)


def test_a_good_base_url_is_canonical() -> None:
    assert require_base_url("https://API.github.com/", "T") == "https://api.github.com"
    assert require_base_url("HTTPS://ghe.example.com:8443/api/v3//", "T") == "https://ghe.example.com:8443/api/v3"
    assert require_base_url("https://[::1]:443/x", "T") == "https://[::1]:443/x"
    hostile = "https://h" + "/" * 200_000 + "x"
    with pytest.raises(GitError):
        require_base_url(hostile, "T")


def test_a_token_is_visible_ascii_and_never_echoed() -> None:
    assert require_token("abc", "T") == "abc"
    for bad in ("", " ", "hunter2\n", "hunter2\r\nX: y", "hunter 2", "hunter2…", "hunter2\x7f"):
        with pytest.raises(GitError) as caught:
            require_token(bad, "T")
        assert "hunter" not in str(caught.value)


def test_scrub_removes_the_exact_token() -> None:
    assert scrub("you sent opaque-credential", "opaque-credential") == "you sent [REDACTED]"
    assert scrub("a tkn", "tkn") == "a tkn"  # too short to tell from a word
    assert scrub("x", None) == "x"


def test_a_segment_cannot_change_the_path() -> None:
    assert path_segment("feature/x y", "a branch") == "feature%2Fx%20y"
    assert path_segment("a~_.-!'()*", "a") == "a~_.-%21%27%28%29%2A"
    assert path_segment("...", "a") == "..."
    for dots in (".", ".."):
        with pytest.raises(GitError) as caught:
            path_segment(dots, "an owner")
        assert caught.value.code is GitErrorCode.INVALID_ARGUMENT


def test_origin() -> None:
    assert origin_of("https://H.example/x") == ("h.example", 443)
    assert origin_of("https://h.example:8443/x") == ("h.example", 8443)
    for bad in (
        "http://h/x",
        "https://u@h/x",
        "https://h:x/",
        "https:///x",
        "/x",
        "https://h\\@evil/x",
        "https://h /x",
    ):
        assert origin_of(bad) is None
