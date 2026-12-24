# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Binary sensors of the GitHub Repositories integration: GitHub Actions problems and the need for attention."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant, callback

from .actions import FAILURE_STATES, RUNNING_STATES, workflow_state
from .coordinator import followed_repositories, hidden_workflows, ignored_labels
from .entity import AccountEntity, RepositoryEntity

if TYPE_CHECKING:
    from collections.abc import Collection

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import GitHubRepositoriesConfigEntry, MainCoordinator
    from .github_client import Workflow, WorkflowRun
    from .snapshot import ActionsState

PARALLEL_UPDATES = 0

# Translation keys of the binary sensors (the card reads both).
ACTIONS_PROBLEM_KEY = "actions_status"
WORKFLOW_KEY = "workflow"
NEEDS_ATTENTION_KEY = "needs_attention"
BINARY_SENSOR_KEYS = (ACTIONS_PROBLEM_KEY, NEEDS_ATTENTION_KEY)
# Problem of the whole account, for the automations: the card does not read it.
ACCOUNT_ACTIONS_PROBLEM_KEY = "account_actions_status"


def _failing_runs(actions: ActionsState, hidden: Collection[int]) -> list[dict[str, str | int]]:
    """Return the failed latest runs of the workflows that are not hidden, with the page of each run.

    Args:
        actions (ActionsState): The Actions state of a repository.
        hidden (Collection[int]): The ids of its hidden workflows.

    Returns:
        list[dict[str, str | int]]: ``{"name": <workflow>, "url": <run page>, "attempt": <run attempt>}`` per failed
        workflow; a re-run keeps the URL, only its attempt changes.

    """
    runs: list[dict[str, str | int]] = []
    for workflow in actions.workflows:
        run = actions.latest_runs.get(workflow.id)
        if workflow.id not in hidden and run is not None and workflow_state(run) in FAILURE_STATES:
            runs.append({"name": workflow.name, "url": run.url, "attempt": run.run_attempt})
    return runs


