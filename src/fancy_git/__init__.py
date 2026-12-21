"""Headless Git with proposal-first mutations, secret redaction and normalized provider contracts."""

from __future__ import annotations

from .errors import (
    GitError,
    GitErrorCode,
    redact,
)
from .executable import (
    ExecutableMatch,
    find_executable,
    resolve_executable,
)
from .models import (
    Branch,
    ChangeKind,
    Commit,
    Diff,
    FileChange,
    OperationProposal,
    RepositoryInfo,
    WorkingTreeStatus,
)
from .process import (
    ProcessResult,
    ProcessRunner,
    SubprocessRunner,
)
from .provider import (
    CheckState,
    CheckSummary,
    ComparedCommit,
    Comparison,
    CreateIssueInput,
    CreateReviewInput,
    GitProvider,
    GitRemote,
    HostedRepository,
    IdentifiedRemote,
    Issue,
    IssueComment,
    IssueDetails,
    IssuePage,
    IssueProvider,
    IssueQuery,
    IssueState,
    ProviderRegistry,
    ProviderRepositoryRef,
    Review,
    ReviewDetails,
    ReviewPage,
    ReviewQuery,
    ReviewState,
    UpdateIssueInput,
    supports_issues,
)
from .repository import (
    GitRepository,
)

__version__ = "0.1.0"

__all__ = [
    "Branch",
    "ChangeKind",
    "CheckState",
    "CheckSummary",
    "Commit",
    "ComparedCommit",
    "Comparison",
    "CreateIssueInput",
    "CreateReviewInput",
    "Diff",
    "ExecutableMatch",
    "FileChange",
    "GitError",
    "GitErrorCode",
    "GitProvider",
    "GitRemote",
    "GitRepository",
    "HostedRepository",
    "IdentifiedRemote",
    "Issue",
    "IssueComment",
    "IssueDetails",
    "IssuePage",
    "IssueProvider",
    "IssueQuery",
    "IssueState",
    "OperationProposal",
    "ProcessResult",
    "ProcessRunner",
    "ProviderRegistry",
    "ProviderRepositoryRef",
    "RepositoryInfo",
    "Review",
    "ReviewDetails",
    "ReviewPage",
    "ReviewQuery",
    "ReviewState",
    "SubprocessRunner",
    "UpdateIssueInput",
    "WorkingTreeStatus",
    "find_executable",
    "redact",
    "resolve_executable",
    "supports_issues",
]
