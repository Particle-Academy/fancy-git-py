"""Replay what the PHP package answered. See scripts/generate_fixtures.php."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from fancy_git import GitError, GitRepository, OperationProposal, redact
from fancy_git.errors import _SHARED, _apply
from fancy_git.executable import find_executable, is_absolute
from fancy_git.testing import StubProcessRunner

FIXTURES = Path(__file__).parent / "fixtures"
REFERENCE = json.loads((FIXTURES / "php-reference.json").read_text(encoding="utf-8"))
EXPECTED_COUNTS = {
    "redaction": 4672,
    "redactionLeaks": 15,
    "fromOutput": 225,
    "executables": 1500,
    "absolute": 80,
    "repository": 1592,
    "credentialRemotes": 12,
}

# The options this port adds to the recorded `git diff`. See GitRepository.diff.
DIFF_ADDITIONS = ["--no-textconv", "--submodule=short", "--date-order"]
ARGUMENTS = {"from": "from_ref", "to": "to_ref"}


def unsplit(text: str) -> str:
    return text.replace("{}", "")


def test_no_row_was_dropped() -> None:
    assert {section: len(rows) for section, rows in REFERENCE.items() if section != "_source"} == EXPECTED_COUNTS


def test_redaction() -> None:
    failures = [
        (source, expected, got)
        for source, expected in REFERENCE["redaction"]
        if (got := _apply(_SHARED, unsplit(source))) != unsplit(expected)
    ]
    assert failures == []


def test_redaction_only_ever_adds_to_what_php_removes() -> None:
    """The stricter rules change a row by hiding more. These are the rows they change."""
    changed = [
        (unsplit(source), unsplit(expected))
        for source, expected in REFERENCE["redaction"]
        if redact(unsplit(source)) != unsplit(expected)
    ]
    for source, _ in changed:
        assert "[REDACTED]" in redact(source)
        assert any(mark in source for mark in ("'", '"', "HTTPS", "@"))
    assert len(changed) == 23


@pytest.mark.parametrize(("source", "secret", "php"), REFERENCE["redactionLeaks"])
def test_what_php_lets_through_is_redacted(source: str, secret: str, php: str) -> None:
    assert secret in unsplit(php)
    assert secret not in redact(unsplit(source))
    assert "[REDACTED]" in redact(unsplit(source))


def test_from_output() -> None:
    failures = []
    for output, exit_code, code, message, code_number in REFERENCE["fromOutput"]:
        error = GitError.from_output(output, exit_code)
        if (error.code.value, str(error), error.exit_code) != (code, message, code_number):
            failures.append((output, error))
    assert failures == []


def test_executables() -> None:
    failures = []
    for name, path, path_ext, windows, files, asked, found, batch in REFERENCE["executables"]:
        seen: list[str] = []

        def nothing(candidate: str, seen: list[str] = seen) -> bool:
            seen.append(candidate)
            return False

        find_executable(name, path, path_ext, windows=windows, is_file=nothing)
        got = find_executable(name, path, path_ext, windows=windows, is_file=files.__contains__)
        if seen != asked or tuple(got) != (found, batch):
            failures.append((name, path, path_ext, windows, seen, asked, got, found, batch))
    assert failures == []


def test_absolute() -> None:
    rows = REFERENCE["absolute"]
    assert [row for row in rows if is_absolute(row[0], windows=row[1]) is not row[2]] == []


def replay(row: dict[str, Any]) -> tuple[dict[str, Any], StubProcessRunner]:
    outputs = [
        GitError.from_output(output["stderr"], output["exit"]) if isinstance(output, dict) else output
        for output in row["outputs"]
    ]
    runner = StubProcessRunner(outputs)
    repository = GitRepository(".", runner)
    arguments = {ARGUMENTS.get(name, name): value for name, value in row["args"].items()}
    answer: dict[str, Any] = {}
    try:
        result = getattr(repository, row["method"])(**arguments)
    except GitError as error:
        answer["error"] = [error.code.value, str(error), error.exit_code]
    else:
        if isinstance(result, list):
            answer["result"] = [item.to_dict() for item in result]
        else:
            answer["result"] = None if result is None else result.to_dict()
    calls = []
    for call in runner.calls:
        assert call[4] == repository.directory
        call = [*call[:4], "<dir>", *call[5:]]
        if call[6] == "diff":
            assert call[9:12] == DIFF_ADDITIONS
            del call[9:12]
        calls.append(call)
    answer["calls"] = calls
    answer["timeouts"] = runner.timeouts
    return answer, runner


def test_repository() -> None:
    failures = []
    for row in REFERENCE["repository"]:
        got, _ = replay(row)
        expected = {key: row[key] for key in ("result", "error", "calls", "timeouts") if key in row}
        if got != expected:
            failures.append((row["method"], row["args"], expected, got))
    assert failures[:3] == []


def test_every_method_php_has_was_replayed() -> None:
    methods = {row["method"] for row in REFERENCE["repository"]}
    assert methods == {
        name for name in vars(GitRepository) if not name.startswith("_") and callable(getattr(GitRepository, name))
    } - {"commit"}


@pytest.mark.parametrize("row", REFERENCE["credentialRemotes"], ids=lambda row: f"{row['method']} {row['args']}")
def test_a_remote_holding_a_credential_is_refused(row: dict[str, Any]) -> None:
    assert "hunter2" in json.dumps(row["result"])  # what PHP answers
    runner = StubProcessRunner()
    with pytest.raises(GitError) as caught:
        getattr(GitRepository(".", runner), row["method"])(**row["args"])
    assert caught.value.code.value == "invalid_argument"
    assert "hunter2" not in repr(caught.value)
    assert runner.calls == []


def test_commit_follows_the_node_package() -> None:
    """PHP has no commit(). The arguments and the summary are the ones in fancy-git-js."""
    runner = StubProcessRunner(["", "a\0b\0\0n\0e\0d\0subject\x1e\n"])
    commit = GitRepository(".", runner).commit("--amend", timeout=4)
    assert runner.calls[0][6:] == ["commit", "--message", "--amend"]
    assert runner.calls[1][6:7] == ["log"]
    assert "--max-count=1" in runner.calls[1]
    assert runner.timeouts == [4, 4]
    assert not isinstance(commit, OperationProposal)
    assert commit.subject == "subject"

    proposal = GitRepository(".", runner).commit("Fix typo", propose=True)
    assert isinstance(proposal, OperationProposal)
    assert proposal.to_dict() == {
        "operation": "commit",
        "arguments": {"message": "Fix typo"},
        "summary": "Commit staged changes: Fix typo",
    }
    assert len(runner.calls) == 2
