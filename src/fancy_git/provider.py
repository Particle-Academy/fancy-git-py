"""The normalized contract hosted-provider adapters implement.

Refs, inputs and results are plain JSON-shaped dictionaries with the same keys as
in the PHP and Node packages, so they cross a queue, an API or an agent tool as
they are.
"""

from __future__ import annotations

from typing import Any, Literal, NamedTuple, NotRequired, Protocol, TypedDict, TypeGuard, runtime_checkable

ReviewState = Literal["open", "merged", "closed", "draft"]
CheckState = Literal["queued", "running", "passed", "failed", "cancelled", "skipped", "unknown"]
IssueState = Literal["open", "closed"]


class GitRemote(TypedDict):
    fetchUrl: str
    name: NotRequired[str]
    pushUrl: NotRequired[str]


class ProviderRepositoryRef(TypedDict):
    provider: str
    owner: str
    name: str
    baseUrl: NotRequired[str]


class HostedRepository(ProviderRepositoryRef):
    id: str
    webUrl: str
    defaultBranch: str
    private: bool
    description: str | None


class Review(TypedDict):
    id: str
    number: int
    title: str
    state: ReviewState
    webUrl: str
    sourceBranch: str
    targetBranch: str
    author: str


class ReviewDetails(Review):
    body: str | None
    mergeable: NotRequired[bool | None]
    createdAt: str
    updatedAt: str


class ReviewPage(TypedDict):
    items: list[Review]
    nextCursor: NotRequired[str | None]
    total: NotRequired[int | None]


class ReviewQuery(TypedDict, total=False):
    state: ReviewState
    cursor: str
    limit: int


class CreateReviewInput(TypedDict):
    title: str
    sourceBranch: str
    targetBranch: str
    body: NotRequired[str | None]
    draft: NotRequired[bool | None]


class ComparedCommit(TypedDict):
    id: str
    shortId: str
    parents: list[str]
    authorName: str
    authorEmail: str
    authoredAt: str
    subject: str


class Comparison(TypedDict):
    aheadBy: int
    behindBy: int
    commits: list[ComparedCommit]
    patchUrl: NotRequired[str]


class CheckSummary(TypedDict):
    id: str
    name: str
    state: CheckState
    webUrl: NotRequired[str | None]
    startedAt: NotRequired[str | None]
    completedAt: NotRequired[str | None]


class Issue(TypedDict):
    id: str
    number: int
    title: str
    state: IssueState
    webUrl: str
    author: str
    labels: list[str]
    assignees: list[str]
    createdAt: str
    updatedAt: str
    extensions: NotRequired[dict[str, Any]]


class IssueDetails(Issue):
    body: str | None
    closedAt: str | None
    commentCount: int | None


class IssuePage(TypedDict):
    items: list[Issue]
    nextCursor: NotRequired[str | None]
    total: NotRequired[int | None]


class IssueQuery(TypedDict, total=False):
    state: str
    labels: list[str]
    assignee: str
    search: str
    cursor: str
    limit: int


class CreateIssueInput(TypedDict):
    title: str
    body: NotRequired[str]
    labels: NotRequired[list[str]]
    assignees: NotRequired[list[str]]


class UpdateIssueInput(TypedDict, total=False):
    """Only the keys present are sent, so nothing someone else changed is overwritten."""

    title: str
    body: str
    state: IssueState
    labels: list[str]
    assignees: list[str]


class IssueComment(TypedDict):
    id: str
    webUrl: str


@runtime_checkable
class GitProvider(Protocol):
    @property
    def kind(self) -> str: ...

    def identify(self, remote: GitRemote) -> ProviderRepositoryRef | None: ...

    def repository(self, ref: ProviderRepositoryRef) -> HostedRepository: ...

    def list_reviews(self, ref: ProviderRepositoryRef, query: ReviewQuery | None = None) -> ReviewPage: ...

    def get_review(self, ref: ProviderRepositoryRef, number: int) -> ReviewDetails: ...

    def create_review(self, ref: ProviderRepositoryRef, input: CreateReviewInput) -> Review: ...

    def compare(self, ref: ProviderRepositoryRef, base: str, head: str) -> Comparison: ...

    def checks(self, ref: ProviderRepositoryRef, revision: str) -> list[CheckSummary]: ...


@runtime_checkable
class IssueProvider(Protocol):
    """Issue tracking, as a separate contract.

    A remote with no tracker is a perfectly good `GitProvider`, so an adapter opts
    in and a caller asks `supports_issues(provider)` first.
    """

    def list_issues(self, ref: ProviderRepositoryRef, query: IssueQuery | None = None) -> IssuePage: ...

    def get_issue(self, ref: ProviderRepositoryRef, number: int) -> IssueDetails: ...

    def create_issue(self, ref: ProviderRepositoryRef, input: CreateIssueInput) -> Issue: ...

    def update_issue(self, ref: ProviderRepositoryRef, number: int, input: UpdateIssueInput) -> Issue: ...

    def comment_on_issue(self, ref: ProviderRepositoryRef, number: int, body: str) -> IssueComment: ...


def supports_issues(provider: object) -> TypeGuard[IssueProvider]:
    """Whether this provider tracks issues."""
    return isinstance(provider, IssueProvider)


class IdentifiedRemote(NamedTuple):
    provider: GitProvider
    ref: ProviderRepositoryRef


class ProviderRegistry:
    """The adapters an application has, by kind."""

    def __init__(self) -> None:
        self._providers: dict[str, GitProvider] = {}

    def register(self, provider: GitProvider) -> ProviderRegistry:
        """Add an adapter. One with the same kind replaces the earlier one, in its place."""
        self._providers[provider.kind] = provider
        return self

    def get(self, kind: str) -> GitProvider | None:
        return self._providers.get(kind)

    def identify(self, remote: GitRemote) -> IdentifiedRemote | None:
        """The first adapter that recognises this remote, with its repository ref."""
        for provider in self._providers.values():
            ref = provider.identify(remote)
            if ref is not None:
                return IdentifiedRemote(provider, ref)
        return None
