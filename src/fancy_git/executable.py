r"""Which file a bare program name runs must not depend on the working directory.

This walks PATH itself, absolute entries only, and the runner starts the absolute
path it returns. `shutil.which` is not used: on Windows it looks in the current
directory first, and it accepts relative PATH entries everywhere.

The same rules as `ExecutableResolver` in fancy-git-php and `executable.ts` in
fancy-git-js; all of them read `executable-lookup-cases.json`.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from typing import NamedTuple

from ._php import lower
from .errors import GitError, GitErrorCode

# What CreateProcess can start without a shell.
_RUNNABLE = (".com", ".exe")
# cmd.exe re-parses a batch file's arguments, so one is never started for an untrusted ref.
_BATCH = (".bat", ".cmd")
_DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"

_resolved: dict[str, str] = {}


class ExecutableMatch(NamedTuple):
    path: str | None
    """The file to run, or None when PATH holds no runnable match."""
    batch: str | None
    """The first batch file seen under this name, which is never returned as `path`."""


def is_absolute(entry: str, *, windows: bool) -> bool:
    if not windows:
        return entry.startswith("/")
    # Not "starts with a slash": "\foo" is relative to the current drive, and so
    # still depends on the working directory.
    return bool(re.match(r"[A-Za-z]:[\\/]", entry) or re.match(r"[\\/]{2}[^\\/]+[\\/][^\\/]+", entry))


def is_batch_file(path: str) -> bool:
    """Windows ignores trailing dots and spaces, so `git.bat. ` is one too."""
    return lower(path).rstrip(" .").endswith(_BATCH)


def _is_runnable_file(path: str) -> bool:
    try:
        return os.path.isfile(path) and (sys.platform == "win32" or os.access(path, os.X_OK))
    except ValueError:  # a NUL in a PATH entry
        return False


def find_executable(
    name: str,
    path: str,
    path_ext: str | None,
    *,
    windows: bool,
    is_file: Callable[[str], bool] = _is_runnable_file,
) -> ExecutableMatch:
    """Walk `path` (a PATH value) for `name`. Pure apart from `is_file`."""
    separator = "\\" if windows else "/"
    extensions = [""]
    if windows and not lower(name).endswith(_RUNNABLE + _BATCH):
        extensions = [extension for extension in (path_ext or _DEFAULT_PATHEXT).split(";") if extension]

    batch: str | None = None
    for raw in path.split(";" if windows else ":"):
        entry = raw[1:-1] if windows and len(raw) >= 2 and raw[0] == raw[-1] == '"' else raw
        if not is_absolute(entry, windows=windows):
            continue
        directory = entry.rstrip("\\/" if windows else "/")
        for extension in extensions:
            candidate = f"{directory}{separator}{name}{extension}"
            if not is_file(candidate):
                continue
            if not windows:
                return ExecutableMatch(candidate, batch)
            suffix = re.search(r"\.[^.\\/]*\Z", candidate)
            kind = lower(suffix.group()) if suffix else ""
            if kind in _RUNNABLE:
                return ExecutableMatch(candidate, batch)
            if kind in _BATCH and batch is None:
                batch = candidate
    return ExecutableMatch(None, batch)


def resolve_executable(name: str) -> str:
    """The path to start for `name`, cached for the life of the process.

    An absolute `name` is returned as given, which is how a host names its own
    git. A failure is not cached, so fixing PATH recovers without a restart.
    """
    windows = sys.platform == "win32"
    if is_absolute(name, windows=windows):
        return name
    if "/" in name or "\\" in name:
        raise GitError(
            GitErrorCode.INVALID_ARGUMENT, f'Refusing to run "{name}": give a bare name or an absolute path.'
        )
    if name in _resolved:
        return _resolved[name]

    found = find_executable(name, os.environ.get("PATH", ""), os.environ.get("PATHEXT"), windows=windows)
    if found.path is not None:
        _resolved[name] = found.path
        return found.path
    if found.batch is not None:
        raise GitError(
            GitErrorCode.NOT_FOUND,
            f'Found "{found.batch}" on PATH, but a batch file cannot be run without a shell. '
            f"Add a real {name} executable to PATH, or pass a ProcessRunner that calls your own copy.",
        )
    raise GitError(
        GitErrorCode.NOT_FOUND,
        f'Could not find the "{name}" executable. Only absolute PATH entries are searched; '
        f"the current directory is never used. Add {name} to PATH, or pass a ProcessRunner that calls your own copy.",
    )
