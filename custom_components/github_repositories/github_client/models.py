"""Typed models returned by the GitHub client.

Every model is a frozen dataclass with ``to_dict()`` and ``from_dict()``: the integration stores them as JSON.
Datetimes are timezone-aware UTC.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Self, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping


def _to_json(value: Any) -> Any:  # pylint: disable=too-many-return-statements
    """Convert a model value into a JSON-safe value.

    Args:
        value (Any): A dataclass, datetime, enum, collection or plain JSON value.

    Returns:
        Any: The JSON-safe equivalent.

    """
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _to_json(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, frozenset | set):
        return sorted(_to_json(item) for item in cast("Iterable[Any]", value))
    if isinstance(value, list | tuple):
        return [_to_json(item) for item in cast("Iterable[Any]", value)]
    if isinstance(value, dict):
        return {str(key): _to_json(item) for key, item in cast("dict[Any, Any]", value).items()}
    return value


def parse_datetime(value: str) -> datetime:
    """Parse an ISO 8601 timestamp into an aware UTC datetime.

    Args:
        value (str): The timestamp, with a ``Z`` or an offset; a naive one is taken as UTC.

    Returns:
        datetime: The timestamp in UTC.

    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _optional_datetime(value: str | None) -> datetime | None:
    """Parse an optional ISO 8601 timestamp.

    Args:
        value (str | None): The timestamp or ``None``.

    Returns:
        datetime | None: The parsed timestamp, or ``None``.

    """
    return parse_datetime(value) if value else None


