"""The one exception every Fancy Git package raises, and its redaction."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from ._php import lower


class GitErrorCode(StrEnum):
    AUTH = "auth"
    CONFLICT = "conflict"
    DIRTY_WORKTREE = "dirty_worktree"
    NOT_FOUND = "not_found"
    NON_FAST_FORWARD = "non_fast_forward"
    RATE_LIMITED = "rate_limited"
    CANCELLED = "cancelled"
    UNSUPPORTED = "unsupported"
    INVALID_ARGUMENT = "invalid_argument"
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return self.value


_REDACTED = "[REDACTED]"
_FLAGS = re.ASCII | re.IGNORECASE
_Rules = tuple[tuple[re.Pattern[str], str], ...]

# Every pattern in this file is linear. The text comes from git and from remote
# servers, so a pattern that backtracks quadratically is a way to hang the caller.

# The rules of `GitException::redact()` in fancy-git-php and `redactSecrets()` in
# fancy-git-js, with the same result on every input. Those two write the
# assignment rule as `\b([\w-]*(?:token|...)=)`. The leading `[\w-]*` is quadratic
# on "a-a-a-...": Node hangs, and PCRE gives up, after which PHP returns the
# message unredacted. The prefix is kept either way, so it is not matched here.
_SHARED: _Rules = (
    # Credential headers: keep the header name and auth scheme, drop the value.
    (
        re.compile(r"\b((?:proxy-)?authorization\s*:\s*(?:(?:bearer|basic|token)\s+)?)[^\s,;'\"]+", _FLAGS),
        rf"\1{_REDACTED}",
    ),
    (re.compile(r"\b((?:private|job|deploy)-token\s*:\s*)[^\s,;'\"]+", _FLAGS), rf"\1{_REDACTED}"),
    # A credential in a query string or an assignment: private_token=, password=, client_secret=.
    (re.compile(r"((?:token|password|passwd|secret)=)[^\s&#,;'\"]+", _FLAGS), rf"\1{_REDACTED}"),
    # Host-issued token shapes, wherever they appear.
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}", re.ASCII), _REDACTED),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}", re.ASCII), _REDACTED),
    (
        re.compile(r"gl(?:pat|oas|dt|rtr|rt|cbt|ptt|ft|imt|agent|wt|soat|ffct)-[A-Za-z0-9_-]{20,}", re.ASCII),
        _REDACTED,
    ),
    # A bearer value outside a header, when it looks like a credential rather than a word.
    (
        re.compile(r"\b(bearer\s+)(?=[A-Za-z0-9._~+/-]*\d)[A-Za-z0-9._~+/-]{16,}=*", _FLAGS),
        rf"\1{_REDACTED}",
    ),
    # Userinfo in a URL: https://user:secret@host.
    (re.compile(r"https?://[^/@\s]+@", re.ASCII), _REDACTED),
)

_QUOTED_AFTER = (
    r"(?:proxy-)?authorization\s*:\s*(?:(?:bearer|basic|token)\s+)?"
    r"|(?:private|job|deploy)-token\s*:\s*"
    r"|(?:token|password|passwd|secret)="
)
_MEMBER = r"[\w-]*(?:token|password|passwd|secret|authorization)"

# What the PHP and Node packages let through. Applied first.
_STRICTER: _Rules = (
    # Schemes whose value is a whole line of parameters.
    (
        re.compile(
            r"\b((?:proxy-)?authorization\s*:\s*(?:digest|negotiate|ntlm|hawk|apikey|aws4-hmac-sha256)\s)[^\r\n]+",
            _FLAGS,
        ),
        rf"\1{_REDACTED}",
    ),
    # A quoted value: password="...", PRIVATE-TOKEN: '...'.
    (re.compile(rf"((?:{_QUOTED_AFTER})\")[^\"\r\n]+", _FLAGS), rf"\1{_REDACTED}"),
    (re.compile(rf"((?:{_QUOTED_AFTER})')[^'\r\n]+", _FLAGS), rf"\1{_REDACTED}"),
    # A JSON or Python member: "access_token": "...".
    (re.compile(rf'("{_MEMBER}"\s*:\s*")(?:[^"\\]|\\.)+', _FLAGS | re.DOTALL), rf"\1{_REDACTED}"),
    (re.compile(rf"('{_MEMBER}'\s*:\s*')(?:[^'\\]|\\.)+", _FLAGS | re.DOTALL), rf"\1{_REDACTED}"),
    # Atlassian tokens.
    (re.compile(r"(?:ATBB|ATATT3|ATCTT3)[A-Za-z0-9_=-]{20,}", re.ASCII), _REDACTED),
    # URL userinfo in any letter case, up to the last @ of the authority.
    (re.compile(r"https?://[^/@\s]+@(?:[^/?#\s@'\"]*@)*", _FLAGS), _REDACTED),
    # A password with a raw slash in it. `host:8080/` is a port, not a password.
    # Bounded, so the scan from each "http" cannot run to the end of the text.
    (re.compile(r"https?://[^\s/:@?#'\"]{1,256}:(?!\d{1,5}(?:[/\s?#'\"]|$))[^\s@'\"]{0,256}@", _FLAGS), _REDACTED),
    # user:password in any other scheme. A user alone, as in ssh://git@host, stays.
    (re.compile(r"(://)[^\s/:@'\"]*:[^\s/@'\"]+@(?:[^/?#\s@'\"]*@)*", _FLAGS), rf"\1{_REDACTED}"),
)


def _apply(rules: _Rules, message: str) -> str:
    for pattern, replacement in rules:
        message = pattern.sub(replacement, message)
    return message


def redact(message: str) -> str:
    """Remove credentials by their shape or their context.

    Never simply the word after "token" or "password": "Token scope insufficient"
    stays as it is. Everything the PHP and Node packages remove is removed here,
    and so are the shapes they let through.
    """
    return _apply(_SHARED, _apply(_STRICTER, message))


class GitError(Exception):
    """A failed Git or provider operation. The message is redacted on the way in.

    `exit_code` is git's exit code, or the HTTP status of a provider failure.
    """

    def __init__(self, code: GitErrorCode, message: str, exit_code: int = 0) -> None:
        self.code = GitErrorCode(code)
        self.message = redact(message)
        self.exit_code = exit_code
        super().__init__(self.message)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code.value!r}, {self.message!r}, {self.exit_code!r})"

    def __reduce__(self) -> tuple[Any, ...]:
        return _rebuild, (type(self), self.args, self.__dict__.copy())

    @staticmethod
    def from_output(output: str, exit_code: int = 0) -> GitError:
        """Classify what git printed on failure."""
        text = lower(output)
        for code, phrases in _PHRASES:
            if any(phrase in text for phrase in phrases):
                return GitError(code, output, exit_code)
        return GitError(GitErrorCode.UNKNOWN, output, exit_code)


def _rebuild(cls: type[GitError], args: tuple[Any, ...], state: dict[str, Any]) -> GitError:
    error = cls.__new__(cls, *args)
    error.args = args
    error.__dict__.update(state)
    return error


# In this order: the first match wins.
_PHRASES: tuple[tuple[GitErrorCode, tuple[str, ...]], ...] = (
    (GitErrorCode.AUTH, ("authentication", "permission denied")),
    (GitErrorCode.CONFLICT, ("conflict", "unmerged")),
    (GitErrorCode.DIRTY_WORKTREE, ("local changes", "would be overwritten")),
    (GitErrorCode.NON_FAST_FORWARD, ("non-fast-forward", "fetch first")),
    (GitErrorCode.NOT_FOUND, ("not found", "unknown revision")),
)
