"""GitHub Actions helpers shared by the entities: the state of a workflow from its latest run."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import LOGGER

if TYPE_CHECKING:
    from .github_client import WorkflowRun

WORKFLOW_STATES = [
    "queued",
    "in_progress",
    "waiting",
    "requested",
    "pending",
    "success",
    "failure",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "neutral",
    "stale",
    "startup_failure",
]
FAILURE_STATES = frozenset({"failure", "timed_out", "startup_failure"})
RUNNING_STATES = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})


def workflow_state(run: WorkflowRun | None) -> str | None:
    """Return the state of a workflow from its latest run.

    Args:
        run (WorkflowRun | None): The latest run on the default branch.

    Returns:
        str | None: The conclusion of a completed run, else its status; ``None`` without run or for a value
        outside the enum options.

    """
    if run is None:
        return None
    value = run.conclusion if run.status == "completed" else run.status
    if value not in WORKFLOW_STATES:
        LOGGER.debug("Unknown GitHub Actions state %s", value)
        return None
    return value
