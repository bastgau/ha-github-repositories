"""Tests of the GitHub client against a local fake GitHub."""

from pathlib import Path
from typing import Any

from aiohttp import web
from custom_components.github_repositories.github_client import (
    AnalyticsClient,
    AnalyticsError,
    GitHubAuthenticationError,
    GitHubClient,
    GitHubConnectionError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubResponseError,
    IntegrationDomains,
    Repository,
    Unreachable,
    UnreachableReason,
    Viewer,
)
from custom_components.github_repositories.github_client.models import (
    BranchRuns,
    Overview,
    WorkflowRun,
)
import pytest

from .conftest import FakeGitHub

VIEWER = {
    "id": "U_1",
    "databaseId": 1,
    "login": "octocat",
    "url": "https://github.com/octocat",
    "followers": {"totalCount": 3},
    "following": {"totalCount": 4},
    "repositories": {"totalCount": 6},
    "privateRepositories": {"totalCount": 2},
}


def repository_node(node_id: str, **overrides: Any) -> dict[str, Any]:
    """Return a repository node of the overview query."""
    node: dict[str, Any] = {
        "__typename": "Repository",
        "id": node_id,
        "databaseId": 10,
        "name": "repo",
        "nameWithOwner": "octocat/repo",
        "url": "https://github.com/octocat/repo",
        "isPrivate": True,
        "isArchived": False,
        "isFork": False,
        "isMirror": False,
        "isTemplate": False,
        "defaultBranchRef": {"name": "main", "target": {"messageHeadline": "Fix", "oid": "abc", "url": "u"}},
        "stargazerCount": 7,
        "forkCount": 2,
        "watchers": {"totalCount": 1},
        "discussionsCount": {"totalCount": 0},
        "latestDiscussion": {"nodes": []},
        "openIssues": {"totalCount": 2, "nodes": [{"title": "Bug", "number": 5, "url": "i"}]},
        "openPullRequests": {"totalCount": 0, "nodes": []},
        "mergedPullRequests": {"totalCount": 9},
        "latestRelease": {
            "name": None,
            "tagName": "v1",
            "url": "r",
            "releaseAssets": {"nodes": [{"downloadCount": 3}, {"downloadCount": 4}]},
        },
        "latestTag": {"nodes": [{"name": "v1", "target": {"target": {"url": "t"}}}]},
    }
    node.update(overrides)
    return node


def run(run_id: int, workflow_id: int, created: str, conclusion: str | None = "success") -> dict[str, Any]:
    """Return a workflow run object of the REST API."""
    return {
        "id": run_id,
        "workflow_id": workflow_id,
        "run_number": run_id,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "event": "push",
        "head_sha": "abc",
        "html_url": f"https://github.com/run/{run_id}",
        "created_at": created,
        "updated_at": created,
        "run_started_at": created,
    }


async def test_overview_headers_and_partial_errors(fake: FakeGitHub, client: GitHubClient) -> None:
    """The overview sends the expected headers and maps node errors to Unreachable."""
    fake.json(
        "POST",
        "/graphql",
        {
            "data": {
                "rateLimit": {"cost": 4},
                "viewer": VIEWER,
                "nodes": [repository_node("R_1"), None, None, None],
            },
            "errors": [
                {"type": "FORBIDDEN", "path": ["nodes", 1, "discussions"], "message": "no"},
                {"type": "NOT_FOUND", "path": ["nodes", 2], "message": "gone"},
            ],
        },
    )
    overview = await client.async_get_overview(["R_1", "R_2", "R_3", "R_4"])

    request, body = fake.requests[0]
    assert request.headers["Authorization"] == "Bearer token"
    assert request.headers["X-Github-Next-Global-ID"] == "1"
    assert request.headers["X-GitHub-Api-Version"] == "2026-03-10"
    assert body["variables"] == {"ids": ["R_1", "R_2", "R_3", "R_4"], "withViewer": True}

    assert overview.viewer.followers == 3
    assert overview.graphql_cost == 4
    assert overview.viewer.private_repositories == 2
    repository = overview.repositories["R_1"]
    assert isinstance(repository, Repository)
    assert repository.default_branch == "main"
    assert repository.latest_release is not None
    assert repository.latest_release.downloads == 7
    assert repository.latest_tag is not None
    assert repository.latest_tag.url == "t"
    assert repository.latest_issue is not None
    assert repository.latest_issue.number == 5
    assert overview.repositories["R_2"] == Unreachable(reason=UnreachableReason.FORBIDDEN, message="no")
    assert overview.repositories["R_3"] == Unreachable(reason=UnreachableReason.NOT_FOUND, message="gone")
    assert overview.repositories["R_4"] == Unreachable(reason=UnreachableReason.NOT_FOUND, message=None)

    # Round trip through the persisted form.
    assert Overview.from_dict(overview.to_dict()) == overview


