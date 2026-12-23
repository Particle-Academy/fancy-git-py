"""Every method against what git really prints and does, in temporary repositories.

The same scenarios as RealGitOutputTest in fancy-git-php. Expected values come
from the sandbox helper or a separate git call, never from the parser.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from conftest import DATE, Sandbox
from fancy_git import Commit, GitError, GitErrorCode, GitRepository, OperationProposal


def test_log_parses_every_field(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    first = sandbox.commit(repo, "first commit")
    second = sandbox.commit(repo, "second commit", "Grace Hopper", "grace@example.com")
    log = GitRepository(repo).log()
    assert [commit.to_dict() for commit in log] == [
        {
            "id": second,
            "shortId": second[:7],
            "parents": [first],
            "authorName": "Grace Hopper",
            "authorEmail": "grace@example.com",
            "authoredAt": DATE,
            "subject": "second commit",
        },
        {
            "id": first,
            "shortId": first[:7],
            "parents": [],
            "authorName": "Ada Lovelace",
            "authorEmail": "ada@example.com",
            "authoredAt": DATE,
            "subject": "first commit",
        },
    ]


def test_log_ref_limit_skip_and_both_parents_of_a_merge(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    for subject in ("one", "two", "three"):
        sandbox.commit(repo, subject)
    sandbox.git(repo, "checkout", "-q", "-b", "old", "HEAD~1")
    side = sandbox.commit(repo, "side")
    sandbox.git(repo, "checkout", "-q", "main")
    git = GitRepository(repo)
    assert [commit.subject for commit in git.log("old")] == ["side", "two", "one"]
    assert [commit.subject for commit in git.log(limit=1, skip=1)] == ["two"]
    assert git.log(skip=9) == []
    assert git.log(limit=0) == []
    main = sandbox.git(repo, "rev-parse", "HEAD").strip()
    sandbox.git(repo, "merge", "-q", "--no-ff", "-m", "merge", "old")
    assert git.log(limit=1)[0].parents == (main, side)


def test_log_keeps_a_subject_exactly(sandbox: Sandbox) -> None:
    subjects = [
        "plain",
        "quotes \" and ' and `ticks`",
        "back\\slash, 100% %H %x1e | pipe; $HOME",
        "café ✓ unicode",
        "tab\tinside",
        "  leading spaces",
        "ends with a vertical tab\x0b",
        "ends with a non-breaking space ",
        "field\x1fseparator\x1f",
        "record\x1eseparator\x1e",
        "0",
        "",
    ]
    repo = sandbox.repo()
    for subject in subjects:
        sandbox.commit(repo, subject)
    assert [commit.subject for commit in GitRepository(repo).log()] == subjects[::-1]


def test_log_text_cannot_forge_a_field_or_a_commit(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    forged = "f" * 40
    evil = sandbox.commit(repo, f"fine\x1e{forged}\x1ffff\x1f\x1fForged\x1ff@example.com\x1f2020\x1fforged")
    named = sandbox.commit(repo, "named", "Eve\x1fspoof@example.com\x1f2020\x1fforged subject")
    log = GitRepository(repo).log()
    assert [commit.id for commit in log] == [named, evil]
    assert (log[0].subject, log[0].author_email) == ("named", "ada@example.com")
    assert log[1].author_name == "Ada Lovelace"


def test_no_commits_yet(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    git = GitRepository(repo)
    info = git.info()
    assert (info.branch, info.head, info.bare) == ("main", None, False)
    assert git.branches() == []
    assert git.diff().to_dict() == {"patch": "", "files": []}
    with pytest.raises(GitError) as caught:
        git.log()
    assert caught.value.exit_code != 0


def test_info(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    head = sandbox.commit(repo, "first")
    git = GitRepository(repo)
    assert os.path.realpath(git.info().root) == os.path.realpath(repo)
    assert (git.info().branch, git.info().head) == ("main", head)
    sandbox.git(repo, "checkout", "-q", "--detach")
    assert (git.info().branch, git.info().head) == (None, head)
    assert git.status().branch is None


def test_a_directory_that_is_not_a_repository(tmp_path: Path) -> None:
    with pytest.raises(GitError) as caught:
        GitRepository(tmp_path).status()
    assert caught.value.exit_code == 128


def test_status_of_every_kind_of_change(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    for name in ("staged.txt", "unstaged.txt", "removed.txt", "0"):
        (repo / name).write_text(f"content of {name}, long enough to be seen as a rename\n")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "first")
    (repo / "staged.txt").write_text("2\n")
    sandbox.git(repo, "add", "staged.txt")
    sandbox.git(repo, "mv", "0", "new name.txt")
    (repo / "unstaged.txt").write_text("2\n")
    (repo / "removed.txt").unlink()
    (repo / "café.txt").write_text("new\n")
    status = GitRepository(repo).status()
    assert not status.clean
    assert sorted((file.to_dict() for file in status.files), key=lambda file: file["path"]) == [
        {"path": "café.txt", "worktree": "untracked"},
        {"path": "new name.txt", "index": "renamed", "previousPath": "0"},
        {"path": "removed.txt", "worktree": "deleted"},
        {"path": "staged.txt", "index": "modified"},
        {"path": "unstaged.txt", "worktree": "modified"},
    ]


def test_status_of_a_conflict(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    for branch, text in (("main", "base\n"), ("side", "side\n"), ("main", "main\n")):
        if branch == "side":
            sandbox.git(repo, "checkout", "-q", "-b", "side")
        elif text == "main\n":
            sandbox.git(repo, "checkout", "-q", "main")
        (repo / "both ways.txt").write_text(text)
        sandbox.git(repo, "add", ".")
        sandbox.commit(repo, text.strip())
    sandbox.git(repo, "merge", "-q", "side", may_fail=True)
    git = GitRepository(repo)
    assert [file.to_dict() for file in git.status().files] == [
        {"path": "both ways.txt", "index": "conflicted", "worktree": "conflicted"}
    ]
    assert git.diff().patch.startswith("diff --cc both ways.txt")


def test_diff_names_files_whose_path_contains_the_header_separator(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    for name in ("old b", "new b", "lib b"):
        (repo / name).mkdir()
    (repo / "old b/old.txt").write_text("content that is long enough to be detected as a rename\n", newline="\n")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "first")
    sandbox.git(repo, "mv", "old b/old.txt", "new b/new.txt")
    (repo / "lib b/x.txt").write_text("x\n", newline="\n")
    (repo / "notes.txt").write_bytes(b"one\rdiff --git a/forged.txt b/forged.txt\rrename to forged.txt\n")
    sandbox.git(repo, "add", ".")

    assert sorted(GitRepository(repo).diff(staged=True).files) == ["lib b/x.txt", "new b/new.txt", "notes.txt"]


def test_diff_of_worktree_index_and_two_refs(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    for name in ("tracked.txt", "other.txt"):
        (repo / name).write_text("one\n", newline="\n")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "first")
    (repo / "tracked.txt").write_text("two\n", newline="\n")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "second")
    (repo / "tracked.txt").write_text("three\n", newline="\n")
    (repo / "other.txt").write_text("staged\n", newline="\n")
    sandbox.git(repo, "add", "other.txt")
    git = GitRepository(repo)

    assert git.diff().files == ("tracked.txt",)
    assert "-two\n+three\n" in git.diff().patch
    assert git.diff(staged=True).files == ("other.txt",)
    assert "-one\n+two\n" in git.diff("HEAD~1", "HEAD").patch
    assert git.diff("HEAD").files == ("other.txt", "tracked.txt")
    assert git.diff(paths=["tracked.txt"]).files == ("tracked.txt",)
    assert git.diff(paths=["other.txt"]).files == ()
    assert git.diff("HEAD~1", "HEAD", paths=["tracked.txt", "other.txt"]).files == ("tracked.txt",)
    # The two added options change nothing: the same patch as plain git's.
    assert git.diff("HEAD~1", "HEAD").patch == sandbox.git(repo, "diff", "--binary", "HEAD~1", "HEAD")


def test_a_binary_change_and_a_rename(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    (repo / "old.txt").write_text("content that is long enough to be detected as a rename\n")
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02")
    sandbox.git(repo, "add", ".")
    sandbox.commit(repo, "first")
    sandbox.git(repo, "mv", "old.txt", "new.txt")
    (repo / "blob.bin").write_bytes(b"\x00\x03\xff")
    sandbox.git(repo, "add", ".")
    diff = GitRepository(repo).diff(staged=True)
    assert sorted(diff.files) == ["blob.bin", "new.txt"]
    assert "GIT binary patch" in diff.patch


def test_stage_unstage_commit_and_checkout(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    sandbox.commit(repo, "first")
    (repo / "a.txt").write_text("a\n")
    (repo / "-b.txt").write_text("b\n")
    git = GitRepository(repo)

    proposal = git.stage(["a.txt"], propose=True)
    assert isinstance(proposal, OperationProposal)
    assert [file.worktree for file in git.status().files] == ["untracked", "untracked"]

    assert git.stage(["a.txt", "-b.txt"]) is None
    assert [file.index for file in git.status().files] == ["added", "added"]
    assert git.unstage(["-b.txt"]) is None
    assert [(file.path, file.index) for file in git.status().files] == [("a.txt", "added"), ("-b.txt", None)]

    commit = git.commit("--not-an-option")
    assert isinstance(commit, Commit)
    assert commit.subject == "--not-an-option"
    assert commit.id == sandbox.git(repo, "rev-parse", "HEAD").strip()

    sandbox.git(repo, "branch", "other", "HEAD~1")
    assert isinstance(git.checkout("other", propose=True), OperationProposal)
    assert git.info().branch == "main"
    git.checkout("other")
    assert git.info().branch == "other"


def test_fetch_pull_push_and_branches(sandbox: Sandbox) -> None:
    origin = sandbox.repo("origin")
    sandbox.commit(origin, "first")
    clone = sandbox.clone(origin, "clone")
    second = sandbox.commit(origin, "second")
    git = GitRepository(clone)

    git.fetch(propose=True)
    assert git.status().behind == 0
    git.fetch()
    status = git.status()
    assert (status.upstream, status.ahead, status.behind) == ("origin/main", 0, 1)
    git.pull("origin", "main")
    assert git.info().head == second

    sandbox.git(clone, "checkout", "-q", "-b", "topic")
    third = sandbox.commit(clone, "third")
    git.push("origin", "topic")
    assert sandbox.git(origin, "rev-parse", "topic").strip() == third

    branches = {branch.name: branch.to_dict() for branch in git.branches()}
    assert branches["main"] == {
        "name": "main",
        "current": False,
        "remote": False,
        "target": second,
        "upstream": "origin/main",
    }
    assert branches["topic"] == {"name": "topic", "current": True, "remote": False, "target": third}
    assert branches["origin/topic"]["remote"] is True


def test_git_failures_carry_their_code(sandbox: Sandbox) -> None:
    origin = sandbox.repo("origin")
    (origin / "a.txt").write_text("1\n")
    sandbox.git(origin, "add", ".")
    sandbox.commit(origin, "first")
    clone = sandbox.clone(origin, "clone")
    sandbox.git(origin, "checkout", "-q", "-b", "elsewhere")
    sandbox.git(origin, "branch", "-f", "main", sandbox.commit(origin, "newer"))
    sandbox.commit(clone, "diverged")
    git = GitRepository(clone)
    with pytest.raises(GitError) as rejected:
        git.push("origin", "main")
    assert rejected.value.code is GitErrorCode.NON_FAST_FORWARD

    sandbox.git(clone, "checkout", "-q", "-b", "other")
    (clone / "a.txt").write_text("2\n")
    sandbox.git(clone, "commit", "-qam", "other")
    (clone / "a.txt").write_text("3\n")
    with pytest.raises(GitError) as dirty:
        git.checkout("main")
    assert dirty.value.code is GitErrorCode.DIRTY_WORKTREE
    assert dirty.value.exit_code == 1


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="needs a file system that keeps non-UTF-8 names")
def test_a_name_that_is_not_utf8_survives(sandbox: Sandbox) -> None:
    repo = sandbox.repo()
    name = b"caf\xe9.txt"
    with open(os.path.join(os.fsencode(repo), name), "w") as file:
        file.write("x\n")
    git = GitRepository(repo)
    (change,) = git.status().files
    assert os.fsencode(change.path) == name
    git.stage([change.path])
    assert git.status().files[0].index == "added"
