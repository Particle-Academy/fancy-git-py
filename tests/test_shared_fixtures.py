"""The two tables fancy-git-php and fancy-git-js carry, byte for byte."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from fancy_git import GitError, GitErrorCode, find_executable, redact

FIXTURES = Path(__file__).parent / "fixtures"
SHARED = {
    "executable-lookup-cases.json": "089c9d2f9ee7a4151ca4bdd6252dcbd3fb90f83496f4283d0bdc24f24d4d77b3",
    "redaction-cases.json": "bb7499ca4f36f1ec1f6b0f78c582c541a19261228fca8776db87ea854194d36f",
}
LOOKUP = json.loads((FIXTURES / "executable-lookup-cases.json").read_text(encoding="utf-8"))
REDACTION = json.loads((FIXTURES / "redaction-cases.json").read_text(encoding="utf-8"))


def unsplit(text: str) -> str:
    return text.replace("{}", "")


@pytest.mark.parametrize(("name", "digest"), SHARED.items())
def test_the_copy_is_the_twins_file(name: str, digest: str) -> None:
    assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest


def test_the_tables_have_rows() -> None:
    assert (len(LOOKUP), len(REDACTION["redacts"]), len(REDACTION["keeps"])) == (27, 18, 11)


@pytest.mark.parametrize("case", LOOKUP, ids=lambda case: case["name"])
def test_lookup(case: dict[str, Any]) -> None:
    found = find_executable(
        case["name_to_find"],
        case["PATH"],
        case["PATHEXT"],
        windows=case["platform"] == "win32",
        is_file=case["files"].__contains__,
    )
    assert found._asdict() == case["expect"]


@pytest.mark.parametrize("case", REDACTION["redacts"], ids=lambda case: case["id"])
def test_a_real_secret_is_redacted(case: dict[str, str]) -> None:
    assert redact(unsplit(case["input"])) == unsplit(case["expected"])


@pytest.mark.parametrize("case", REDACTION["keeps"], ids=lambda case: case["id"])
def test_ordinary_text_is_kept(case: dict[str, str]) -> None:
    assert redact(unsplit(case["input"])) == unsplit(case["input"])


def test_every_error_message_is_redacted() -> None:
    token = unsplit("gl{}pat-FAKEfakeFAKEfake1234")
    assert str(GitError(GitErrorCode.AUTH, f"PRIVATE-TOKEN: {token}")) == "PRIVATE-TOKEN: [REDACTED]"
    assert token not in str(GitError.from_output(f"fatal: Authentication failed for 'https://o:{token}@h/a.git/'"))