async def test_overview_chunks_and_error_without_path(fake: FakeGitHub, client: GitHubClient) -> None:
    """Ids go in chunks of 50 with the viewer in the first one only; an error without path raises."""
    ids = [f"R_{index}" for index in range(120)]

    async def handler(request: web.Request) -> web.StreamResponse:
        variables = (await request.json())["variables"]
        nodes = [repository_node(node_id) for node_id in variables["ids"]]
        data: dict[str, Any] = {"rateLimit": {"cost": 1}, "nodes": nodes}
        if variables["withViewer"]:
            data["viewer"] = VIEWER
        return web.json_response({"data": data})

    fake.add("POST", "/graphql", handler)
    overview = await client.async_get_overview(ids)
    overview_bodies = [body for _, body in fake.requests if body and "withViewer" in body["variables"]]
    assert [body["variables"]["withViewer"] for body in overview_bodies] == [True, False, False]
    assert overview.viewer.public_gists == 5
    assert len(overview.repositories) == 120
    assert overview.graphql_cost == 3

    fake.json("POST", "/graphql", {"data": {"viewer": VIEWER, "nodes": []}, "errors": [{"message": "boom"}]})
    with pytest.raises(GitHubResponseError):
        await client.async_get_overview([])


async def test_viewer_and_repository_pagination(fake: FakeGitHub, client: GitHubClient) -> None:
    """The viewer is read, and the repository list follows the cursor."""
    summary = {
        key: value
        for key, value in repository_node("R_1").items()
        if key
        in {
            "id",
            "databaseId",
            "name",
            "nameWithOwner",
            "url",
            "isPrivate",
            "isArchived",
            "isFork",
            "isMirror",
            "isTemplate",
        }
    }
    fake.json(
        "POST",
        "/graphql",
        {
            "data": {
                "viewer": {"repositories": {"pageInfo": {"hasNextPage": True, "endCursor": "c1"}, "nodes": [summary]}}
            }
        },
        {
            "data": {
                "viewer": {"repositories": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [summary]}}
            }
        },
    )
    repositories = await client.async_list_repositories()
    assert len(repositories) == 2
    assert fake.requests[1][1]["variables"] == {"after": "c1"}

    fake.json("POST", "/graphql", {"data": {"viewer": {"id": "U_1", "databaseId": 1, "login": "octocat", "url": "u"}}})
    viewer = await client.async_get_viewer()
    assert viewer.database_id == 1
    assert not isinstance(viewer, Viewer)


@pytest.mark.parametrize(
    ("status", "headers", "body", "expected"),
    [
        (401, {}, {"message": "Bad credentials"}, GitHubAuthenticationError),
        (403, {}, {"message": "Resource not accessible"}, GitHubPermissionError),
        (403, {"retry-after": "30"}, {"message": "secondary"}, GitHubRateLimitError),
        (403, {"x-ratelimit-remaining": "0"}, {"message": "x"}, GitHubRateLimitError),
        (403, {}, {"message": "API rate limit exceeded"}, GitHubRateLimitError),
        (429, {}, {"message": "x"}, GitHubRateLimitError),
        (404, {}, {"message": "Not Found"}, GitHubNotFoundError),
        (502, {}, {"message": "x"}, GitHubConnectionError),
        (418, {}, {"message": "x"}, GitHubResponseError),
    ],
)
async def test_status_mapping(
    fake: FakeGitHub,
    client: GitHubClient,
    status: int,
    headers: dict[str, str],
    body: dict[str, str],
    expected: type[Exception],
) -> None:
    """Each error status maps to its exception."""
    fake.json("GET", "/repos/octocat/repo/actions/workflows", body, status=status, headers=headers)
    with pytest.raises(expected):
        await client.async_list_workflows("octocat/repo")