class ActionsProblemBinarySensor(RepositoryEntity, BinarySensorEntity):
    """On when the latest run of a followed workflow of the repository failed.

    The unique id keeps the key ``actions_status`` of the former enum sensor, so the removal rules of
    ``lifecycle`` (every workflow hidden) apply unchanged.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (BinarySensorDeviceClass): The problem device class.

    """

    _attr_translation_key = ACTIONS_PROBLEM_KEY
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MainCoordinator, node_id: str) -> None:
        """Create the binary sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.

        """
        super().__init__(coordinator, node_id, ACTIONS_PROBLEM_KEY)

    @property
    def actions(self) -> ActionsState | None:
        """The Actions state of the repository.

        Returns:
            ActionsState | None: The state, ``None`` until the Actions calls succeeded once.

        """
        state = self.repository_state
        return state.actions if state is not None else None

    def _states(self) -> list[tuple[str, str | None]]:
        """Return the name and state of each followed workflow.

        Returns:
            list[tuple[str, str | None]]: Name and state, for the workflows that are not hidden.

        """
        actions = self.actions
        if actions is None:
            return []
        hidden = hidden_workflows(self.coordinator.config_entry, self.node_id, actions.workflows)
        return [
            (workflow.name, workflow_state(actions.latest_runs.get(workflow.id)))
            for workflow in actions.workflows
            if workflow.id not in hidden
        ]

    @property
    @override
    def gone(self) -> bool:
        """Tell whether every followed workflow is gone from a successful list (deleted on GitHub).

        Returns:
            bool: ``True`` when the Actions data is known and no followed workflow is listed any more.

        """
        return self.actions is not None and not self._states()

    @property
    @override
    def available(self) -> bool:
        """Tell whether the problem is shown.

        Returns:
            bool: ``True`` while the Actions data is available and at least one followed workflow is still listed;
            ``False`` once every workflow was deleted on GitHub (the entity is kept, never removed).

        """
        return super().available and self.actions is not None and bool(self._states())

    @property
    @override
    def is_on(self) -> bool:
        """Whether the latest run of a followed workflow failed (``failure``, ``timed_out``, ``startup_failure``).

        Returns:
            bool: ``True`` on a failure; ``cancelled``, ``skipped``, ``neutral``, ``stale`` and ``action_required``
            are not failures.

        """
        return any(state in FAILURE_STATES for _, state in self._states())

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The failing and running workflows.

        Returns:
            dict[str, Any]: The attributes.

        """
        states = self._states()
        return {
            "failing_workflows": [name for name, state in states if state in FAILURE_STATES],
            "running_workflows": [name for name, state in states if state in RUNNING_STATES],
            "failing_runs": self._runs(),
            **self._counts(),
        }

    def _counts(self) -> dict[str, int]:
        """Count the workflows: followed, succeeded among them, and ignored (hidden).

        Returns:
            dict[str, int]: ``workflows_followed``, ``workflows_succeeded`` (OK: the latest run did not fail, or there
            is no run on the watched branches) and
            ``workflows_ignored``.

        """
        actions = self.actions
        if actions is None:
            return {"workflows_followed": 0, "workflows_succeeded": 0, "workflows_ignored": 0}
        states = self._states()
        return {
            "workflows_followed": len(states),
            # OK unless failed: success, skipped, cancelled, in progress... and no run on the watched branches.
            "workflows_succeeded": sum(1 for _, state in states if state not in FAILURE_STATES),
            "workflows_ignored": len(actions.workflows) - len(states),
        }

    def _runs(self) -> list[dict[str, str | int]]:
        """Return the failed latest runs of the followed workflows.

        Returns:
            list[dict[str, str | int]]: See ``_failing_runs``.

        """
        actions = self.actions
        if actions is None:
            return []
        return _failing_runs(actions, hidden_workflows(self.coordinator.config_entry, self.node_id, actions.workflows))


class AccountActionsProblemBinarySensor(AccountEntity, BinarySensorEntity):
    """On when the latest run of a followed workflow failed in any followed repository.

    A repository that GitHub does not return for a while keeps its last known runs, so that a failure does not leave the
    list and come back: an automation comparing the list before and after would notify it twice.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (BinarySensorDeviceClass): The problem device class.
        _unrecorded_attributes (frozenset[str]): The lists are not recorded, only the state is.

    """

    _attr_translation_key = ACCOUNT_ACTIONS_PROBLEM_KEY
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _unrecorded_attributes = frozenset({"failing_repositories", "failing_runs"})

    def __init__(self, coordinator: MainCoordinator) -> None:
        """Create the binary sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.

        """
        super().__init__(coordinator, ACCOUNT_ACTIONS_PROBLEM_KEY)

    def _repositories(self) -> list[tuple[str, list[dict[str, str | int]]]]:
        """Return the failed runs of each followed repository whose Actions data is known.

        Returns:
            list[tuple[str, list[dict[str, str | int]]]]: ``owner/name`` and failed runs, in the order of the
            repositories followed.

        """
        entry = self.coordinator.config_entry
        snapshot = self.coordinator.snapshot
        if snapshot is None:
            return []
        result: list[tuple[str, list[dict[str, str | int]]]] = []
        for node_id in followed_repositories(entry):
            state = snapshot.repositories.get(node_id)
            if state is None or state.repository is None or state.actions is None:
                continue
            hidden = hidden_workflows(entry, node_id, state.actions.workflows)
            result.append((state.repository.name_with_owner, _failing_runs(state.actions, hidden)))
        return result

    @property
    @override
    def is_on(self) -> bool | None:
        """Whether a followed workflow failed in a followed repository.

        Returns:
            bool | None: ``True`` on a failure; ``None`` (unknown) while the Actions data of no repository is known, so
            that a token without the Actions permission does not look like a success.

        """
        repositories = self._repositories()
        if not repositories:
            return None
        return any(runs for _, runs in repositories)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The failing repositories and runs.

        Returns:
            dict[str, Any]: ``failing_repositories`` and ``failing_runs``, each run with its repository.

        """
        failing = [(repository, runs) for repository, runs in self._repositories() if runs]
        return {
            "failing_repositories": [repository for repository, _ in failing],
            "failing_runs": [{"repository": repository, **run} for repository, runs in failing for run in runs],
        }


