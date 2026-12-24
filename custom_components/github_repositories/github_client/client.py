"""The GitHub client: GraphQL for repositories and manifests, REST for GitHub Actions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from fnmatch import fnmatchcase
import json
import re
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote

from ._http import GitHubHttp, HttpResponse, rate_limit_exhausted, retry_after_from_headers
from .exceptions import (
    GitHubConnectionError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubResponseError,
)
from .models import (
    Activity,
    BranchRuns,
    Commit,
    Conditional,
    IntegrationDomains,
    Item,
    Overview,
    RateLimit,
    Release,
    Repository,
    RepositorySummary,
    Tag,
    Unreachable,
    UnreachableReason,
    Viewer,
    ViewerIdentity,
    Workflow,
    WorkflowRun,
    parse_datetime,
)
from .queries import (
    MANIFEST_DIRS_QUERY,
    OVERVIEW_QUERY,
    RELEASES_QUERY,
    REPOSITORIES_QUERY,
    VIEWER_QUERY,
    build_manifests_query,
)

if TYPE_CHECKING:
    from datetime import datetime

    import aiohttp

DEFAULT_API_URL = "https://api.github.com"
MAIN_CHUNK_SIZE = 50
# 10 repositories x 100 releases x 100 files stays far below the 500,000 nodes GitHub allows per query.
RELEASES_CHUNK_SIZE = 10
# Runs read by the fallback call of one workflow when the watched branches are patterns.
WATCHED_RUNS_PAGE = 30
DOMAIN_PATTERN = re.compile(r"^[a-z0-9_]+$")
HTTP_NOT_MODIFIED = 304


def _obj(value: Any) -> dict[str, Any]:
    """Return a JSON value as an object, or an empty object when it is not one.

    Args:
        value (Any): The JSON value.

    Returns:
        dict[str, Any]: The object, or ``{}``.

    """
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    """Return a JSON value as a list, or an empty list when it is not one.

    Args:
        value (Any): The JSON value.

    Returns:
        list[Any]: The list, or ``[]``.

    """
    return cast("list[Any]", value) if isinstance(value, list) else []


def _chunks(values: Sequence[str], size: int) -> list[list[str]]:
    """Split a sequence into lists of at most ``size`` items.

    Args:
        values (Sequence[str]): The values to split.
        size (int): The maximum length of a chunk.

    Returns:
        list[list[str]]: The chunks, in order.

    """
    return [list(values[start : start + size]) for start in range(0, len(values), size)]


def _unreachable_from_error(error: Mapping[str, Any]) -> Unreachable:
    """Map a GraphQL error about one node to an ``Unreachable``.

    Args:
        error (Mapping[str, Any]): The GraphQL error.

    Returns:
        Unreachable: ``NOT_FOUND`` / ``FORBIDDEN`` from the error type, ``ERROR`` otherwise.

    """
    error_type = error.get("type")
    reason = {"NOT_FOUND": UnreachableReason.NOT_FOUND, "FORBIDDEN": UnreachableReason.FORBIDDEN}.get(
        str(error_type), UnreachableReason.ERROR
    )
    message = error.get("message")
    return Unreachable(reason=reason, message=str(message) if message is not None else None)


def _total(value: Any) -> int:
    """Read the ``totalCount`` of a connection.

    Args:
        value (Any): The connection object, or ``None``.

    Returns:
        int: The count, 0 when the connection is missing.

    """
    count = _obj(value).get("totalCount")
    return count if isinstance(count, int) else 0


def _first_item(connection: Any) -> Item | None:
    """Read the first issue, pull request or discussion of a connection.

    Args:
        connection (Any): The connection object, or ``None``.

    Returns:
        Item | None: The item, or ``None`` when the connection is empty.

    """
    if not connection or not connection.get("nodes"):
        return None
    node = connection["nodes"][0]
    if node is None:
        return None
    return Item(
        title=node["title"],
        number=node["number"],
        url=node["url"],
        created_at=_optional_datetime(node.get("createdAt")),
    )


def branch_matches(name: str | None, patterns: Sequence[str]) -> bool:
    """Tell whether a branch or tag name matches one of the watched patterns.

    Args:
        name (str | None): The ``head_branch`` of a run.
        patterns (Sequence[str]): ``fnmatch`` patterns, case-sensitive (``main``, ``release/*``, ``v*``, ``*``).

    Returns:
        bool: ``True`` on a match; a run without branch never matches.

    """
    return name is not None and any(fnmatchcase(name, pattern) for pattern in patterns)


def _runs_params(branch: str | None, per_page: str) -> dict[str, str]:
    """Return the query of a runs request.

    Args:
        branch (str | None): The branch GitHub filters on, or ``None`` for every branch and tag.
        per_page (str): The page size.

    Returns:
        dict[str, str]: The parameters.

    """
    params = {"per_page": per_page, "exclude_pull_requests": "true"}
    if branch is not None:
        params["branch"] = branch
    return params


def _labels(connection: Any) -> tuple[tuple[str, ...], ...]:
    """Read the label names of each issue or pull request of a connection.

    Args:
        connection (Any): The connection object, or ``None``.

    Returns:
        tuple[tuple[str, ...], ...]: One tuple of label names per item.

    """
    return tuple(
        tuple(str(_obj(label).get("name")) for label in _list(_obj(_obj(item).get("labels")).get("nodes")) if label)
        for item in _list(_obj(connection).get("nodes"))
        if item
    )


def _optional_datetime(value: Any) -> datetime | None:
    """Parse an optional ISO 8601 timestamp of an answer.

    Args:
        value (Any): The timestamp, or ``None``.

    Returns:
        datetime | None: The timestamp in UTC, or ``None``.

    """
    return parse_datetime(str(value)) if value else None


def _updated(connection: Any, source: str) -> tuple[datetime | None, str, str | None]:
    """Read the most recently updated item of a connection ordered by ``UPDATED_AT``.

    Args:
        connection (Any): The connection object, or ``None``.
        source (str): The kind of item (``issue``, ``pull_request``, ``discussion``).

    Returns:
        tuple[datetime | None, str, str | None]: Its update date (``None`` when the connection is empty), the source
        and its URL.

    """
    nodes = _list(_obj(connection).get("nodes"))
    node = _obj(nodes[0]) if nodes and nodes[0] else {}
    return _optional_datetime(node.get("updatedAt")), source, node.get("url")


def _downloads(releases: Mapping[str, Any]) -> int:
    """Sum the downloads of the files of a page of releases.

    Args:
        releases (Mapping[str, Any]): The connection of releases.

    Returns:
        int: The downloads.

    """
    return sum(
        int(_obj(asset).get("downloadCount") or 0)
        for release in _list(releases.get("nodes"))
        for asset in _list(_obj(_obj(release).get("releaseAssets")).get("nodes"))
    )


def _summary_fields(node: Mapping[str, Any]) -> dict[str, Any]:
    """Read the repository fields shared by the list and the overview.

    Args:
        node (Mapping[str, Any]): The repository node.

    Returns:
        dict[str, Any]: The keyword arguments of ``RepositorySummary``.

    """
    return {
        "node_id": node["id"],
        "database_id": node["databaseId"],
        "name": node["name"],
        "name_with_owner": node["nameWithOwner"],
        "url": node["url"],
        "is_private": bool(node["isPrivate"]),
        "is_archived": bool(node["isArchived"]),
        "is_fork": bool(node["isFork"]),
        "is_mirror": bool(node["isMirror"]),
        "is_template": bool(node["isTemplate"]),
    }


def _latest_activity(  # noqa: PLR0913  # pylint: disable=too-many-arguments
    node: Mapping[str, Any],
    *,
    latest_commit: Commit | None,
    latest_release: Release | None,
    latest_tag: Tag | None,
    latest_issue: Item | None,
    latest_pull_request: Item | None,
    latest_discussion: Item | None,
) -> Activity | None:
    """Return the most recent activity of a repository.

    Args:
        node (Mapping[str, Any]): The repository node (for the most recently updated issue, pull request, discussion).
        latest_commit (Commit | None): The latest commit of the default branch.
        latest_release (Release | None): The latest release.
        latest_tag (Tag | None): The latest tag.
        latest_issue (Item | None): The newest open issue.
        latest_pull_request (Item | None): The newest open pull request.
        latest_discussion (Item | None): The newest discussion.

    Returns:
        Activity | None: The most recent dated item, or ``None`` when none has a date.

    """
    candidates: list[tuple[datetime | None, str, str | None]] = [
        (latest_commit.committed_at, "commit", latest_commit.url) if latest_commit else (None, "commit", None),
        (latest_release.published_at, "release", latest_release.url) if latest_release else (None, "release", None),
        (latest_tag.committed_at, "tag", latest_tag.url) if latest_tag else (None, "tag", None),
        *(
            (item.created_at, source, item.url)
            for item, source in (
                (latest_issue, "issue"),
                (latest_pull_request, "pull_request"),
                (latest_discussion, "discussion"),
            )
            if item is not None
        ),
        *(
            _updated(node.get(alias), source)
            for alias, source in (
                ("updatedIssue", "issue"),
                ("updatedPullRequest", "pull_request"),
                ("updatedDiscussion", "discussion"),
            )
        ),
    ]
    dated = [(at, source, url) for at, source, url in candidates if at is not None]
    latest_activity = None
    if dated:
        at, source, url = max(dated, key=lambda candidate: candidate[0])
        latest_activity = Activity(at=at, source=source, url=url)
    return latest_activity


def _parse_repository(node: Mapping[str, Any]) -> Repository:  # pylint: disable=too-many-locals
    """Build a ``Repository`` from a node of the overview query.

    Args:
        node (Mapping[str, Any]): The repository node.

    Returns:
        Repository: The repository.

    """
    branch_ref = node.get("defaultBranchRef")
    default_branch: str | None = None
    latest_commit: Commit | None = None
    if branch_ref:
        default_branch = branch_ref["name"]
        target = _obj(branch_ref.get("target"))
        if "oid" in target:
            latest_commit = Commit(
                message_headline=target["messageHeadline"],
                sha=target["oid"],
                url=target["url"],
                committed_at=_optional_datetime(target.get("committedDate")),
            )

    latest_release: Release | None = None
    if release := node.get("latestRelease"):
        assets = _list(_obj(release.get("releaseAssets")).get("nodes"))
        latest_release = Release(
            name=release.get("name") or None,
            tag=release["tagName"],
            url=release["url"],
            downloads=sum(int(asset["downloadCount"]) for asset in assets if asset),
            published_at=_optional_datetime(release.get("publishedAt")),
        )

    latest_tag: Tag | None = None
    tag_nodes = _list(_obj(node.get("latestTag")).get("nodes"))
    if tag_nodes and tag_nodes[0]:
        tag_node = _obj(tag_nodes[0])
        target = _obj(tag_node.get("target"))
        commit = target if "url" in target else _obj(target.get("target"))
        url = commit.get("url")
        latest_tag = Tag(
            name=str(tag_node["name"]),
            url=str(url) if url else None,
            committed_at=_optional_datetime(commit.get("committedDate")),
        )

    open_issues = node.get("openIssues")
    open_pull_requests = node.get("openPullRequests")
    latest_issue = _first_item(open_issues)
    latest_pull_request = _first_item(open_pull_requests)
    latest_discussion = _first_item(node.get("latestDiscussion"))
    latest_activity = _latest_activity(
        node,
        latest_commit=latest_commit,
        latest_release=latest_release,
        latest_tag=latest_tag,
        latest_issue=latest_issue,
        latest_pull_request=latest_pull_request,
        latest_discussion=latest_discussion,
    )
    return Repository(
        **_summary_fields(node),
        default_branch=default_branch,
        stars=int(node["stargazerCount"]),
        forks=int(node["forkCount"]),
        watchers=_total(node.get("watchers")),
        open_issues=_total(open_issues),
        open_pull_requests=_total(open_pull_requests),
        merged_pull_requests=_total(node.get("mergedPullRequests")),
        discussions=_total(node.get("discussionsCount")),
        has_issues_enabled=node.get("hasIssuesEnabled") is not False,
        has_discussions_enabled=node.get("hasDiscussionsEnabled") is not False,
        latest_activity=latest_activity,
        open_issue_labels=_labels(node.get("openIssueLabels")),
        open_pull_request_labels=_labels(node.get("openPullRequestLabels")),
        latest_commit=latest_commit,
        latest_issue=latest_issue,
        latest_pull_request=latest_pull_request,
        latest_discussion=latest_discussion,
        latest_release=latest_release,
        latest_tag=latest_tag,
    )


def _parse_viewer(node: Mapping[str, Any]) -> Viewer:
    """Build a ``Viewer`` from the viewer block of the overview query.

    Args:
        node (Mapping[str, Any]): The viewer object.

    Returns:
        Viewer: The viewer with its counters.

    """
    return Viewer(
        node_id=node["id"],
        database_id=node["databaseId"],
        login=node["login"],
        url=node["url"],
        followers=_total(node.get("followers")),
        following=_total(node.get("following")),
        public_gists=None,  # read from the public REST profile, see _async_get_public_gists
        public_repositories=_total(node.get("repositories")),
        private_repositories=_total(node.get("privateRepositories")),
    )


def _parse_workflow(data: Mapping[str, Any]) -> Workflow:
    """Build a ``Workflow`` from a REST object.

    Args:
        data (Mapping[str, Any]): The workflow object.

    Returns:
        Workflow: The workflow.

    """
    return Workflow(
        id=int(data["id"]),
        node_id=data["node_id"],
        name=data["name"],
        path=data["path"],
        state=data["state"],
        url=data["html_url"],
    )


def _parse_run(data: Mapping[str, Any]) -> WorkflowRun:
    """Build a ``WorkflowRun`` from a REST object.

    Args:
        data (Mapping[str, Any]): The run object.

    Returns:
        WorkflowRun: The run.

    """
    started = data.get("run_started_at")
    return WorkflowRun(
        id=int(data["id"]),
        workflow_id=int(data["workflow_id"]),
        run_number=int(data["run_number"]),
        run_attempt=int(data.get("run_attempt") or 1),
        status=data["status"],
        conclusion=data.get("conclusion"),
        event=data["event"],
        head_sha=data["head_sha"],
        head_branch=data.get("head_branch"),
        url=data["html_url"],
        created_at=parse_datetime(data["created_at"]),
        updated_at=parse_datetime(data["updated_at"]),
        run_started_at=parse_datetime(started) if started else None,
    )


class GitHubClient:
    """Read the repositories, counters, latest items, manifests and Actions of the token's account.

    Attributes:
        _http (GitHubHttp): The request helper.

    """

    def __init__(
        self, session: aiohttp.ClientSession, token: str, *, api_url: str = DEFAULT_API_URL, timeout: float = 30.0
    ) -> None:
        """Create the client.

        Args:
            session (aiohttp.ClientSession): The shared aiohttp session; never created nor closed by the client.
            token (str): The fine-grained personal access token.
            api_url (str): The base URL of the GitHub API (tests point it at a local server).
            timeout (float): Total timeout of each request, in seconds.

        """
        self._http = GitHubHttp(session, token, api_url, timeout)

    @property
    def rate_limits(self) -> Mapping[str, RateLimit]:
        """The last rate-limit state seen per resource (``core``, ``graphql``).

        Returns:
            Mapping[str, RateLimit]: The state per resource.

        """
        return dict(self._http.rate_limits)

    async def _graphql(self, query: str, variables: Mapping[str, Any] | None = None) -> tuple[Any, list[Any]]:
        """Send a GraphQL query and split the answer into data and errors.

        Args:
            query (str): The GraphQL document.
            variables (Mapping[str, Any] | None): Its variables.

        Returns:
            tuple[Any, list[Any]]: The ``data`` object (possibly ``None``) and the list of errors.

        Raises:
            GitHubRateLimitError: When an error says the rate limit was hit.
            GitHubResponseError: When the answer has neither ``data`` nor ``errors``.

        """
        response = await self._http.request(
            "POST", "/graphql", json_body={"query": query, "variables": dict(variables or {})}
        )
        raw_body: Any = response.body
        if not isinstance(raw_body, dict):
            msg = "GraphQL answer is not an object"
            raise GitHubResponseError(msg)
        body = _obj(raw_body)
        errors = _list(body.get("errors"))
        data: Any = body.get("data")
        if errors and (
            rate_limit_exhausted(response.headers) or any(_obj(error).get("type") == "RATE_LIMITED" for error in errors)
        ):
            msg = "GitHub GraphQL rate limit hit"
            raise GitHubRateLimitError(msg, retry_after_from_headers(response.headers))
        if data is None:
            msg = f"GraphQL answer without data: {errors!r}"
            raise GitHubResponseError(msg)
        return data, errors

    @staticmethod
    def _node_errors(errors: list[Any], root: str | None) -> dict[Any, Unreachable]:
        """Group the GraphQL errors by the node they concern.

        Args:
            errors (list[Any]): The GraphQL errors.
            root (str | None): ``"nodes"`` to key errors under ``["nodes", i]`` by ``i``; ``None`` to key them by
            the first path element (the aliases ``r0``, ``r1``... of the manifest query).

        Returns:
            dict[Any, Unreachable]: The first error of each node.

        Raises:
            GitHubResponseError: For an error without a path, or with a path outside the requested nodes.

        """
        result: dict[Any, Unreachable] = {}
        for error in errors:
            path = _list(_obj(error).get("path"))
            if not path:
                msg = f"GraphQL error: {error!r}"
                raise GitHubResponseError(msg)
            if root is not None:
                if len(path) < 2 or path[0] != root or not isinstance(path[1], int):
                    msg = f"GraphQL error: {error!r}"
                    raise GitHubResponseError(msg)
                key: Any = path[1]
            else:
                key = path[0]
            result.setdefault(key, _unreachable_from_error(_obj(error)))
        return result

    async def async_get_viewer(self) -> ViewerIdentity:
        """Return the account that owns the token.

        Returns:
            ViewerIdentity: The account.

        Raises:
            GitHubResponseError: When the answer carries errors or is malformed.

        """
        data, errors = await self._graphql(VIEWER_QUERY)
        if errors:
            msg = f"GraphQL error: {errors!r}"
            raise GitHubResponseError(msg)
        try:
            viewer = data["viewer"]
            return ViewerIdentity(
                node_id=viewer["id"], database_id=viewer["databaseId"], login=viewer["login"], url=viewer["url"]
            )
        except (KeyError, TypeError) as err:
            msg = "Malformed viewer answer"
            raise GitHubResponseError(msg) from err

    async def async_list_repositories(self) -> list[RepositorySummary]:
        """Return every repository the account owns and the token can read, sorted by name.

        Returns:
            list[RepositorySummary]: The repositories.

        Raises:
            GitHubResponseError: When an answer carries errors or is malformed.

        """
        repositories: list[RepositorySummary] = []
        after: str | None = None
        while True:
            data, errors = await self._graphql(REPOSITORIES_QUERY, {"after": after})
            if errors:
                msg = f"GraphQL error: {errors!r}"
                raise GitHubResponseError(msg)
            try:
                connection = data["viewer"]["repositories"]
                repositories.extend(
                    RepositorySummary(**_summary_fields(node)) for node in connection["nodes"] if node is not None
                )
                page_info = connection["pageInfo"]
                if not page_info["hasNextPage"]:
                    return repositories
                after = page_info["endCursor"]
            except (KeyError, TypeError) as err:
                msg = "Malformed repository list answer"
                raise GitHubResponseError(msg) from err

    async def async_get_overview(  # pylint: disable=too-many-locals
        self, repository_ids: Sequence[str]
    ) -> Overview:
        """Return the viewer counters and the followed repositories, in chunks of 50 ids.

        Args:
            repository_ids (Sequence[str]): Node ids of the followed repositories.

        Returns:
            Overview: The viewer and one entry per requested id.

        Raises:
            GitHubResponseError: When an answer is malformed or carries an error outside the requested nodes.

        """
        chunks = _chunks(repository_ids, MAIN_CHUNK_SIZE) or [[]]
        viewer: Viewer | None = None
        repositories: dict[str, Repository | Unreachable] = {}
        cost = 0
        for index, chunk in enumerate(chunks):
            data, errors = await self._graphql(OVERVIEW_QUERY, {"ids": chunk, "withViewer": index == 0})
            node_errors = self._node_errors(errors, "nodes")
            try:
                cost += int(_obj(data.get("rateLimit")).get("cost") or 0)
                if index == 0:
                    viewer = _parse_viewer(data["viewer"])
                nodes = data["nodes"]
                for position, node_id in enumerate(chunk):
                    node = nodes[position] if position < len(nodes) else None
                    if position in node_errors:
                        repositories[node_id] = node_errors[position]
                    elif node is None or node.get("__typename", "Repository") != "Repository":
                        repositories[node_id] = Unreachable(reason=UnreachableReason.NOT_FOUND, message=None)
                    else:
                        repositories[node_id] = _parse_repository(node)
            except (KeyError, TypeError, ValueError, AttributeError) as err:
                msg = "Malformed overview answer"
                raise GitHubResponseError(msg) from err
        if viewer is None:  # pragma: no cover - the first chunk always sets it or raises
            msg = "Overview answer without viewer"
            raise GitHubResponseError(msg)
        viewer = replace(viewer, public_gists=await self._async_get_public_gists(viewer.login))
        reachable = [node_id for node_id, answer in repositories.items() if isinstance(answer, Repository)]
        totals, releases_cost = await self._async_get_downloads_totals(reachable)
        for node_id, total in totals.items():
            repositories[node_id] = replace(cast("Repository", repositories[node_id]), downloads_total=total)
        return Overview(viewer=viewer, repositories=repositories, graphql_cost=cost + releases_cost)

    async def _async_get_downloads_totals(  # pylint: disable=too-many-locals
        self, repository_ids: Sequence[str]
    ) -> tuple[dict[str, int], int]:
        """Sum the downloads of every release of each repository, in chunks of 10 ids.

        A total that could not be read completely is left out, never returned short: the other values of the
        overview do not depend on it.

        Args:
            repository_ids (Sequence[str]): Node ids of the repositories.

        Returns:
            tuple[dict[str, int], int]: The total per repository whose releases were all read, and the GraphQL cost.

        """
        totals: dict[str, int] = {}
        cost = 0
        # Pages left to read: the ids, the cursor and the downloads of the pages before. The next pages are read one
        # repository at a time.
        pending: list[tuple[list[str], str | None, int]] = [
            (chunk, None, 0) for chunk in _chunks(repository_ids, RELEASES_CHUNK_SIZE)
        ]
        while pending:
            ids, after, before = pending.pop()
            try:
                data, errors = await self._graphql(RELEASES_QUERY, {"ids": ids, "after": after})
                failed = self._node_errors(errors, "nodes")
            except (GitHubConnectionError, GitHubNotFoundError, GitHubPermissionError, GitHubResponseError):
                continue
            cost += int(_obj(_obj(data).get("rateLimit")).get("cost") or 0)
            for position, node in enumerate(_list(_obj(data).get("nodes"))[: len(ids)]):
                page = _obj(_obj(node).get("releases"))
                if position in failed or not page:
                    continue
                total = before + _downloads(page)
                page_info = _obj(page.get("pageInfo"))
                if page_info.get("hasNextPage"):
                    pending.append(([ids[position]], page_info.get("endCursor"), total))
                else:
                    totals[ids[position]] = total
        return totals, cost

    async def _async_get_public_gists(self, login: str) -> int | None:
        """Return the number of public gists of the account, from its public REST profile.

        GraphQL denies ``viewer.gists`` to a fine-grained token (FORBIDDEN, seen with a real token), and those tokens
        offer no permission for it; ``GET /users/{login}`` is the public profile, readable by any token.

        Args:
            login (str): The login of the account.

        Returns:
            int | None: The count, or ``None`` when GitHub refuses the profile or does not return the field.

        """
        try:
            response = await self._http.request("GET", f"/users/{quote(login, safe='')}")
        except (GitHubPermissionError, GitHubNotFoundError):
            return None
        value = _obj(response.body).get("public_gists")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def async_get_integration_domains(  # pylint: disable=too-many-locals
        self, repository_ids: Sequence[str]
    ) -> dict[str, IntegrationDomains | Unreachable]:
        """Return the integration domains declared under ``custom_components/`` of each repository.

        Args:
            repository_ids (Sequence[str]): Node ids of the repositories.

        Returns:
            dict[str, IntegrationDomains | Unreachable]: One entry per requested id. A repository whose node errored
            or whose ``manifest.json`` cannot be read is ``Unreachable``, never an empty set.

        Raises:
            GitHubResponseError: When an answer is malformed or carries an error outside the requested nodes.

        """
        result: dict[str, IntegrationDomains | Unreachable] = {}
        for chunk in _chunks(repository_ids, MAIN_CHUNK_SIZE):
            data, errors = await self._graphql(MANIFEST_DIRS_QUERY, {"ids": chunk})
            node_errors = self._node_errors(errors, "nodes")
            directories: list[tuple[str, list[str]]] = []
            try:
                nodes = data["nodes"]
                for position, node_id in enumerate(chunk):
                    node = nodes[position] if position < len(nodes) else None
                    if position in node_errors:
                        result[node_id] = node_errors[position]
                    elif node is None:
                        result[node_id] = Unreachable(reason=UnreachableReason.NOT_FOUND, message=None)
                    else:
                        entries = _list(_obj(node.get("customComponents")).get("entries"))
                        names = [str(_obj(entry)["name"]) for entry in entries if _obj(entry).get("type") == "tree"]
                        if names:
                            directories.append((node_id, names))
                        else:
                            result[node_id] = IntegrationDomains(domains=frozenset())
            except (KeyError, TypeError, AttributeError) as err:
                msg = "Malformed manifest directories answer"
                raise GitHubResponseError(msg) from err
            if directories:
                result.update(await self._read_manifests(directories))
        return result

    async def _read_manifests(  # pylint: disable=too-many-locals
        self, directories: list[tuple[str, list[str]]]
    ) -> dict[str, IntegrationDomains | Unreachable]:
        """Read the ``manifest.json`` blobs of the given directories (pass 2 of the domains query).

        Args:
            directories (list[tuple[str, list[str]]]): Per repository, its node id and its directories under ``custom_components/``.

        Returns:
            dict[str, IntegrationDomains | Unreachable]: One entry per repository.

        Raises:
            GitHubResponseError: When the answer is malformed or carries an error outside the requested nodes.

        """
        query, variables = build_manifests_query(directories)
        data, errors = await self._graphql(query, variables)
        alias_errors = self._node_errors(errors, None)
        result: dict[str, IntegrationDomains | Unreachable] = {}
        try:
            for index, (node_id, names) in enumerate(directories):
                alias = f"r{index}"
                node = data.get(alias)
                if alias in alias_errors:
                    result[node_id] = alias_errors[alias]
                    continue
                if node is None:
                    result[node_id] = Unreachable(reason=UnreachableReason.NOT_FOUND, message=None)
                    continue
                domains: set[str] = set()
                unreadable = False
                for position in range(len(names)):
                    blob = node.get(f"m{position}")
                    if blob is None:
                        continue
                    if blob.get("isTruncated") or not isinstance(blob.get("text"), str):
                        unreadable = True
                        break
                    try:
                        manifest = json.loads(blob["text"])
                    except ValueError:
                        unreadable = True
                        break
                    domain = manifest.get("domain") if isinstance(manifest, Mapping) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                    if isinstance(domain, str) and DOMAIN_PATTERN.match(domain):
                        domains.add(domain)
                result[node_id] = (
                    Unreachable(reason=UnreachableReason.ERROR, message="unreadable manifest.json")
                    if unreadable
                    else IntegrationDomains(domains=frozenset(domains))
                )
        except (KeyError, TypeError, AttributeError) as err:
            msg = "Malformed manifests answer"
            raise GitHubResponseError(msg) from err
        return result

    @staticmethod
    def _repository_path(full_name: str) -> str:
        """Build the REST path prefix of a repository.

        Args:
            full_name (str): ``owner/name``.

        Returns:
            str: ``/repos/owner/name``, each part URL-quoted.

        """
        return "/repos/" + quote(full_name, safe="/")

    async def async_list_workflows(
        self, full_name: str, *, etag: str | None = None
    ) -> Conditional[tuple[Workflow, ...]]:
        """Return the workflows of a repository, deleted ones excluded.

        Args:
            full_name (str): ``owner/name`` of the repository.
            etag (str | None): The ``ETag`` of the previous answer, for a conditional request.

        Returns:
            Conditional[tuple[Workflow, ...]]: The workflows, or ``modified=False`` on a 304.

        Raises:
            GitHubResponseError: When an answer is malformed.

        """
        response = await self._http.request(
            "GET", f"{self._repository_path(full_name)}/actions/workflows", params={"per_page": "100"}, etag=etag
        )
        if response.status == HTTP_NOT_MODIFIED:
            return Conditional(value=None, etag=response.etag, modified=False)
        workflows: list[Workflow] = []
        page: HttpResponse | None = response
        try:
            while page is not None:
                workflows.extend(_parse_workflow(item) for item in page.body["workflows"])
                page = await self._http.request("GET", page.next_url) if page.next_url else None
        except (KeyError, TypeError, ValueError) as err:
            msg = "Malformed workflows answer"
            raise GitHubResponseError(msg) from err
        return Conditional(
            value=tuple(workflow for workflow in workflows if workflow.state != "deleted"),
            etag=response.etag,
            modified=True,
        )

    async def async_get_branch_runs(
        self,
        full_name: str,
        branch: str | None,
        *,
        patterns: Sequence[str] | None = None,
        etag: str | None = None,
    ) -> Conditional[BranchRuns]:
        """Return the latest run per workflow among the 100 most recent runs of a branch, or of the watched branches.

        Args:
            full_name (str): ``owner/name`` of the repository.
            branch (str | None): One branch, filtered by GitHub; ``None`` for every branch and tag.
            patterns (Sequence[str] | None): Branch or tag patterns (``fnmatch``: ``main``, ``release/*``, ``v*``,
            ``*``) the runs must match, filtered here; ``None`` keeps every run of the page.
            etag (str | None): The ``ETag`` of the previous answer, for a conditional request.

        Returns:
            Conditional[BranchRuns]: The runs, or ``modified=False`` on a 304.

        Raises:
            GitHubResponseError: When the answer is malformed.

        """
        response = await self._http.request(
            "GET",
            f"{self._repository_path(full_name)}/actions/runs",
            params=_runs_params(branch, "100"),
            etag=etag,
        )
        if response.status == HTTP_NOT_MODIFIED:
            return Conditional(value=None, etag=response.etag, modified=False)
        try:
            runs = [_parse_run(item) for item in response.body["workflow_runs"]]
            total = int(response.body["total_count"])
        except (KeyError, TypeError, ValueError) as err:
            msg = "Malformed runs answer"
            raise GitHubResponseError(msg) from err
        latest: dict[int, WorkflowRun] = {}
        for run in runs:
            if patterns is not None and not branch_matches(run.head_branch, patterns):
                continue
            current = latest.get(run.workflow_id)
            if current is None or (run.created_at, run.id) > (current.created_at, current.id):
                latest[run.workflow_id] = run
        return Conditional(
            value=BranchRuns(latest_by_workflow=latest, truncated=total > len(runs)), etag=response.etag, modified=True
        )

    async def async_get_latest_workflow_run(  # pylint: disable=too-many-arguments
        self,
        full_name: str,
        workflow_id: int,
        branch: str | None,
        *,
        patterns: Sequence[str] | None = None,
        etag: str | None = None,
    ) -> Conditional[WorkflowRun | None]:
        """Return the latest run of one workflow on a branch, or on the watched branches.

        Args:
            full_name (str): ``owner/name`` of the repository.
            workflow_id (int): The workflow id.
            branch (str | None): One branch, filtered by GitHub; ``None`` for every branch and tag.
            patterns (Sequence[str] | None): Branch or tag patterns the run must match, among its
            ``WATCHED_RUNS_PAGE`` latest runs; ``None`` takes the latest run.
            etag (str | None): The ``ETag`` of the previous answer, for a conditional request.

        Returns:
            Conditional[WorkflowRun | None]: The run (``None`` when the workflow never ran on the branch), or
            ``modified=False`` on a 304.

        Raises:
            GitHubResponseError: When the answer is malformed.

        """
        response = await self._http.request(
            "GET",
            f"{self._repository_path(full_name)}/actions/workflows/{workflow_id}/runs",
            params=_runs_params(branch, "1" if patterns is None else str(WATCHED_RUNS_PAGE)),
            etag=etag,
        )
        if response.status == HTTP_NOT_MODIFIED:
            return Conditional(value=None, etag=response.etag, modified=False)
        try:
            runs = [_parse_run(item) for item in response.body["workflow_runs"]]
            if patterns is not None:
                runs = [run for run in runs if branch_matches(run.head_branch, patterns)]
            run = runs[0] if runs else None
        except (KeyError, TypeError, ValueError, IndexError) as err:
            msg = "Malformed workflow runs answer"
            raise GitHubResponseError(msg) from err
        return Conditional(value=run, etag=response.etag, modified=True)
