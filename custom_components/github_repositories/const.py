"""Constants of the GitHub Repositories integration."""

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "github_repositories"
LOGGER = logging.getLogger(__package__)

CONF_REPOSITORIES: Final = "repositories"
CONF_SEEN_REPOSITORIES: Final = "seen_repositories"
CONF_FOLLOW_NEW: Final = "follow_new_repositories"
CONF_UPDATE_INTERVAL: Final = "update_interval"
CONF_HIDDEN_WORKFLOWS: Final = "hidden_workflows"
# Workflows hidden in every repository, by file (".github/workflows/x.yml"), and per repository the ids shown again.
CONF_HIDDEN_WORKFLOW_FILES: Final = "hidden_workflow_files"
CONF_SHOWN_WORKFLOWS: Final = "shown_workflows"
# Labels of the issues and pull requests that never make a repository need attention.
CONF_IGNORED_LABELS: Final = "ignored_labels"
DEFAULT_IGNORED_LABELS: Final = ("no-attention",)
# Watched branches: a list of patterns for every repository, and per repository a list that replaces it.
CONF_BRANCHES: Final = "branches"
CONF_REPOSITORY_BRANCHES: Final = "repository_branches"

DEFAULT_UPDATE_INTERVAL: Final = 120
MIN_UPDATE_INTERVAL: Final = 15
MAX_UPDATE_INTERVAL: Final = 1440

DAILY_INTERVAL: Final = timedelta(days=1)
# The analytics file is downloaded again when its copy is older than this. Slightly less than the daily
# interval: the daily timer fires about 24 h after the previous refresh, when the cached file is a few
# seconds younger than 24 h, and would otherwise be skipped for a whole extra day.
ANALYTICS_MAX_CACHE_AGE: Final = DAILY_INTERVAL - timedelta(hours=1)
MAIN_MAX_AGE: Final = timedelta(hours=6)
DAILY_MAX_AGE: Final = timedelta(days=7)

STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 10

ATTRIBUTION: Final = "Data provided by GitHub"
MANUFACTURER: Final = "GitHub"
MAX_STATE_LENGTH: Final = 255

ISSUE_REPOSITORY_UNREACHABLE: Final = "repository_unreachable"
ISSUE_MISSING_PERMISSION: Final = "missing_permission"

# Recorded in RepositoryState.actions_error when the Actions calls of a repository fail.
ACTIONS_ERROR_PERMISSION: Final = "permission"
ACTIONS_ERROR_NOT_FOUND: Final = "not_found"
ACTIONS_ERROR_CONNECTION: Final = "connection"
ACTIONS_ERROR_RESPONSE: Final = "unexpected_response"
