"""Integration-side state built from the client models, and its JSON form for the Store."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .github_client import Installations, Repository, Unreachable, Viewer, Workflow, WorkflowRun
from .github_client.models import parse_datetime

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionsState:
    """The GitHub Actions state of one repository, from the last successful answers.

    Attributes:
        workflows (tuple[Workflow, ...]): Last successful list, deleted workflows excluded.
        latest_runs (dict[int, WorkflowRun]): Workflow id to its latest run on the default branch.
        runs_truncated (bool): Whether the branch runs page did not hold every run.
        workflows_etag (str | None): ETag of the workflows list.
        runs_etag (str | None): ETag of the branch runs page.
        workflow_run_etags (dict[int, str]): ETag of the per-workflow fallback calls, by workflow id.
        branches (tuple[str, ...]): The watched branches the runs were read for (empty: the default branch), so that
        a change of the option reads them again.

    """

    workflows: tuple[Workflow, ...]
    latest_runs: dict[int, WorkflowRun]
    runs_truncated: bool
    workflows_etag: str | None
    runs_etag: str | None
    workflow_run_etags: dict[int, str]
    branches: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class RepositoryState:
    """The state of one followed repository.

    Attributes:
        repository (Repository | None): Last good data; ``None`` if never fetched.
        unreachable (Unreachable | None): Set when the last answer said the repository could not be read.
        actions (ActionsState | None): ``None`` until the Actions calls succeed once.
        actions_error (str | None): Last Actions failure (one of the ``ACTIONS_ERROR_*`` constants).

    """

    repository: Repository | None
    unreachable: Unreachable | None
    actions: ActionsState | None
    actions_error: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class MainSnapshot:
    """The data of the main coordinator.

    Attributes:
        fetched_at (datetime): UTC time of the last successful refresh.
        viewer (Viewer): The account and its counters.
        repositories (dict[str, RepositoryState]): Followed repositories only, by node id.

    """

    fetched_at: datetime
    viewer: Viewer
    repositories: dict[str, RepositoryState]


@dataclass(frozen=True, slots=True, kw_only=True)
class DailySnapshot:
    """The data of the daily coordinator.

    Attributes:
        fetched_at (datetime): UTC time of the last successful refresh.
        domains (dict[str, frozenset[str]]): Repository node id to its domains; absent means never fetched.
        installations (dict[str, Installations] | None): The whole analytics file; ``None`` if never fetched.
        installations_fetched_at (datetime | None): When the analytics file was downloaded.

    """

    fetched_at: datetime
    domains: dict[str, frozenset[str]]
    installations: dict[str, Installations] | None
    installations_fetched_at: datetime | None


def _actions_to_json(actions: ActionsState) -> dict[str, Any]:
    """Convert an ``ActionsState`` to JSON.

    Args:
        actions (ActionsState): The state.

    Returns:
        dict[str, Any]: Its JSON form.

    """
    return {
        "workflows": [workflow.to_dict() for workflow in actions.workflows],
        "latest_runs": {str(key): run.to_dict() for key, run in actions.latest_runs.items()},
        "runs_truncated": actions.runs_truncated,
        "workflows_etag": actions.workflows_etag,
        "runs_etag": actions.runs_etag,
        "workflow_run_etags": {str(key): etag for key, etag in actions.workflow_run_etags.items()},
        "branches": list(actions.branches),
    }


def _actions_from_json(data: Mapping[str, Any]) -> ActionsState:
    """Build an ``ActionsState`` from its JSON form.

    Args:
        data (Mapping[str, Any]): The JSON form.

    Returns:
        ActionsState: The state.

    """
    return ActionsState(
        workflows=tuple(Workflow.from_dict(item) for item in data["workflows"]),
        latest_runs={int(key): WorkflowRun.from_dict(value) for key, value in data["latest_runs"].items()},
        runs_truncated=data["runs_truncated"],
        workflows_etag=data.get("workflows_etag"),
        runs_etag=data.get("runs_etag"),
        workflow_run_etags={int(key): value for key, value in data.get("workflow_run_etags", {}).items()},
        branches=tuple(data.get("branches", ())),
    )


def main_snapshot_to_json(snapshot: MainSnapshot) -> dict[str, Any]:
    """Convert a ``MainSnapshot`` to JSON.

    Args:
        snapshot (MainSnapshot): The snapshot.

    Returns:
        dict[str, Any]: Its JSON form.

    """
    return {
        "fetched_at": snapshot.fetched_at.isoformat(),
        "viewer": snapshot.viewer.to_dict(),
        "repositories": {
            node_id: {
                "repository": state.repository.to_dict() if state.repository else None,
                "unreachable": state.unreachable.to_dict() if state.unreachable else None,
                "actions": _actions_to_json(state.actions) if state.actions else None,
                "actions_error": state.actions_error,
            }
            for node_id, state in snapshot.repositories.items()
        },
    }


def main_snapshot_from_json(data: Mapping[str, Any]) -> MainSnapshot:
    """Build a ``MainSnapshot`` from its JSON form.

    Args:
        data (Mapping[str, Any]): The JSON form.

    Returns:
        MainSnapshot: The snapshot.

    """
    return MainSnapshot(
        fetched_at=parse_datetime(data["fetched_at"]),
        viewer=Viewer.from_dict(data["viewer"]),
        repositories={
            node_id: RepositoryState(
                repository=Repository.from_dict(state["repository"]) if state.get("repository") else None,
                unreachable=Unreachable.from_dict(state["unreachable"]) if state.get("unreachable") else None,
                actions=_actions_from_json(state["actions"]) if state.get("actions") else None,
                actions_error=state.get("actions_error"),
            )
            for node_id, state in data["repositories"].items()
        },
    )


def daily_snapshot_to_json(snapshot: DailySnapshot) -> dict[str, Any]:
    """Convert a ``DailySnapshot`` to JSON, without the analytics file (saved in its own Store).

    Args:
        snapshot (DailySnapshot): The snapshot.

    Returns:
        dict[str, Any]: Its JSON form.

    """
    return {
        "fetched_at": snapshot.fetched_at.isoformat(),
        "domains": {node_id: sorted(domains) for node_id, domains in snapshot.domains.items()},
        "installations_fetched_at": (
            snapshot.installations_fetched_at.isoformat() if snapshot.installations_fetched_at else None
        ),
    }


def daily_snapshot_from_json(data: Mapping[str, Any]) -> DailySnapshot:
    """Build a ``DailySnapshot`` from its JSON form; ``installations`` is left ``None``.

    Args:
        data (Mapping[str, Any]): The JSON form.

    Returns:
        DailySnapshot: The snapshot, to be completed with the analytics Store.

    """
    fetched = data.get("installations_fetched_at")
    return DailySnapshot(
        fetched_at=parse_datetime(data["fetched_at"]),
        domains={node_id: frozenset(domains) for node_id, domains in data["domains"].items()},
        installations=None,
        installations_fetched_at=parse_datetime(fetched) if fetched else None,
    )
