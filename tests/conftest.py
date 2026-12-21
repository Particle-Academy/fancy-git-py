"""Temporary repositories, driven through a route to git that is not the code under test."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

DATE = "2026-01-02T03:04:05+02:00"  # not UTC: git versions differ on how %aI spells it


class Sandbox:
    def __init__(self, root: Path) -> None:
        self.root = root
        found = shutil.which("git")
        assert found is not None, "this suite needs a real git on PATH"
        self.executable = found

    def git(self, where: Path, *args: str, may_fail: bool = False) -> str:
        done = subprocess.run(
            [self.executable, "-C", str(where), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_DATE": DATE, "GIT_COMMITTER_DATE": DATE},
            check=False,
        )
        assert may_fail or done.returncode == 0, done.stderr.decode(errors="replace")
        return done.stdout.decode("utf-8", "surrogateescape")

    def repo(self, name: str = "app") -> Path:
        where = self.root / name
        where.mkdir()
        self.git(where, "init", "-q", "-b", "main")
        self.git(where, "config", "user.name", "Ada")
        self.git(where, "config", "user.email", "ada@example.com")
        return where

    def clone(self, source: Path, name: str) -> Path:
        self.git(self.root, "clone", "-q", str(source), str(self.root / name))
        self.git(self.root / name, "config", "user.name", "Ada")
        self.git(self.root / name, "config", "user.email", "ada@example.com")
        return self.root / name

    def commit(self, where: Path, message: str, name: str = "Ada Lovelace", email: str = "ada@example.com") -> str:
        """Returns the new commit's id, read back from git."""
        self.git(
            where,
            *("-c", f"user.name={name}", "-c", f"user.email={email}"),
            *("commit", "-q", "--allow-empty", "--allow-empty-message", "--cleanup=verbatim", "-m", message),
        )
        return self.git(where, "rev-parse", "HEAD").strip()

    def plant(self, where: Path, marker: Path) -> str:
        """A command for a git config value or a hook that leaves `marker` behind when it runs."""
        return f"echo ran > '{marker.as_posix()}'"


@pytest.fixture(autouse=True)
def _no_outside_config(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No global or system config, and nothing in the environment that points git elsewhere."""
    for name in list(os.environ):
        if name.upper().startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path_factory.mktemp("home") / "no-such-gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


@pytest.fixture
def python() -> Callable[[str], list[str]]:
    """A command that runs a line of Python, for testing the runner without git."""
    return lambda code: [sys.executable, "-I", "-c", code]