class WorkflowProblemBinarySensor(RepositoryEntity, BinarySensorEntity):
    """On when the latest run of a workflow on the watched branches failed (``failure``, ``timed_out``...).

    Named "Action <workflow>" (entity id ``binary_sensor.<owner>_<repository>_action_<workflow>``); the name follows a
    rename of the workflow on GitHub, the entity id stays.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (BinarySensorDeviceClass): The problem device class.
        workflow_id (int): The workflow id.
        _attr_translation_placeholders (dict[str, str]): The workflow name, for the translated name.

    """

    _attr_translation_key = WORKFLOW_KEY
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MainCoordinator, node_id: str, workflow: Workflow) -> None:
        """Create the binary sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.
            workflow (Workflow): The workflow.

        """
        super().__init__(coordinator, node_id, f"{WORKFLOW_KEY}_{workflow.id}")
        self.workflow_id = workflow.id
        self._attr_translation_placeholders = {"workflow": workflow.name}

    @property
    def actions(self) -> ActionsState | None:
        """The Actions state of the repository.

        Returns:
            ActionsState | None: The state, ``None`` until the Actions calls succeeded once.

        """
        state = self.repository_state
        return state.actions if state is not None else None

    @property
    def workflow(self) -> Workflow | None:
        """The workflow in the last successful list.

        Returns:
            Workflow | None: The workflow, or ``None`` when it is no longer listed.

        """
        actions = self.actions
        if actions is None:
            return None
        return next((workflow for workflow in actions.workflows if workflow.id == self.workflow_id), None)

    @property
    def latest_run(self) -> WorkflowRun | None:
        """The latest run of the workflow on the watched branches.

        Returns:
            WorkflowRun | None: The run, or ``None``.

        """
        actions = self.actions
        return actions.latest_runs.get(self.workflow_id) if actions is not None else None

    def _workflow_page(self, workflow: Workflow | None) -> str | None:
        """Return the page of the workflow on GitHub (its runs), not its YAML file.

        Args:
            workflow (Workflow | None): The workflow.

        Returns:
            str | None: ``<repository>/actions/workflows/<file>`` for a workflow of ``.github/workflows/``; the URL
            GitHub gives for the others (Dependabot, CodeQL... already their Actions page); ``None`` without workflow.

        """
        if workflow is None:
            return None
        repository = self.repository
        prefix = ".github/workflows/"
        if repository is not None and workflow.path.startswith(prefix):
            return f"{repository.url}/actions/workflows/{workflow.path.removeprefix(prefix)}"
        return workflow.url

    @property
    @override
    def gone(self) -> bool:
        """Tell whether the workflow is missing from a successful list (deleted on GitHub).

        Returns:
            bool: ``True`` when the Actions data is known and the workflow is not in it.

        """
        return self.actions is not None and self.workflow is None

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Follow a rename of the workflow, then write the state."""
        if (workflow := self.workflow) is not None:
            self._attr_translation_placeholders = {"workflow": workflow.name}
        super()._handle_coordinator_update()

    @property
    @override
    def available(self) -> bool:
        """Tell whether the workflow is shown.

        Returns:
            bool: ``True`` while the Actions data is available and the workflow is listed.

        """
        return super().available and self.workflow is not None

    @property
    @override
    def is_on(self) -> bool | None:
        """Whether the latest run on the watched branches failed.

        Returns:
            bool | None: ``True`` for ``failure``, ``timed_out`` or ``startup_failure``; ``None`` (unknown) when the
            workflow has no run on the watched branches, so that a wrong branch name does not look like a success.

        """
        run = self.latest_run
        if run is None:
            return None
        return workflow_state(run) in FAILURE_STATES

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The status of the latest run, the workflow and its run.

        Returns:
            dict[str, Any]: The attributes; ``status`` keeps the detailed state (``in_progress``, ``success``...).

        """
        workflow = self.workflow
        run = self.latest_run
        return {
            "status": workflow_state(run),
            "branch": run.head_branch if run else None,
            "workflow_url": self._workflow_page(workflow),
            "workflow_path": workflow.path if workflow else None,
            "workflow_state": workflow.state if workflow else None,
            "run_number": run.run_number if run else None,
            "run_url": run.url if run else None,
            "event": run.event if run else None,
            "head_sha": run.head_sha if run else None,
            "run_started_at": run.run_started_at.isoformat() if run and run.run_started_at else None,
            "run_updated_at": run.updated_at.isoformat() if run else None,
        }


