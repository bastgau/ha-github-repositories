"""API client of the GitHub Repositories integration.

Talks to the GitHub API and to the Home Assistant analytics server. Never imports ``homeassistant``.
"""

from .analytics import AnalyticsClient
from .client import MAIN_CHUNK_SIZE, GitHubClient
from .exceptions import (
    AnalyticsError,
    GitHubAuthenticationError,
    GitHubClientError,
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
    Installations,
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
)

__all__ = [
    "MAIN_CHUNK_SIZE",
    "Activity",
    "AnalyticsClient",
    "AnalyticsError",
    "BranchRuns",
    "Commit",
    "Conditional",
    "GitHubAuthenticationError",
    "GitHubClient",
    "GitHubClientError",
    "GitHubConnectionError",
    "GitHubNotFoundError",
    "GitHubPermissionError",
    "GitHubRateLimitError",
    "GitHubResponseError",
    "Installations",
    "IntegrationDomains",
    "Item",
    "Overview",
    "RateLimit",
    "Release",
    "Repository",
    "RepositorySummary",
    "Tag",
    "Unreachable",
    "UnreachableReason",
    "Viewer",
    "ViewerIdentity",
    "Workflow",
    "WorkflowRun",
]
