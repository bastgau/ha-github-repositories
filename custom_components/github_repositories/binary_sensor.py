# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Binary sensors of the GitHub Repositories integration: the GitHub Actions problem of each repository."""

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


class ActionsProblemBinarySensor(RepositoryEntity, BinarySensorEntity):
    """On when the latest run of a followed workflow of the repository failed.

    The unique id keeps the key ``actions_status`` of the former enum sensor, so the removal rules of
    ``lifecycle`` (every workflow hidden) apply unchanged.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (BinarySensorDeviceClass): The problem device class.

    """

    _attr_translation_key = "actions_status"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MainCoordinator, node_id: str) -> None:
        """Create the binary sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.

        """
        super().__init__(coordinator, node_id, "actions_status")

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
        """Add a problem sensor for each followed repository with at least one followed workflow."""
        snapshot = main.snapshot
        if snapshot is None:
            return
        new: list[ActionsProblemBinarySensor] = []
        for node_id in followed_repositories(entry):
            state = snapshot.repositories.get(node_id)
            if state is None or state.repository is None or state.actions is None:
                continue
            hidden = hidden_workflows(entry, node_id)
            if not any(workflow.id not in hidden for workflow in state.actions.workflows):
                continue
            entity = ActionsProblemBinarySensor(main, node_id)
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