async def test_rate_limit_retry_after_and_bookkeeping(fake: FakeGitHub, client: GitHubClient) -> None:
    """``retry_after`` comes from the headers, 60 s by default; rate limits are recorded per resource."""
    fake.json("GET", "/repos/octocat/repo/actions/workflows", {}, status=429, headers={"retry-after": "30"})
    with pytest.raises(GitHubRateLimitError) as err:
        await client.async_list_workflows("octocat/repo")
    assert err.value.retry_after == 30

    fake.json("GET", "/repos/octocat/repo/actions/workflows", {}, status=429)
    with pytest.raises(GitHubRateLimitError) as err:
        await client.async_list_workflows("octocat/repo")
    assert err.value.retry_after == 60

    # GraphQL primary rate limit: 200 with errors and no remaining points.
    fake.json(
        "POST",
        "/graphql",
        {"data": None, "errors": [{"type": "RATE_LIMITED", "message": "x"}]},
        headers={
            "x-ratelimit-resource": "graphql",
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-used": "5000",
            "x-ratelimit-reset": "4102444800",
        },
    )
    with pytest.raises(GitHubRateLimitError):
        await client.async_get_viewer()
    assert client.rate_limits["graphql"].remaining == 0


async def test_connection_error(client: GitHubClient, session: Any) -> None:
    """A network failure becomes a GitHubConnectionError."""
    unreachable = GitHubClient(session, "token", api_url="http://127.0.0.1:1")
    with pytest.raises(GitHubConnectionError):
        await unreachable.async_get_viewer()


async def test_actions(fake: FakeGitHub, client: GitHubClient) -> None:
    """Workflows are paginated with deleted ones dropped, runs reduced to the latest per workflow, 304 kept."""

    async def workflows(request: web.Request) -> web.StreamResponse:
        if request.headers.get("If-None-Match") == '"w1"':
            return web.Response(status=304, headers={"ETag": '"w1"'})
        if request.query.get("page") == "2":
            items = [{"id": 2, "node_id": "W_2", "name": "Old", "path": "o.yml", "state": "deleted", "html_url": "h"}]
            return web.json_response({"total_count": 2, "workflows": items})
        items = [{"id": 1, "node_id": "W_1", "name": "CI", "path": "ci.yml", "state": "active", "html_url": "h"}]
        next_url = request.url.with_query({"per_page": "100", "page": "2"})
        return web.json_response(
            {"total_count": 2, "workflows": items}, headers={"ETag": '"w1"', "Link": f'<{next_url}>; rel="next"'}
        )

    fake.add("GET", "/repos/octocat/repo/actions/workflows", workflows)
    listed = await client.async_list_workflows("octocat/repo")
    assert listed.modified
    assert listed.etag == '"w1"'
    assert listed.value is not None
    assert [workflow.id for workflow in listed.value] == [1]
    not_modified = await client.async_list_workflows("octocat/repo", etag='"w1"')
    assert not not_modified.modified
    assert not_modified.value is None

    fake.json(
        "GET",
        "/repos/octocat/repo/actions/runs",
        {
            "total_count": 150,
            "workflow_runs": [
                run(3, 1, "2026-12-01T10:00:00Z"),
                run(2, 1, "2026-11-30T10:00:00Z", "failure"),
                run(1, 4, "2026-11-01T10:00:00Z", None),
            ],
        },
    )
    runs = await client.async_get_branch_runs("octocat/repo", "main")
    assert runs.value is not None
    assert runs.value.truncated
    assert runs.value.latest_by_workflow[1].id == 3
    assert runs.value.latest_by_workflow[4].status == "in_progress"
    request, _ = fake.requests[-1]
    assert request.query["branch"] == "main"
    assert request.query["exclude_pull_requests"] == "true"
    assert BranchRuns.from_dict(runs.value.to_dict()) == runs.value

    fake.json("GET", "/repos/octocat/repo/actions/workflows/9/runs", {"total_count": 0, "workflow_runs": []})
    latest = await client.async_get_latest_workflow_run("octocat/repo", 9, "main")
    assert latest.modified
    assert latest.value is None

    fake.json(
        "GET",
        "/repos/octocat/repo/actions/workflows/1/runs",
        {"total_count": 1, "workflow_runs": [run(3, 1, "2026-12-01T10:00:00Z")]},
    )
    latest_run = await client.async_get_latest_workflow_run("octocat/repo", 1, "main")
    assert isinstance(latest_run.value, WorkflowRun)
    assert WorkflowRun.from_dict(latest_run.value.to_dict()) == latest_run.value