class NeedsAttentionBinarySensor(RepositoryEntity, BinarySensorEntity):
    """On when a repository needs attention: a failed workflow, an open issue or pull request, or the repository unreachable.

    Unlike the other entities of a repository, it stays available while GitHub does not return the repository, so
    that it can say so; it is unavailable only when the data itself is too old.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (BinarySensorDeviceClass): The problem device class.

    """

    _attr_translation_key = NEEDS_ATTENTION_KEY
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MainCoordinator, node_id: str) -> None:
        """Create the binary sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.

        """
        super().__init__(coordinator, node_id, NEEDS_ATTENTION_KEY)

    def _reasons(self) -> list[str]:
        """Return why the repository needs attention.

        Returns:
            list[str]: Among ``unreachable``, ``ci_failure`` and ``open_pull_requests``; empty when nothing is wrong.

        """
        state = self.repository_state
        if state is None:
            return []
        if state.unreachable is not None:
            return ["unreachable"]
        reasons: list[str] = []
        if state.actions is not None:
            hidden = hidden_workflows(self.coordinator.config_entry, self.node_id, state.actions.workflows)
            if any(
                workflow_state(state.actions.latest_runs.get(workflow.id)) in FAILURE_STATES
                for workflow in state.actions.workflows
                if workflow.id not in hidden
            ):
                reasons.append("ci_failure")
        repository = state.repository
        if repository is not None:
            if self._counted(repository.open_issues, repository.open_issue_labels):
                reasons.append("open_issues")
            if self._counted(repository.open_pull_requests, repository.open_pull_request_labels):
                reasons.append("open_pull_requests")
        return reasons

    def _counted(self, total: int, labels: tuple[tuple[str, ...], ...]) -> int:
        """Count the open issues or pull requests that need attention: those without an ignored label.

        Args:
            total (int): How many are open.
            labels (tuple[tuple[str, ...], ...]): The labels of the newest of them (at most 50); the others count.

        Returns:
            int: How many need attention.

        """
        ignored = {label.casefold() for label in ignored_labels(self.coordinator.config_entry)}
        kept = sum(1 for item in labels if not ignored & {label.casefold() for label in item})
        return kept + max(total - len(labels), 0)

    @property
    @override
    def available(self) -> bool:
        """Tell whether the state is shown: while the data is fresh, even when GitHub no longer returns the repository.

        Returns:
            bool: ``True`` while the main data is younger than its maximum age and the repository is in it.

        """
        return self.coordinator.is_fresh() and self.repository_state is not None

    @property
    @override
    def is_on(self) -> bool:
        """Whether the repository needs attention.

        Returns:
            bool: ``True`` when at least one reason applies.

        """
        return bool(self._reasons())

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the repository needs attention.

        Returns:
            dict[str, Any]: The ``reasons`` list.

        """
        state = self.repository_state
        repository = state.repository if state is not None else None
        return {
            "reasons": self._reasons(),
            "open_issues": (
                self._counted(repository.open_issues, repository.open_issue_labels) if repository else None
            ),
            "open_pull_requests": (
                self._counted(repository.open_pull_requests, repository.open_pull_request_labels)
                if repository
                else None
            ),
        }


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: GitHubRepositoriesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the GitHub Actions problem sensors justified by the main snapshot, and add new ones after each refresh.

    Removal is not done here but in ``lifecycle.async_sync_registries``.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.
        async_add_entities (AddConfigEntryEntitiesCallback): Adds the entities.

    """
    main = entry.runtime_data.main
    added: set[str] = set()

    @callback
    def _add_entities() -> None:
        """Add the Actions problem of the account, then the problem sensors of each followed repository."""
        snapshot = main.snapshot
        if snapshot is None:
            return
        candidates: list[BinarySensorEntity] = [AccountActionsProblemBinarySensor(main)]
        for node_id in followed_repositories(entry):
            state = snapshot.repositories.get(node_id)
            if state is None or state.repository is None:
                continue
            candidates.append(NeedsAttentionBinarySensor(main, node_id))
            if state.actions is None:
                continue
            hidden = hidden_workflows(entry, node_id, state.actions.workflows)
            workflows = [workflow for workflow in state.actions.workflows if workflow.id not in hidden]
            candidates.extend(WorkflowProblemBinarySensor(main, node_id, workflow) for workflow in workflows)
            if workflows:
                candidates.append(ActionsProblemBinarySensor(main, node_id))
        new: list[BinarySensorEntity] = []
        for entity in candidates:
            unique_id = entity.unique_id
            if unique_id is None or unique_id in added:
                continue
            added.add(unique_id)
            entity.async_on_remove(partial(added.discard, unique_id))
            new.append(entity)
        if new:
            async_add_entities(new)

    entry.async_on_unload(main.async_add_listener(_add_entities))
    _add_entities()
