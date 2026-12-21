"""The HTTP seam the provider adapters share. Standard library only.

An adapter takes any `HttpTransport`; `UrllibTransport` is the default. No
transport may follow a redirect: every request carries a credential, and the
adapter decides where it goes.
"""

from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv6Address
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote, urlsplit

from .errors import GitError, GitErrorCode

DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RESPONSE_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class HttpRequest:
    method: str
    url: str
    # Not in the repr: one of them is the credential.
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    body: bytes | None = field(default=None, repr=False)


class HttpResponse:
    """Status, headers and the whole body. Header names are case-insensitive."""

    __slots__ = ("_headers", "body", "reason", "status")

    def __init__(
        self,
        status: int,
        headers: Mapping[str, str] | Iterable[tuple[str, str]] = (),
        body: bytes = b"",
        reason: str | None = None,
    ) -> None:
        self.status = status
        self.body = body
        self.reason = http.client.responses.get(status, "") if reason is None else reason
        self._headers: dict[str, str] = {}
        for name, value in headers.items() if isinstance(headers, Mapping) else headers:
            key = name.lower()
            self._headers[key] = f"{self._headers[key]}, {value}" if key in self._headers else value

    def header(self, name: str) -> str:
        """The value, several lines joined with a comma, or an empty string."""
        return self._headers.get(name.lower(), "")

    def has_header(self, name: str) -> bool:
        return name.lower() in self._headers

    def __repr__(self) -> str:
        return f"HttpResponse({self.status}, {len(self.body)} bytes)"


class TransportError(OSError):
    """The request did not get an answer. Its message must not hold a header."""


@runtime_checkable
class HttpTransport(Protocol):
    """Send one request, without following a redirect, and return whatever status came back.

    Raise for a network failure. The adapters use only the exception's message.
    """

    def send(self, request: HttpRequest) -> HttpResponse: ...


class _KeepEveryStatus(urllib.request.HTTPErrorProcessor):
    """Hands back 3xx and 4xx as they are, so nothing follows a redirect or raises."""

    def http_response(self, request: urllib.request.Request, response: http.client.HTTPResponse) -> Any:
        return response

    https_response = http_response


class UrllibTransport:
    """The default transport: TLS verified, proxies from the environment, no redirects.

    `timeout` covers the whole exchange, in seconds. A response larger than
    `max_response_bytes` is refused rather than cut short.
    """

    def __init__(
        self, *, timeout: float = DEFAULT_TIMEOUT, max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    ) -> None:
        if not timeout > 0 or max_response_bytes < 1:
            raise GitError(GitErrorCode.INVALID_ARGUMENT, "The timeout and the response limit must be above zero.")
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self._opener = urllib.request.OpenerDirector()
        # Built by hand: build_opener() would also accept file:, ftp: and data: URLs.
        for handler in (urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(), _KeepEveryStatus()):
            self._opener.add_handler(handler)

    def send(self, request: HttpRequest) -> HttpResponse:
        if not request.url.lower().startswith("https://"):
            raise GitError(GitErrorCode.INVALID_ARGUMENT, "Refusing a request that does not use https.")
        result = self._exchange(request)
        if isinstance(result, str):
            # Raised here, outside the handler, so nothing holding the headers is chained.
            raise TransportError(result)
        return result

    def _exchange(self, request: HttpRequest) -> HttpResponse | str:
        """The response, or why there is none."""
        deadline = time.monotonic() + self.timeout
        timed_out = f"timed out after {self.timeout:g} seconds"
        try:
            outgoing = urllib.request.Request(
                request.url, data=request.body, headers=dict(request.headers), method=request.method
            )
            with self._opener.open(outgoing, timeout=self.timeout) as response:
                chunks: list[bytes] = []
                size = 0
                while chunk := response.read1(65536):
                    size += len(chunk)
                    if size > self.max_response_bytes:
                        return f"the response is larger than {self.max_response_bytes} bytes"
                    if time.monotonic() > deadline:
                        return timed_out
                    chunks.append(chunk)
                return HttpResponse(response.status, response.headers.items(), b"".join(chunks), response.reason)
        except urllib.error.URLError as error:
            return timed_out if isinstance(error.reason, TimeoutError) else str(error.reason)
        except TimeoutError:
            return timed_out
        except OSError as error:
            return str(error) or type(error).__name__
        except (http.client.HTTPException, ValueError) as error:
            # http.client quotes the header value it rejects, so its text is dropped.
            return f"invalid exchange ({type(error).__name__})"