async def test_integration_domains(fake: FakeGitHub, client: GitHubClient) -> None:
    """Domains come from the manifests; an unreadable manifest makes the repository unreachable."""

    async def handler(request: web.Request) -> web.StreamResponse:
        payload = await request.json()
        if "ManifestDirs" in payload["query"]:
            tree = {"entries": [{"name": "alpha", "type": "tree"}, {"name": "README.md", "type": "blob"}]}
            broken = {"entries": [{"name": "beta", "type": "tree"}]}
            return web.json_response(
                {
                    "data": {
                        "nodes": [
                            {"id": "R_1", "customComponents": tree},
                            {"id": "R_2", "customComponents": None},
                            {"id": "R_3", "customComponents": broken},
                            None,
                        ]
                    }
                }
            )
        variables = payload["variables"]
        # Paths travel as variables, never in the document.
        assert "custom_components/alpha" not in payload["query"]
        assert variables["p0_0"] == "HEAD:custom_components/alpha/manifest.json"
        return web.json_response(
            {
                "data": {
                    "r0": {"id": "R_1", "m0": {"text": '{"domain": "alpha", "name": "Alpha"}', "isTruncated": False}},
                    "r1": {"id": "R_3", "m0": {"text": "{not json", "isTruncated": False}},
                }
            }
        )

    fake.add("POST", "/graphql", handler)
    result = await client.async_get_integration_domains(["R_1", "R_2", "R_3", "R_4"])
    assert result["R_1"] == IntegrationDomains(domains=frozenset({"alpha"}))
    assert result["R_2"] == IntegrationDomains(domains=frozenset())
    assert isinstance(result["R_3"], Unreachable)
    assert result["R_3"].reason is UnreachableReason.ERROR
    assert result["R_4"] == Unreachable(reason=UnreachableReason.NOT_FOUND, message=None)


async def test_analytics(fake: FakeGitHub, analytics: AnalyticsClient) -> None:
    """The analytics file is parsed; malformed entries are skipped; failures raise AnalyticsError."""
    fake.json(
        "GET",
        "/custom_integrations.json",
        {"alpha": {"total": 12, "versions": {"1.0.0": 10, "0.9.0": 2}}, "broken": {"total": "x"}},
    )
    answer = await analytics.async_get_installations()
    assert answer.modified
    installations = answer.value
    assert installations is not None
    assert installations["alpha"].total == 12
    assert installations["alpha"].versions == {"1.0.0": 10, "0.9.0": 2}
    assert "broken" not in installations

    fake.json("GET", "/custom_integrations.json", [1, 2])
    with pytest.raises(AnalyticsError):
        await analytics.async_get_installations()

    fake.json("GET", "/custom_integrations.json", {}, status=500)
    with pytest.raises(AnalyticsError):
        await analytics.async_get_installations()


async def test_analytics_not_modified(fake: FakeGitHub, analytics: AnalyticsClient) -> None:
    """The ETag is returned, sent back as If-None-Match, and a 304 keeps the cached copy."""

    async def handler(request: web.Request) -> web.StreamResponse:
        if request.headers.get("If-None-Match") == 'W/"a"':
            return web.Response(status=304, headers={"ETag": 'W/"a"'})
        return web.json_response({"alpha": {"total": 1, "versions": {}}}, headers={"ETag": 'W/"a"'})

    fake.add("GET", "/custom_integrations.json", handler)
    downloaded = await analytics.async_get_installations()
    assert downloaded.etag == 'W/"a"'
    assert downloaded.modified

    not_modified = await analytics.async_get_installations(etag='W/"a"')
    assert not not_modified.modified
    assert not_modified.value is None
    assert not_modified.etag == 'W/"a"'


def test_client_never_imports_homeassistant() -> None:
    """No module of the client imports Home Assistant."""
    package = Path(__file__).parents[3] / "custom_components" / "github_repositories" / "github_client"
    for source in package.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "import homeassistant" not in text
        assert "from homeassistant" not in text