class _Model:  # pylint: disable=too-few-public-methods
    """Shared ``to_dict`` of the models.

    Attributes:
        __slots__ (tuple): Slots.

    """

    __slots__ = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the model as a JSON-safe dictionary.

        Returns:
            dict[str, Any]: The fields of the model, recursively converted.

        """
        result: dict[str, Any] = _to_json(self)
        return result


class UnreachableReason(StrEnum):
    """Why a repository could not be read.

    Attributes:
        NOT_FOUND (str): Not found.
        FORBIDDEN (str): Forbidden.
        ERROR (str): Error.

    """

    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    ERROR = "error"


@dataclass(frozen=True, slots=True, kw_only=True)
class Unreachable(_Model):
    """A requested repository that GitHub did not return.

    Attributes:
        reason (UnreachableReason): Reason.
        message (str | None): Message.

    """

    reason: UnreachableReason
    message: str | None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(reason=UnreachableReason(data["reason"]), message=data.get("message"))


@dataclass(frozen=True, slots=True, kw_only=True)
class RateLimit(_Model):
    """The state of one rate-limit resource (``core``, ``graphql``).

    Attributes:
        limit (int): Limit.
        remaining (int): Remaining.
        used (int): Used.
        reset_at (datetime): Reset at.

    """

    limit: int
    remaining: int
    used: int
    reset_at: datetime

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            limit=data["limit"],
            remaining=data["remaining"],
            used=data["used"],
            reset_at=parse_datetime(data["reset_at"]),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ViewerIdentity(_Model):
    """The account that owns the token.

    Attributes:
        node_id (str): Node id.
        database_id (int): Database id.
        login (str): Login.
        url (str): Url.

    """

    node_id: str
    database_id: int
    login: str
    url: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(node_id=data["node_id"], database_id=data["database_id"], login=data["login"], url=data["url"])


@dataclass(frozen=True, slots=True, kw_only=True)
class Viewer(ViewerIdentity):
    """The account that owns the token, with its counters.

    Attributes:
        followers (int): Followers.
        following (int): Following.
        public_gists (int | None): Public gists; ``None`` when GitHub does not return it.
        public_repositories (int): Public repositories.
        private_repositories (int | None): Private repositories the token can see; ``None`` in an older cache.

    """

    followers: int
    following: int
    public_gists: int | None
    public_repositories: int
    private_repositories: int | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            node_id=data["node_id"],
            database_id=data["database_id"],
            login=data["login"],
            url=data["url"],
            followers=data["followers"],
            following=data["following"],
            public_gists=data["public_gists"],
            public_repositories=data["public_repositories"],
            private_repositories=data.get("private_repositories"),
        )


def _summary_kwargs(data: Mapping[str, Any]) -> dict[str, Any]:
    """Read the fields shared by ``RepositorySummary`` and ``Repository``.

    Args:
        data (Mapping[str, Any]): The dictionary to read.

    Returns:
        dict[str, Any]: The keyword arguments of the summary fields.

    """
    return {
        "node_id": data["node_id"],
        "database_id": data["database_id"],
        "name": data["name"],
        "name_with_owner": data["name_with_owner"],
        "url": data["url"],
        "is_private": data["is_private"],
        "is_archived": data["is_archived"],
        "is_fork": data["is_fork"],
        "is_mirror": data["is_mirror"],
        "is_template": data["is_template"],
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class RepositorySummary(_Model):  # pylint: disable=too-many-instance-attributes
    """A repository as listed in the config flow.

    Attributes:
        node_id (str): Node id.
        database_id (int): Database id.
        name (str): Name.
        name_with_owner (str): Name with owner.
        url (str): Url.
        is_private (bool): Is private.
        is_archived (bool): Is archived.
        is_fork (bool): Is fork.
        is_mirror (bool): Is mirror.
        is_template (bool): Is template.

    """

    node_id: str
    database_id: int
    name: str
    name_with_owner: str
    url: str
    is_private: bool
    is_archived: bool
    is_fork: bool
    is_mirror: bool
    is_template: bool

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(**_summary_kwargs(data))


@dataclass(frozen=True, slots=True, kw_only=True)
class Commit(_Model):
    """The latest commit of the default branch.

    Attributes:
        message_headline (str): Message headline.
        sha (str): Sha.
        url (str): Url.
        committed_at (datetime | None): Commit date.

    """

    message_headline: str
    sha: str
    url: str
    committed_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            message_headline=data["message_headline"],
            sha=data["sha"],
            url=data["url"],
            committed_at=_optional_datetime(data.get("committed_at")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Item(_Model):
    """An issue, a pull request or a discussion.

    Attributes:
        title (str): Title.
        number (int): Number.
        url (str): Url.
        created_at (datetime | None): Creation date.

    """

    title: str
    number: int
    url: str
    created_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            title=data["title"],
            number=data["number"],
            url=data["url"],
            created_at=_optional_datetime(data.get("created_at")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Release(_Model):
    """The latest release; ``downloads`` sums the first 100 assets.

    Attributes:
        name (str | None): Name.
        tag (str): Tag.
        url (str): Url.
        downloads (int): Downloads.
        published_at (datetime | None): Publication date.

    """

    name: str | None
    tag: str
    url: str
    downloads: int
    published_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            name=data.get("name"),
            tag=data["tag"],
            url=data["url"],
            downloads=data["downloads"],
            published_at=_optional_datetime(data.get("published_at")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Tag(_Model):
    """The latest tag.

    Attributes:
        name (str): Name.
        url (str | None): Url.
        committed_at (datetime | None): Date of the commit the tag points to.

    """

    name: str
    url: str | None
    committed_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(name=data["name"], url=data.get("url"), committed_at=_optional_datetime(data.get("committed_at")))


@dataclass(frozen=True, slots=True, kw_only=True)
class Activity(_Model):
    """The most recent activity of a repository.

    Attributes:
        at (datetime): When it happened.
        source (str): What it was: ``commit``, ``issue``, ``pull_request``, ``discussion``, ``release`` or ``tag``.
        url (str | None): The page of the item.

    """

    at: datetime
    source: str
    url: str | None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(at=parse_datetime(data["at"]), source=data["source"], url=data.get("url"))


def _optional[T](data: Mapping[str, Any] | None, builder: Callable[[Mapping[str, Any]], T]) -> T | None:
    """Build an optional nested model.

    Args:
        data (Mapping[str, Any] | None): The nested dictionary, or ``None``.
        builder (Callable[[Mapping[str, Any]], T]): The ``from_dict`` of the model.

    Returns:
        T | None: The model, or ``None``.

    """
    if data is None:
        return None
    return builder(data)


@dataclass(frozen=True, slots=True, kw_only=True)
class Repository(RepositorySummary):  # pylint: disable=too-many-instance-attributes
    """A followed repository with its counters and latest items.

    Attributes:
        default_branch (str | None): Default branch.
        stars (int): Stars.
        forks (int): Forks.
        watchers (int): Watchers.
        open_issues (int): Open issues.
        open_pull_requests (int): Open pull requests.
        merged_pull_requests (int): Merged pull requests.
        discussions (int): Discussions.
        latest_commit (Commit | None): Latest commit.
        latest_issue (Item | None): Latest issue.
        latest_pull_request (Item | None): Latest pull request.
        latest_discussion (Item | None): Latest discussion.
        latest_release (Release | None): Latest release.
        latest_tag (Tag | None): Latest tag.
        has_issues_enabled (bool): Issues are enabled in the repository settings.
        has_discussions_enabled (bool): Discussions are enabled in the repository settings.
        latest_activity (Activity | None): The most recent of the latest commit, release, tag, created and updated
        issue, pull request and discussion; ``None`` when none has a date.
        open_issue_labels (tuple[tuple[str, ...], ...]): Labels of each of the 50 newest open issues.
        open_pull_request_labels (tuple[tuple[str, ...], ...]): Labels of each of the 50 newest open pull requests.
        downloads_total (int | None): Downloads of the files of every release (first 100 files of each); ``None``
        when GitHub did not return them.

    """

    default_branch: str | None
    stars: int
    forks: int
    watchers: int
    open_issues: int
    open_pull_requests: int
    merged_pull_requests: int
    discussions: int
    latest_commit: Commit | None
    latest_issue: Item | None
    latest_pull_request: Item | None
    latest_discussion: Item | None
    latest_release: Release | None
    latest_tag: Tag | None
    has_issues_enabled: bool = True
    has_discussions_enabled: bool = True
    latest_activity: Activity | None = None
    open_issue_labels: tuple[tuple[str, ...], ...] = ()
    open_pull_request_labels: tuple[tuple[str, ...], ...] = ()
    downloads_total: int | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read; a cache written before the settings were read has no
            ``has_*_enabled`` keys and gets ``True``.

        Returns:
            Self: The model.

        """
        return cls(
            **_summary_kwargs(data),
            default_branch=data.get("default_branch"),
            stars=data["stars"],
            forks=data["forks"],
            watchers=data["watchers"],
            open_issues=data["open_issues"],
            open_pull_requests=data["open_pull_requests"],
            merged_pull_requests=data["merged_pull_requests"],
            discussions=data["discussions"],
            latest_commit=_optional(data.get("latest_commit"), Commit.from_dict),
            latest_issue=_optional(data.get("latest_issue"), Item.from_dict),
            latest_pull_request=_optional(data.get("latest_pull_request"), Item.from_dict),
            latest_discussion=_optional(data.get("latest_discussion"), Item.from_dict),
            latest_release=_optional(data.get("latest_release"), Release.from_dict),
            latest_tag=_optional(data.get("latest_tag"), Tag.from_dict),
            has_issues_enabled=bool(data.get("has_issues_enabled", True)),
            has_discussions_enabled=bool(data.get("has_discussions_enabled", True)),
            latest_activity=_optional(data.get("latest_activity"), Activity.from_dict),
            open_issue_labels=tuple(tuple(labels) for labels in data.get("open_issue_labels", ())),
            open_pull_request_labels=tuple(tuple(labels) for labels in data.get("open_pull_request_labels", ())),
            downloads_total=data.get("downloads_total"),
        )


