"""How git is started: an absolute path, a list of arguments, no shell."""

from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import IO, Protocol, runtime_checkable

from ._php import falsy
from .errors import GitError, GitErrorCode
from .executable import is_absolute, is_batch_file, resolve_executable

DEFAULT_TIMEOUT = 300.0
"""Seconds a command may run when neither the call nor the runner says otherwise."""

DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
"""Bytes accepted on stdout, and again on stderr, before the command is stopped."""


# Every hook event git runs. core.hooksPath covers hook files only, and git 2.54 and
# newer also take hooks from config, so each event is switched off by name. Git
# versions without that switch ignore it.
_HOOK_EVENTS = (
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-receive",
    "update",
    "proc-receive",
    "post-receive",
    "post-update",
    "reference-transaction",
    "push-to-checkout",
    "pre-auto-gc",
    "post-rewrite",
    "post-index-change",
)


@dataclass(frozen=True, slots=True)
class ProcessResult:
    stdout: str
    stderr: str = ""
    exit_code: int = 0


@runtime_checkable
class ProcessRunner(Protocol):
    """Implement this to run git your own way. `command[0]` is the bare name `git`."""

    def run(self, command: Sequence[str], timeout: float | None = None) -> ProcessResult: ...


class SubprocessRunner:
    """Runs a command by absolute path and refuses anything that would need a shell.

    - `timeout`: seconds, for calls that give none. 0 or None means no limit.
    - `max_output_bytes`: per stream. None means no limit.
    - `env`: extra environment variables for the child.
    - `allow_hooks`: run the repository's hooks. Off by default, because a hook is
      a program the repository itself names. Git LFS needs them.
    """

    def __init__(
        self,
        *,
        timeout: float | None = DEFAULT_TIMEOUT,
        max_output_bytes: int | None = DEFAULT_MAX_OUTPUT_BYTES,
        env: Mapping[str, str] | None = None,
        allow_hooks: bool = False,
    ) -> None:
        self.timeout = _checked_timeout(timeout)
        if max_output_bytes is not None and max_output_bytes < 1:
            raise GitError(GitErrorCode.INVALID_ARGUMENT, "max_output_bytes must be at least 1, or None for no limit.")
        self.max_output_bytes = max_output_bytes
        self.allow_hooks = allow_hooks
        self._env = dict(env or {})

    def __repr__(self) -> str:
        # The environment can hold a credential, so only its names are shown.
        return (
            f"SubprocessRunner(timeout={self.timeout!r}, max_output_bytes={self.max_output_bytes!r}, "
            f"env={sorted(self._env)!r}, allow_hooks={self.allow_hooks!r})"
        )

    def run(self, command: Sequence[str], timeout: float | None = None) -> ProcessResult:
        if isinstance(command, str) or not command:
            raise GitError(GitErrorCode.INVALID_ARGUMENT, "A command is a non-empty list of arguments, never a string.")
        limit = self.timeout if timeout is None else _checked_timeout(timeout)
        if any("\0" in argument for argument in command):
            raise GitError(GitErrorCode.INVALID_ARGUMENT, "Refusing an argument that contains a NUL character.")
        program = resolve_executable(command[0])
        if sys.platform == "win32" and is_batch_file(program):
            raise GitError(
                GitErrorCode.INVALID_ARGUMENT,
                f'Refusing to run "{program}": Windows starts a batch file through cmd.exe, '
                "which re-parses its arguments.",
            )

        process = self._start([program, *command[1:]])
        if process is None:
            # Raised here, outside the handler, so nothing holding the arguments is chained.
            raise GitError(GitErrorCode.UNKNOWN, f'Could not start "{program}".')

        stdout = _Collector(process, process.stdout, self.max_output_bytes)
        stderr = _Collector(process, process.stderr, self.max_output_bytes)
        timed_out = False
        try:
            process.wait(limit)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(process)
        except BaseException:
            _kill_tree(process)
            raise
        # A program git left behind can hold the pipes open. What git wrote is
        # already in them, so the wait for end-of-file is short.
        grace = time.monotonic() + 5.0
        out = stdout.finish(grace)
        err = stderr.finish(grace)

        if stdout.exceeded or stderr.exceeded:
            raise GitError(
                GitErrorCode.CANCELLED,
                f"Git operation stopped: its output passed the limit of {self.max_output_bytes} bytes.",
            )
        if timed_out:
            raise GitError(GitErrorCode.CANCELLED, "Git operation timed out.")

        exit_code = process.returncode
        if exit_code < 0:
            exit_code = 128 - exit_code
        if exit_code != 0:
            raise GitError.from_output(out if falsy(err) else err, exit_code)
        return ProcessResult(out, err, exit_code)

    def _start(self, command: list[str]) -> subprocess.Popen[bytes] | None:
        try:
            if sys.platform == "win32":
                return subprocess.Popen(
                    command,
                    bufsize=0,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=self.environment(),
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            # Its own session: a timeout then kills git and everything git started,
            # and nothing in it can prompt on the terminal.
            return subprocess.Popen(
                command,
                bufsize=0,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.environment(),
                start_new_session=True,
            )
        except (OSError, ValueError):
            return None

    def environment(self) -> dict[str, str]:
        """The child's environment: ours, `env`, and settings that outrank the repository's.

        They travel as GIT_CONFIG_COUNT (git 2.31 or newer), so the argument list
        stays the one the PHP and Node packages send.
        """
        env = {**os.environ, **self._env}
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        settings = [
            # Each of these can make a read run a program named in the repository's own config.
            ("core.fsmonitor", "false"),
            ("log.showSignature", "false"),
            # Every command also carries protocol.ext.allow=never. fd:: is its sibling.
            ("protocol.ext.allow", "never"),
            ("protocol.fd.allow", "never"),
        ]
        if not self.allow_hooks:
            settings.append(("core.hooksPath", "/dev/null"))
            settings += [(f"hook.{event}.enabled", "false") for event in _HOOK_EVENTS]
        given = env.get("GIT_CONFIG_COUNT", "")
        first = int(given) if given.isascii() and given.isdigit() else 0
        for index, (key, value) in enumerate(settings, first):
            env[f"GIT_CONFIG_KEY_{index}"] = key
            env[f"GIT_CONFIG_VALUE_{index}"] = value
        env["GIT_CONFIG_COUNT"] = str(first + len(settings))
        return env


def _checked_timeout(timeout: float | None) -> float | None:
    if timeout is None or timeout == 0 or timeout == math.inf:
        return None
    if math.isnan(timeout) or timeout < 0:
        raise GitError(GitErrorCode.INVALID_ARGUMENT, "A timeout is a number of seconds, or 0 for no limit.")
    return float(timeout)


class _Collector:
    """Reads one stream on its own thread, and kills the command when it passes the limit."""

    def __init__(self, process: subprocess.Popen[bytes], stream: IO[bytes] | None, limit: int | None) -> None:
        assert stream is not None
        self._process = process
        self._stream = stream
        self._limit = limit
        self._chunks: list[bytes] = []
        self.exceeded = False
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        size = 0
        with suppress(OSError, ValueError):
            while chunk := self._stream.read(65536):
                size += len(chunk)
                if self._limit is not None and size > self._limit:
                    self.exceeded = True
                    self._chunks.clear()
                    _kill_tree(self._process)
                    return
                self._chunks.append(chunk)

    def finish(self, deadline: float) -> str:
        self._thread.join(max(0.0, deadline - time.monotonic()))
        if not self._thread.is_alive():
            self._stream.close()
        # Paths and names are bytes to git. surrogateescape keeps the ones that are not UTF-8.
        return b"".join(tuple(self._chunks)).decode("utf-8", "surrogateescape")


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    """git is often a launcher, so killing only it would leave the real git running."""
    if sys.platform == "win32":
        taskkill = os.environ.get("SYSTEMROOT", "") + "\\System32\\taskkill.exe"
        if process.poll() is None and is_absolute(taskkill, windows=True) and os.path.isfile(taskkill):
            with suppress(OSError):
                subprocess.run(
                    [taskkill, "/F", "/T", "/PID", str(process.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                )
    else:
        with suppress(OSError):  # already gone
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(OSError):
        process.kill()
    process.wait()
