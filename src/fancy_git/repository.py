"""Local Git operations. Every mutation can be proposed before it runs."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from operator import index

from ._php import falsy, trim
from .errors import GitError, GitErrorCode, redact
from .models import Branch, ChangeKind, Commit, Diff, FileChange, OperationProposal, RepositoryInfo, WorkingTreeStatus
from .process import ProcessRunner, SubprocessRunner

_FIELD = "\x1f"
_RECORD = "\x1e"

# log() prints text a repository's authors chose, and an author name or a subject
# can hold _FIELD or _RECORD, so a commit could forge fields. A commit cannot hold
# NUL. git spells it %x00 in the format, since an argument cannot carry one. Ref
# names cannot hold control characters, so branches() keeps _FIELD.
_LOG_FIELD = "\0"

_CHANGES: dict[str, ChangeKind | None] = {
    ".": None,
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "U": "conflicted",
    "?": "untracked",
}


class GitRepository:
    """A working tree on disk, through the system's `git`.

    `timeout` on every method is in seconds; leaving it out uses the runner's.
    Mutations return None once they ran, or an `OperationProposal` with
    `propose=True`, which runs nothing.
    """

    def __init__(self, directory: str | os.PathLike[str], runner: ProcessRunner | None = None) -> None:
        given = os.fspath(directory)
        try:
            self.directory = os.path.realpath(given, strict=True)
        except (OSError, ValueError):
            self.directory = given
        self._runner: ProcessRunner = SubprocessRunner() if runner is None else runner

    # ---------------------------------------------------------------- reads

    def info(self, *, timeout: float | None = None) -> RepositoryInfo:
        root = trim(self._git(["rev-parse", "--show-toplevel"], timeout))
        bare = trim(self._git(["rev-parse", "--is-bare-repository"], timeout)) == "true"
        branch = trim(self._git(["branch", "--show-current"], timeout))
        head: str | None
        try:
            head = trim(self._git(["rev-parse", "HEAD"], timeout))
        except Exception:  # a repository with no commits yet
            head = None
        return RepositoryInfo(root, None if falsy(branch) else branch, head, bare)

    def status(self, *, timeout: float | None = None) -> WorkingTreeStatus:
        output = self._git(["status", "--porcelain=v2", "--branch", "-z"], timeout)
        records = iter([record for record in output.split("\0") if record != ""])
        branch: str | None = None
        upstream: str | None = None
        ahead = behind = 0
        files: list[FileChange] = []

        for record in records:
            if record.startswith("# branch.head "):
                branch = None if record[14:] == "(detached)" else record[14:]
            elif record.startswith("# branch.upstream "):
                upstream = record[18:]
            elif record.startswith("# branch.ab "):
                if match := re.search(r"\+(\d+) -(\d+)", record, re.ASCII):
                    ahead, behind = int(match[1]), int(match[2])
            elif record.startswith("? "):
                files.append(FileChange(record[2:], None, "untracked"))
            elif record.startswith(("1 ", "2 ")):
                renamed = record.startswith("2 ")
                parts = record.split(" ")
                files.append(
                    FileChange(
                        " ".join(parts[9 if renamed else 8 :]),
                        _change(parts[1][0:1]),
                        _change(parts[1][1:2]),
                        next(records, None) if renamed else None,
                    )
                )
            elif record.startswith("u "):
                files.append(FileChange(" ".join(record.split(" ")[10:]), "conflicted", "conflicted"))

        return WorkingTreeStatus(branch, upstream, ahead, behind, tuple(files), not files)

    def log(
        self, ref: str | None = None, *, limit: int = 50, skip: int = 0, timeout: float | None = None
    ) -> list[Commit]:
        layout = "%x00".join(["%H", "%h", "%P", "%an", "%ae", "%aI", "%s"]) + _RECORD
        args = ["log", f"--format={layout}", f"--max-count={index(limit)}", f"--skip={index(skip)}"]
        if ref is not None:
            _refuse_option(ref, "log ref")
            args.append(ref)

        commits = []
        for record in _records(self._git(args, timeout)):
            commit_id, short_id, parents, name, email, authored_at, subject = _fields(record, _LOG_FIELD, 7)
            lineage = tuple(parents.split(" ")) if parents != "" else ()
            commits.append(Commit(commit_id, short_id, lineage, name, email, authored_at, subject))
        return commits

    def diff(
        self,
        from_ref: str | None = None,
        to_ref: str | None = None,
        *,
        staged: bool = False,
        paths: Sequence[str] = (),
        timeout: float | None = None,
    ) -> Diff:
        # --no-textconv: a repository's config can name a textconv program.
        # --submodule=short: git's default. The inline format starts a second git in
        # the submodule, which these options do not reach. --date-order: it changes
        # nothing in a diff, but `git diff --no-index` rejects it, and git switches
        # to that mode by itself when two arguments point outside the repository,
        # which would make this method a way to read any file on the machine.
        args = ["diff", "--no-ext-diff", "--binary", "--no-textconv", "--submodule=short", "--date-order"]
        if staged:
            args.append("--cached")
        for ref in (from_ref, to_ref):
            if ref is not None:
                _refuse_option(ref, "diff ref")
                args.append(ref)
        listed = _paths(paths)
        if listed:
            args += ["--", *listed]
        patch = self._git(args, timeout)
        return Diff(patch, _diff_files(patch))

    def branches(self, *, timeout: float | None = None) -> list[Branch]:
        names = ["%(refname:short)", "%(HEAD)", "%(objectname)", "%(upstream:short)", "%(refname)"]
        layout = _FIELD.join(names) + _RECORD
        output = self._git(["for-each-ref", f"--format={layout}", "refs/heads", "refs/remotes"], timeout)
        branches = []
        for record in _records(output):
            name, head, target, upstream, refname = _fields(record, _FIELD, 5)
            branches.append(Branch(name, head == "*", refname.startswith("refs/remotes/"), target, upstream or None))
        return branches

    # ------------------------------------------------------------ mutations

    def stage(
        self, paths: Sequence[str], *, propose: bool = False, timeout: float | None = None
    ) -> OperationProposal | None:
        listed = _paths(paths)
        if propose:
            return OperationProposal("stage", {"paths": listed}, f"Stage {len(listed)} path(s)")
        self._git(["add", "--", *listed], timeout)
        return None

    def unstage(
        self, paths: Sequence[str], *, propose: bool = False, timeout: float | None = None
    ) -> OperationProposal | None:
        listed = _paths(paths)
        if propose:
            return OperationProposal("unstage", {"paths": listed}, f"Unstage {len(listed)} path(s)")
        self._git(["restore", "--staged", "--", *listed], timeout)
        return None

    def commit(
        self, message: str, *, propose: bool = False, timeout: float | None = None
    ) -> OperationProposal | Commit:
        """Commit what is staged and return the new commit. The Node package has this; PHP does not."""
        if propose:
            return OperationProposal("commit", {"message": message}, f"Commit staged changes: {message}")
        self._git(["commit", "--message", message], timeout)
        return self.log(limit=1, timeout=timeout)[0]

    def checkout(self, target: str, *, propose: bool = False, timeout: float | None = None) -> OperationProposal | None:
        _refuse_option(target, "checkout target")
        if propose:
            return OperationProposal("checkout", {"target": target}, f"Check out {target}")
        self._git(["checkout", target], timeout)
        return None

    def fetch(
        self, remote: str = "origin", *, propose: bool = False, timeout: float | None = None
    ) -> OperationProposal | None:
        _refuse_unsafe_remote(remote)
        if propose:
            return OperationProposal("fetch", {"remote": remote}, f"Fetch {remote}")
        self._git(["fetch", "--progress", remote], timeout)
        return None

    def pull(
        self,
        remote: str | None = None,
        branch: str | None = None,
        *,
        propose: bool = False,
        timeout: float | None = None,
    ) -> OperationProposal | None:
        if remote is not None:
            _refuse_unsafe_remote(remote)
        if branch is not None:
            _refuse_option(branch, "branch")
        if propose:
            return OperationProposal("pull", {"remote": remote, "branch": branch}, "Pull remote changes")
        self._git(["pull", "--ff-only", *[value for value in (remote, branch) if value is not None]], timeout)
        return None

    def push(
        self,
        remote: str = "origin",
        branch: str | None = None,
        *,
        propose: bool = False,
        timeout: float | None = None,
    ) -> OperationProposal | None:
        _refuse_unsafe_remote(remote)
        if branch is not None:
            _refuse_option(branch, "branch")
        if propose:
            return OperationProposal("push", {"remote": remote, "branch": branch}, f"Push to {remote}")
        self._git(["push", "--progress", remote, *([] if branch is None else [branch])], timeout)
        return None

    # ------------------------------------------------------------- plumbing

    def _git(self, args: list[str], timeout: float | None) -> str:
        # Defense in depth: the ext:: remote helper is off for every invocation, so
        # it can never run a command even if a call path forgets to check a remote.
        command = ["git", "-c", "protocol.ext.allow=never", "-C", self.directory, "--no-pager", *args]
        return self._runner.run(command, timeout).stdout


def _change(code: str) -> ChangeKind | None:
    return _CHANGES.get(code, "conflicted")


def _paths(paths: Sequence[str]) -> list[str]:
    if isinstance(paths, str):
        raise TypeError("paths is a list of paths, not one string.")
    return list(paths)


def _records(output: str) -> list[str]:
    """Split on the record separator and its newline.

    git ends every line of a --format with its own newline, so splitting on the
    separator alone leaves that newline behind as a row. Nothing else is trimmed,
    so a record's own text survives. A runner may hand back CRLF, or a final
    record without its newline.
    """
    output = output.replace(f"{_RECORD}\r\n", f"{_RECORD}\n")
    if output.endswith(_RECORD):
        output += "\n"
    return [record for record in output.split(f"{_RECORD}\n") if record != ""]


def _fields(record: str, separator: str, count: int) -> list[str]:
    """Exactly `count` fields, the last keeping any separator of its own."""
    fields = record.split(separator, count - 1)
    if len(fields) != count:
        raise GitError(
            GitErrorCode.UNKNOWN,
            f"Unexpected git output: expected {count} fields in a record, found {len(fields)}.",
        )
    return fields


def _refuse_option(value: str, label: str) -> None:
    """Refs and remotes can come from an untrusted caller, and git would run `--upload-pack=<cmd>`."""
    if value.startswith("-"):
        raise GitError(GitErrorCode.INVALID_ARGUMENT, f"Refusing {label} that resembles a command-line option: {value}")


def _refuse_unsafe_remote(remote: str) -> None:
    _refuse_option(remote, "remote")
    # `ext::sh -c ...` and `fd::...` are the transports that can run a local command.
    if re.match(r"(?:ext|fd)::", remote, re.ASCII | re.IGNORECASE):
        raise GitError(GitErrorCode.INVALID_ARGUMENT, f"Refusing remote using a disallowed transport helper: {remote}")
    # A credential here would show in the process list, in the proposal and in git's own output.
    if redact(remote) != remote:
        raise GitError(
            GitErrorCode.INVALID_ARGUMENT,
            "Refusing a remote that contains a credential. Use a named remote or a plain URL, "
            "and let a git credential helper supply the credential.",
        )


def _diff_files(patch: str) -> tuple[str, ...]:
    """The files a patch changes, by the name each has afterwards.

    ``diff --git a/X b/Y`` cannot be split at `` b/``, because a path may contain
    it. A rename or a copy names its target on a line of its own; in every other
    header both halves are the same path, so its length says where it splits.
    Every line of a file's content starts with a space, ``+`` or ``-``, so none
    of it can pass for one of these lines.
    """
    files: list[str | None] = []
    for kind, text in re.findall(r"^(diff --git|rename to|copy to) (.*)$", patch, re.MULTILINE):
        if kind != "diff --git":
            files[-1] = text
            continue
        path = text[2 : 2 + (len(text) - 5) // 2]
        files.append(path if text == f"a/{path} b/{path}" else None)
    # A path git writes in quotes is left out, as AGENTS.md says.
    return tuple(file for file in files if file is not None and not file.startswith('"'))
