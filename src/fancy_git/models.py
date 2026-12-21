"""The normalized local models. `to_dict()` gives the JSON the PHP and Node packages give."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

ChangeKind = Literal["added", "modified", "deleted", "renamed", "copied", "untracked", "conflicted"]


@dataclass(frozen=True, slots=True)
class RepositoryInfo:
    root: str
    branch: str | None
    head: str | None
    bare: bool

    def to_dict(self) -> dict[str, Any]:
        return {"root": self.root, "branch": self.branch, "head": self.head, "bare": self.bare}


@dataclass(frozen=True, slots=True)
class FileChange:
    path: str
    index: ChangeKind | None
    worktree: ChangeKind | None
    previous_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Absent members are left out, as in PHP."""
        members = {
            "path": self.path,
            "index": self.index,
            "worktree": self.worktree,
            "previousPath": self.previous_path,
        }
        return {key: value for key, value in members.items() if value is not None}


@dataclass(frozen=True, slots=True)
class WorkingTreeStatus:
    branch: str | None
    upstream: str | None
    ahead: int
    behind: int
    files: tuple[FileChange, ...]
    clean: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "branch": self.branch,
            "upstream": self.upstream,
            "ahead": self.ahead,
            "behind": self.behind,
            "files": [file.to_dict() for file in self.files],
            "clean": self.clean,
        }


@dataclass(frozen=True, slots=True)
class Commit:
    id: str
    short_id: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: str
    subject: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "shortId": self.short_id,
            "parents": list(self.parents),
            "authorName": self.author_name,
            "authorEmail": self.author_email,
            "authoredAt": self.authored_at,
            "subject": self.subject,
        }


@dataclass(frozen=True, slots=True)
class Branch:
    name: str
    current: bool
    remote: bool
    target: str
    upstream: str | None = None

    def to_dict(self) -> dict[str, Any]:
        members: dict[str, Any] = {
            "name": self.name,
            "current": self.current,
            "remote": self.remote,
            "target": self.target,
        }
        if self.upstream is not None:
            members["upstream"] = self.upstream
        return members


@dataclass(frozen=True, slots=True)
class Diff:
    patch: str
    files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"patch": self.patch, "files": list(self.files)}


@dataclass(frozen=True, slots=True)
class OperationProposal:
    """What a mutation would do. Nothing has run."""

    operation: str
    arguments: Mapping[str, Any]
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {"operation": self.operation, "arguments": dict(self.arguments), "summary": self.summary}