async def test_overview_public_gists_from_rest_profile(fake: FakeGitHub, client: GitHubClient) -> None:
    """The public gists count comes from GET /users/{login}; a refused profile only loses that count."""
    fake.json(
        "POST", "/graphql", {"data": {"rateLimit": {"cost": 1}, "viewer": VIEWER, "nodes": [repository_node("R_1")]}}
    )
    overview = await client.async_get_overview(["R_1"])
    assert overview.viewer.public_gists == 5
    assert "gists" not in fake.requests[0][1]["query"]

    fake.json("GET", "/users/octocat", {"message": "Resource not accessible by personal access token"}, status=403)
    overview = await client.async_get_overview(["R_1"])
    assert overview.viewer.public_gists is None
    assert overview.viewer.followers == 3
    assert isinstance(overview.repositories["R_1"], Repository)


async def test_overview_latest_activity(fake: FakeGitHub, client: GitHubClient) -> None:
    """The latest activity is the most recent date: a comment (updatedAt) beats an older commit or release."""
    node = repository_node(
        "R_1",
        defaultBranchRef={
            "name": "main",
            "target": {"messageHeadline": "Fix", "oid": "abc", "url": "c", "committedDate": "2026-12-01T10:00:00Z"},
        },
        openIssues={
            "totalCount": 1,
            "nodes": [{"title": "Bug", "number": 5, "url": "i", "createdAt": "2026-11-01T10:00:00Z"}],
        },
        updatedIssue={"nodes": [{"updatedAt": "2026-12-03T08:30:00Z", "url": "i-commented"}]},
        updatedPullRequest={"nodes": []},
        latestRelease={
            "name": None,
            "tagName": "v1",
            "url": "r",
            "publishedAt": "2026-12-02T10:00:00Z",
            "releaseAssets": {"nodes": []},
        },
        latestTag={
            "nodes": [{"name": "v1", "target": {"target": {"url": "t", "committedDate": "2026-11-30T10:00:00Z"}}}]
        },
    )
    fake.json("POST", "/graphql", {"data": {"rateLimit": {"cost": 1}, "viewer": VIEWER, "nodes": [node]}})
    repository = (await client.async_get_overview(["R_1"])).repositories["R_1"]

    assert isinstance(repository, Repository)
    assert repository.latest_commit is not None
    assert repository.latest_commit.committed_at is not None
    assert repository.latest_release is not None
    assert repository.latest_release.published_at is not None
    assert repository.latest_tag is not None
    assert repository.latest_tag.committed_at is not None
    assert repository.latest_issue is not None
    assert repository.latest_issue.created_at is not None
    activity = repository.latest_activity
    assert activity is not None
    assert (activity.source, activity.url, activity.at.isoformat()) == (
        "issue",
        "i-commented",
        "2026-12-03T08:30:00+00:00",
    )
    assert Repository.from_dict(repository.to_dict()) == repository


async def test_overview_without_dates_has_no_activity(fake: FakeGitHub, client: GitHubClient) -> None:
    """No date anywhere (an empty repository): no latest activity."""
    node = repository_node("R_1", defaultBranchRef=None, openIssues={"totalCount": 0, "nodes": []}, latestRelease=None)
    node["latestTag"] = {"nodes": []}
    fake.json("POST", "/graphql", {"data": {"rateLimit": {"cost": 1}, "viewer": VIEWER, "nodes": [node]}})
    repository = (await client.async_get_overview(["R_1"])).repositories["R_1"]
    assert isinstance(repository, Repository)
    assert repository.latest_activity is None


async def test_runs_of_watched_branch_patterns(fake: FakeGitHub, client: GitHubClient) -> None:
    """With patterns, every run is read and filtered by branch or tag; the fallback reads a page and filters too."""
    runs_page = [
        {**run(3, 1, "2026-12-03T00:00:00Z"), "head_branch": "feature/x"},
        {**run(2, 1, "2026-12-02T00:00:00Z"), "head_branch": "v1.2.0"},
        {**run(1, 2, "2026-12-01T00:00:00Z", "failure"), "head_branch": "main"},
    ]
    fake.json("GET", "/repos/octocat/repo/actions/runs", {"total_count": 3, "workflow_runs": runs_page})
    answer = await client.async_get_branch_runs("octocat/repo", None, patterns=("main", "v*"))
    assert answer.value is not None
    assert {k: r.head_branch for k, r in answer.value.latest_by_workflow.items()} == {1: "v1.2.0", 2: "main"}
    request = fake.requests[-1][0]
    assert "branch" not in request.query

    fake.json("GET", "/repos/octocat/repo/actions/workflows/1/runs", {"total_count": 3, "workflow_runs": runs_page})
    latest = await client.async_get_latest_workflow_run("octocat/repo", 1, None, patterns=("v*",))
    assert latest.value is not None
    assert latest.value.head_branch == "v1.2.0"
    assert fake.requests[-1][0].query["per_page"] == "30"


