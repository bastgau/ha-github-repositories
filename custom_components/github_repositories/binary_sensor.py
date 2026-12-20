# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Binary sensors of the GitHub Repositories integration: the GitHub Actions problem and the need for attention."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant, callback

from .coordinator import followed_repositories, hidden_workflows
from .entity import RepositoryEntity
from .sensor import FAILURE_STATES, RUNNING_STATES, workflow_state

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import GitHubRepositoriesConfigEntry, MainCoordinator
    from .snapshot import ActionsState

PARALLEL_UPDATES = 0

# Translation keys of the binary sensors (the card reads both).
ACTIONS_PROBLEM_KEY = "actions_status"
NEEDS_ATTENTION_KEY = "needs_attention"
BINARY_SENSOR_KEYS = (ACTIONS_PROBLEM_KEY, NEEDS_ATTENTION_KEY)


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
        hidden = hidden_workflows(self.coordinator.config_entry, self.node_id)
        return [
            (workflow.name, workflow_state(actions.latest_runs.get(workflow.id)))
            for workflow in actions.workflows
            if workflow.id not in hidden
        ]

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
            "failing_runs": self._failing_runs(),
        }

    def _failing_runs(self) -> list[dict[str, str]]:
        """Return the failed latest runs of the followed workflows, with the page of each run.

        Returns:
            list[dict[str, str]]: ``{"name": <workflow>, "url": <run page>}`` per failed workflow.

        """
        actions = self.actions
        if actions is None:
            return []
        hidden = hidden_workflows(self.coordinator.config_entry, self.node_id)
        runs: list[dict[str, str]] = []
        for workflow in actions.workflows:
            run = actions.latest_runs.get(workflow.id)
            if workflow.id not in hidden and run is not None and workflow_state(run) in FAILURE_STATES:
                runs.append({"name": workflow.name, "url": run.url})
        return runs


class NeedsAttentionBinarySensor(RepositoryEntity, BinarySensorEntity):
    """On when a repository needs attention: a failed workflow, an open pull request, or the repository unreachable.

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
            hidden = hidden_workflows(self.coordinator.config_entry, self.node_id)
            if any(
                workflow_state(state.actions.latest_runs.get(workflow.id)) in FAILURE_STATES
                for workflow in state.actions.workflows
                if workflow.id not in hidden
            ):
                reasons.append("ci_failure")
        if state.repository is not None and state.repository.open_pull_requests > 0:
            reasons.append("open_pull_requests")
        return reasons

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
        return {"reasons": self._reasons()}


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
        """Add the needs-attention sensor of each followed repository, and its Actions problem when it has a workflow."""
        snapshot = main.snapshot
        if snapshot is None:
            return
        candidates: list[BinarySensorEntity] = []
        for node_id in followed_repositories(entry):
            state = snapshot.repositories.get(node_id)
            if state is None or state.repository is None:
                continue
            candidates.append(NeedsAttentionBinarySensor(main, node_id))
            if state.actions is None:
                continue
            hidden = hidden_workflows(entry, node_id)
            if any(workflow.id not in hidden for workflow in state.actions.workflows):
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