def repository_or_unreachable_from_dict(data: Mapping[str, Any]) -> Repository | Unreachable:
    """Build a ``Repository`` or an ``Unreachable`` from its ``to_dict()`` output.

    Args:
        data (Mapping[str, Any]): The dictionary to read; an ``Unreachable`` is recognised by its ``reason`` key.

    Returns:
        Repository | Unreachable: The model.

    """
    if "reason" in data:
        return Unreachable.from_dict(data)
    return Repository.from_dict(data)


@dataclass(frozen=True, slots=True, kw_only=True)
class Overview(_Model):
    """The answer of the main query.

    Attributes:
        viewer (Viewer): Viewer.
        repositories (dict[str, Repository | Unreachable]): Repositories.
        graphql_cost (int): Graphql cost.

    """

    viewer: Viewer
    repositories: dict[str, Repository | Unreachable]
    graphql_cost: int

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            viewer=Viewer.from_dict(data["viewer"]),
            repositories={
                key: repository_or_unreachable_from_dict(value) for key, value in data["repositories"].items()
            },
            graphql_cost=data["graphql_cost"],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Workflow(_Model):
    """A GitHub Actions workflow.

    Attributes:
        id (int): Id.
        node_id (str): Node id.
        name (str): Name.
        path (str): Path.
        state (str): State.
        url (str): Url.

    """

    id: int
    node_id: str
    name: str
    path: str
    state: str
    url: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            id=data["id"],
            node_id=data["node_id"],
            name=data["name"],
            path=data["path"],
            state=data["state"],
            url=data["url"],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkflowRun(_Model):  # pylint: disable=too-many-instance-attributes
    """A run of a workflow.

    Attributes:
        id (int): Id.
        workflow_id (int): Workflow id.
        run_number (int): Run number.
        status (str): Status.
        conclusion (str | None): Conclusion.
        event (str): Event.
        head_sha (str): Head sha.
        url (str): Url.
        created_at (datetime): Created at.
        updated_at (datetime): Updated at.
        run_started_at (datetime | None): Run started at.
        head_branch (str | None): Branch or tag the run is for.
        run_attempt (int): Attempt of the run: a re-run keeps the id and the URL, and raises it.

    """

    id: int
    workflow_id: int
    run_number: int
    status: str
    conclusion: str | None
    event: str
    head_sha: str
    url: str
    created_at: datetime
    updated_at: datetime
    run_started_at: datetime | None
    head_branch: str | None = None
    run_attempt: int = 1

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            id=data["id"],
            workflow_id=data["workflow_id"],
            run_number=data["run_number"],
            status=data["status"],
            conclusion=data.get("conclusion"),
            event=data["event"],
            head_sha=data["head_sha"],
            url=data["url"],
            created_at=parse_datetime(data["created_at"]),
            updated_at=parse_datetime(data["updated_at"]),
            run_started_at=_optional_datetime(data.get("run_started_at")),
            head_branch=data.get("head_branch"),
            run_attempt=data.get("run_attempt", 1),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BranchRuns(_Model):
    """The latest run per workflow on the default branch.

    Attributes:
        latest_by_workflow (dict[int, WorkflowRun]): Latest by workflow.
        truncated (bool): Truncated.

    """

    latest_by_workflow: dict[int, WorkflowRun]
    truncated: bool

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(
            latest_by_workflow={
                int(key): WorkflowRun.from_dict(value) for key, value in data["latest_by_workflow"].items()
            },
            truncated=data["truncated"],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class IntegrationDomains(_Model):
    """The integration domains declared by the ``manifest.json`` files of a repository.

    Attributes:
        domains (frozenset[str]): Domains.

    """

    domains: frozenset[str]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(domains=frozenset(data["domains"]))


@dataclass(frozen=True, slots=True, kw_only=True)
class Installations(_Model):
    """The installations of one integration domain, from the Home Assistant analytics.

    Attributes:
        total (int): Total.
        versions (dict[str, int]): Versions.

    """

    total: int
    versions: dict[str, int]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the model from ``to_dict()`` output.

        Args:
            data (Mapping[str, Any]): The dictionary to read.

        Returns:
            Self: The model.

        """
        return cls(total=data["total"], versions=dict(data["versions"]))


@dataclass(frozen=True, slots=True, kw_only=True)
class Conditional[T]:
    """The answer of a conditional REST request.

    ``value`` is ``None`` and ``modified`` is ``False`` when GitHub answered 304. Not persisted: it has no
    ``to_dict()``.

    Attributes:
        value (T | None): Value.
        etag (str | None): Etag.
        modified (bool): Modified.

    """

    value: T | None
    etag: str | None
    modified: bool