def releases_node(*downloads: list[int], cursor: str | None = None) -> dict[str, Any]:
    """Return a node of the releases query: one list of file downloads per release."""
    return {
        "releases": {
            "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
            "nodes": [
                {"releaseAssets": {"nodes": [{"downloadCount": count} for count in release]}} for release in downloads
            ],
        }
    }


async def test_downloads_total_of_every_release(fake: FakeGitHub, client: GitHubClient) -> None:
    """The total adds every release and page; a repository whose releases are refused has no total."""
    ids = [f"R_{index}" for index in range(12)]
    fake.json(
        "POST",
        "/graphql#Overview",
        {"data": {"rateLimit": {"cost": 1}, "viewer": VIEWER, "nodes": [repository_node(node_id) for node_id in ids]}},
    )

    async def releases(request: web.Request) -> web.StreamResponse:
        variables = (await request.json())["variables"]
        errors: list[dict[str, Any]] = []
        nodes: list[dict[str, Any] | None] = []
        for position, node_id in enumerate(variables["ids"]):
            if node_id == "R_0":
                nodes.append(
                    releases_node([1, 2], [], cursor="c1") if variables["after"] is None else releases_node([4])
                )
            elif node_id == "R_1":
                nodes.append(None)
                errors.append({"type": "FORBIDDEN", "path": ["nodes", position, "releases"], "message": "no"})
            else:
                nodes.append(releases_node())
        return web.json_response({"data": {"rateLimit": {"cost": 10}, "nodes": nodes}, "errors": errors})

    fake.add("POST", "/graphql#Releases", releases)
    overview = await client.async_get_overview(ids)

    totals = {
        node_id: repository.downloads_total
        for node_id, repository in overview.repositories.items()
        if isinstance(repository, Repository)
    }
    assert totals == {"R_0": 7, "R_1": None, **dict.fromkeys(ids[2:], 0)}
    calls = [body["variables"] for _, body in fake.requests if body and "query Releases" in body["query"]]
    assert sorted(len(call["ids"]) for call in calls) == [1, 2, 10]
    assert {"ids": ["R_0"], "after": "c1"} in calls
    assert overview.graphql_cost == 31
    assert Overview.from_dict(overview.to_dict()) == overview


async def test_downloads_total_failure_keeps_the_overview(fake: FakeGitHub, client: GitHubClient) -> None:
    """A failed next page gives no total rather than a short one; a rate limit still fails the overview."""
    fake.json(
        "POST",
        "/graphql#Overview",
        {"data": {"rateLimit": {"cost": 1}, "viewer": VIEWER, "nodes": [repository_node("R_1")]}},
    )
    fake.json(
        "POST",
        "/graphql#Releases",
        {"data": {"rateLimit": {"cost": 1}, "nodes": [releases_node([5], cursor="c1")]}},
        {"errors": [{"message": "Something went wrong"}]},
    )
    repository = (await client.async_get_overview(["R_1"])).repositories["R_1"]
    assert isinstance(repository, Repository)
    assert repository.stars == 7
    assert repository.downloads_total is None

    fake.json("POST", "/graphql#Releases", {"data": None, "errors": [{"type": "RATE_LIMITED", "message": "x"}]})
    with pytest.raises(GitHubRateLimitError):
        await client.async_get_overview(["R_1"])


async def test_run_attempt(fake: FakeGitHub, client: GitHubClient) -> None:
    """The attempt of a run is read and kept through the cache; it is 1 in a cache written before it existed."""
    fake.json(
        "GET",
        "/repos/octocat/alpha/actions/runs",
        {"total_count": 1, "workflow_runs": [{**run(5, 1, "2026-12-01T12:00:00Z", "failure"), "run_attempt": 3}]},
    )
    answer = await client.async_get_branch_runs("octocat/alpha", "main")
    assert answer.value is not None
    latest = answer.value.latest_by_workflow[1]
    assert latest.run_attempt == 3
    data = latest.to_dict()
    assert WorkflowRun.from_dict(data) == latest
    del data["run_attempt"]
    assert WorkflowRun.from_dict(data).run_attempt == 1