def scrub(text: str, token: str | None) -> str:
    """Remove this exact token from text, whatever its shape. A server can echo it back."""
    return text.replace(token, "[REDACTED]") if token is not None and len(token) >= 8 else text


def require_token(token: str, host: str) -> str:
    """Visible ASCII only: anything else is a blank variable, a stray newline or a header injection."""
    if not isinstance(token, str) or re.fullmatch(r"[\x21-\x7E]+", token) is None:
        raise GitError(
            GitErrorCode.INVALID_ARGUMENT,
            f"The {host} token is blank or contains whitespace or control characters. Nothing was sent.",
        )
    return token


def require_base_url(url: str, host: str) -> str:
    """An https URL with nothing in it that could send a credential elsewhere, without a trailing slash.

    The URL is not echoed in the error, because it may be one carrying a password.
    """

    def refuse(why: str) -> GitError:
        return GitError(GitErrorCode.INVALID_ARGUMENT, f"The {host} base URL {why}.")

    # Parsers disagree about these, and a URL two parsers read differently is how a
    # request reaches a host other than the one that was checked.
    if url == "" or re.search(r"[\x00-\x20\x7F\\]", url):
        raise refuse("is empty or contains whitespace, control characters or a backslash")
    scheme, separator, rest = url.partition("://")
    if not separator or scheme.lower() != "https":
        raise refuse("must be an absolute https URL. Over plain http the token is readable on the network path")
    if "?" in rest or "#" in rest:
        raise refuse("must not contain a query string or fragment")
    authority, _, path = rest.partition("/")
    if "@" in authority:
        raise refuse("must not contain credentials")
    if not is_authority(authority):
        raise refuse("does not have a valid host name")
    path = path.rstrip("/")
    if path != "" and not all(re.fullmatch(r"[A-Za-z0-9._~-]+", part) and part.strip(".") for part in path.split("/")):
        raise refuse("path may only be made of plain segments")
    return f"https://{authority.lower()}" + (f"/{path}" if path else "")


def is_authority(authority: str) -> bool:
    """A host name or a bracketed IPv6 address, with an optional port."""
    match = re.fullmatch(r"(\[[^\]]*\]|[^:]*)(?::([0-9]{1,5}))?", authority)
    if match is None or (match[2] is not None and not 1 <= int(match[2]) <= 65535):
        return False
    host = match[1].lower()
    return is_ipv6(host[1:-1]) if host.startswith("[") else is_hostname(host)


def is_hostname(host: str) -> bool:
    """Lower case letters, digits, hyphens and underscores, in labels."""
    return len(host) <= 253 and all(
        re.fullmatch(r"[a-z0-9_-]+", label) and label[0] != "-" and label[-1] != "-" for label in host.split(".")
    )


def is_ipv6(host: str) -> bool:
    if re.fullmatch(r"[0-9a-f:.]+", host) is None:
        return False
    try:
        IPv6Address(host)
    except ValueError:
        return False
    return True


def path_segment(value: str, label: str) -> str:
    """One percent-encoded path segment.

    `.` and `..` have no encoded form a server is bound to respect, so an owner of
    ".." would move the request to another endpoint with the same credential.
    """
    if value in (".", ".."):
        raise GitError(GitErrorCode.INVALID_ARGUMENT, f'Refusing "{value}" as {label}: it would change the API path.')
    return quote(value, safe="", errors="surrogateescape")


def origin_of(url: str) -> tuple[str, int] | None:
    """Host and port of an https URL, or None for anything a credential must not go to."""
    if re.search(r"[\x00-\x20\x7F\\]", url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or "@" in parts.netloc or not parts.hostname:
        return None
    return parts.hostname, port or 443
