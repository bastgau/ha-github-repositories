"""Shared fixtures for the GitHub Repositories tests."""

# Imported before any Home Assistant fixture starts, so that Home Assistant finds the
# integration under the repository's custom_components/. pytest-homeassistant enables
# custom integrations by default: no fixture is needed for that.
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import custom_components  # noqa: F401  # pylint: disable=unused-import
from custom_components.github_repositories.const import (
    CONF_FOLLOW_NEW,
    CONF_HIDDEN_WORKFLOWS,
    CONF_REPOSITORIES,
    CONF_SEEN_REPOSITORIES,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
)
from custom_components.github_repositories.github_client import (
    BranchRuns,
    Commit,
    Conditional,
    Installations,
    IntegrationDomains,
    Overview,
    Repository,
    RepositorySummary,
    Unreachable,
    Viewer,
    ViewerIdentity,
    Workflow,
    WorkflowRun,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
VIEWER = Viewer(
    node_id="U_1",
    database_id=1,
    login="octocat",
    url="https://github.com/octocat",
    followers=3,
    following=4,
    public_gists=5,
    public_repositories=6,
)
REPO_ID = "R_1"
OTHER_ID = "R_2"


def make_repository(node_id: str = REPO_ID, name: str = "alpha", **overrides: Any) -> Repository:
    """Build a repository model.

    Args:
        node_id (str): The node id.
        name (str): The repository name.
        **overrides (Any): Fields to override.

    Returns:
        Repository: The repository.

    """
    fields: dict[str, Any] = {
        "node_id": node_id,
        "database_id": 10,
        "name": name,
        "name_with_owner": f"octocat/{name}",
        "url": f"https://github.com/octocat/{name}",
        "is_private": True,
        "is_archived": False,
        "is_fork": False,
        "is_mirror": False,
        "is_template": False,
        "default_branch": "main",
        "stars": 7,
        "forks": 2,
        "watchers": 1,
        "open_issues": 0,
        "open_pull_requests": 0,
        "merged_pull_requests": 9,
        "discussions": 0,
        "latest_commit": Commit(message_headline="Fix things", sha="abc", url="https://github.com/c"),
        "latest_issue": None,
        "latest_pull_request": None,
        "latest_discussion": None,
        "latest_release": None,
        "latest_tag": None,
    }
    fields.update(overrides)
    return Repository(**fields)


def make_summary(repository: Repository) -> RepositorySummary:
    """Build the list entry of a repository.

    Args:
        repository (Repository): The repository.

    Returns:
        RepositorySummary: The summary.

    """
    return RepositorySummary.from_dict(repository.to_dict())


def make_workflow(workflow_id: int, name: str) -> Workflow:
    """Build a workflow model.

    Args:
        workflow_id (int): The workflow id.
        name (str): The workflow name.

    Returns:
        Workflow: The workflow.

    """
    return Workflow(
        id=workflow_id,
        node_id=f"W_{workflow_id}",
        name=name,
        path=f".github/workflows/{name.lower()}.yml",
        state="active",
        url="https://github.com/w",
    )


def make_run(workflow_id: int, conclusion: str | None = "success") -> WorkflowRun:
    """Build a workflow run model.

    Args:
        workflow_id (int): The workflow id.
        conclusion (str | None): The conclusion; ``None`` for a run in progress.

    Returns:
        WorkflowRun: The run.

    """
    return WorkflowRun(
        id=100 + workflow_id,
        workflow_id=workflow_id,
        run_number=1,
        status="completed" if conclusion else "in_progress",
        conclusion=conclusion,
        event="push",
        head_sha="abc",
        url="https://github.com/r",
        created_at=NOW,
        updated_at=NOW,
        run_started_at=NOW,
    )


def overview(*answers: Repository | tuple[str, Unreachable]) -> Overview:
    """Build an overview answer.

    Args:
        *answers (Repository | tuple[str, Unreachable]): The repositories, or a node id and its error.

    Returns:
        Overview: The overview.

    """
    repositories: dict[str, Repository | Unreachable] = {}
    for answer in answers:
        if isinstance(answer, Repository):
            repositories[answer.node_id] = answer
        else:
            repositories[answer[0]] = answer[1]
    return Overview(viewer=VIEWER, repositories=repositories, graphql_cost=1)


@pytest.fixture(name="mock_client")
def mock_client_fixture() -> Iterator[MagicMock]:
    """Patch the GitHub client where the integration builds it.

    Yields:
        MagicMock: The client instance; by default one repository with a CI and a Release workflow.

    """
    client = MagicMock()
    client.rate_limits = {}
    client.async_get_viewer = AsyncMock(
        return_value=ViewerIdentity(node_id="U_1", database_id=1, login="octocat", url="https://github.com/octocat")
    )
    client.async_list_repositories = AsyncMock(
        return_value=[make_summary(make_repository()), make_summary(make_repository(OTHER_ID, "beta"))]
    )
    client.async_get_overview = AsyncMock(return_value=overview(make_repository()))
    client.async_list_workflows = AsyncMock(
        return_value=Conditional(value=(make_workflow(1, "CI"), make_workflow(2, "Release")), etag='"w"', modified=True)
    )
    client.async_get_branch_runs = AsyncMock(
        return_value=Conditional(
            value=BranchRuns(latest_by_workflow={1: make_run(1), 2: make_run(2, "failure")}, truncated=False),
            etag='"r"',
            modified=True,
        )
    )
    client.async_get_latest_workflow_run = AsyncMock(return_value=Conditional(value=None, etag=None, modified=True))
    client.async_get_integration_domains = AsyncMock(
        return_value={REPO_ID: IntegrationDomains(domains=frozenset({"alpha"}))}
    )
    with (
        patch("custom_components.github_repositories.GitHubClient", return_value=client),
        patch("custom_components.github_repositories.config_flow.GitHubClient", return_value=client),
    ):
        yield client


@pytest.fixture(name="mock_analytics")
def mock_analytics_fixture() -> Iterator[MagicMock]:
    """Patch the analytics client.

    Yields:
        MagicMock: The client instance.

    """
    analytics = MagicMock()
    analytics.async_get_installations = AsyncMock(
        return_value={"alpha": Installations(total=12, versions={"1.0.0": 2, "1.1.0": 10})}
    )
    with patch("custom_components.github_repositories.AnalyticsClient", return_value=analytics):
        yield analytics


@pytest.fixture(name="config_entry")
def config_entry_fixture() -> MockConfigEntry:
    """Return a config entry following one repository.

    Returns:
        MockConfigEntry: The entry, not added to Home Assistant.

    """
    return MockConfigEntry(
        domain=DOMAIN,
        title="octocat",
        unique_id="1",
        data={
            "access_token": "token",
            CONF_REPOSITORIES: [REPO_ID],
            CONF_SEEN_REPOSITORIES: [REPO_ID, OTHER_ID],
            CONF_FOLLOW_NEW: False,
        },
        options={CONF_UPDATE_INTERVAL: 120, CONF_HIDDEN_WORKFLOWS: {}},
    )
