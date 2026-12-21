# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Base classes of the GitHub Repositories entities: device info and availability."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN, MANUFACTURER
from .coordinator import DailyCoordinator, MainCoordinator

if TYPE_CHECKING:
    from .github_client import Repository
    from .snapshot import RepositoryState


def repository_device_info(coordinator: MainCoordinator, node_id: str) -> DeviceInfo:
    """Return the device info of a repository device.

    Args:
        coordinator (MainCoordinator): The main coordinator.
        node_id (str): The repository node id.

    Returns:
        DeviceInfo: The device info, named ``owner/name`` and attached to the account device.

    """
    snapshot = coordinator.snapshot
    state = snapshot.repositories.get(node_id) if snapshot is not None else None
    repository = state.repository if state is not None else None
    return DeviceInfo(
        identifiers={(DOMAIN, node_id)},
        name=repository.name_with_owner if repository is not None else node_id,
        manufacturer=MANUFACTURER,
        model="Repository",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=repository.url if repository is not None else None,
        via_device_id=coordinator.config_entry.runtime_data.account_device_id,
    )


class GitHubMainEntity(CoordinatorEntity[MainCoordinator]):
    """An entity of the main coordinator, available while its data is younger than the maximum age.

    Attributes:
        _attr_has_entity_name (bool): The entity name is relative to its device.
        _attr_attribution (str): The attribution of the data.

    """

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    @property
    @override
    def available(self) -> bool:
        """Tell whether the cached data is still shown (not the last refresh status, see architecture §5.3).

        Returns:
            bool: ``True`` while the main snapshot is younger than its maximum age.

        """
        return self.coordinator.is_fresh()

    @property
    def gone(self) -> bool:
        """Tell whether the item of the entity disappeared on GitHub (deleted, turned off) after a successful refresh.

        Returns:
            bool: ``False`` by default; the entities of an item that can disappear override it.

        """
        return False

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Write the state, or stop providing the entity when its item is gone.

        The entity is removed from Home Assistant but kept in the entity registry: it shows as no longer provided,
        with its history, and the user can delete it. Nothing is removed from the registry automatically.

        """
        if self.gone:
            self.hass.async_create_task(self.async_remove(), f"{self.entity_id} no longer provided")
            return
        super()._handle_coordinator_update()


class AccountEntity(GitHubMainEntity):
    """An entity of the account device.

    Attributes:
        _attr_unique_id (str): ``<viewer node id>_<key>``.
        _attr_device_info (DeviceInfo): The account device.

    """

    def __init__(self, coordinator: MainCoordinator, key: str) -> None:
        """Attach the entity to the account device.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            key (str): The key of the entity, suffix of its unique id.

        """
        super().__init__(coordinator)
        viewer = coordinator.data.viewer
        self._attr_unique_id = f"{viewer.node_id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, viewer.node_id)})


class RepositoryEntity(GitHubMainEntity):
    """An entity of a repository device.

    Attributes:
        node_id (str): The repository node id.
        _attr_unique_id (str): ``<repository node id>_<key>``.
        _attr_device_info (DeviceInfo): The repository device.

    """

    def __init__(self, coordinator: MainCoordinator, node_id: str, key: str) -> None:
        """Attach the entity to the repository device.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.
            key (str): The key of the entity, suffix of its unique id.

        """
        super().__init__(coordinator)
        self.node_id = node_id
        self._attr_unique_id = f"{node_id}_{key}"
        self._attr_device_info = repository_device_info(coordinator, node_id)

    @property
    def repository_state(self) -> RepositoryState | None:
        """The state of the repository in the main snapshot.

        Returns:
            RepositoryState | None: The state, or ``None``.

        """
        snapshot = self.coordinator.snapshot
        return snapshot.repositories.get(self.node_id) if snapshot is not None else None

    @property
    def repository(self) -> Repository | None:
        """The last good data of the repository.

        Returns:
            Repository | None: The repository, or ``None``.

        """
        state = self.repository_state
        return state.repository if state is not None else None

    @property
    @override
    def available(self) -> bool:
        """Tell whether the repository data is shown.

        Returns:
            bool: ``True`` while the data is fresh and the repository has data and is reachable.

        """
        state = self.repository_state
        return super().available and state is not None and state.repository is not None and state.unreachable is None


class InstallationsEntity(CoordinatorEntity[DailyCoordinator]):
    """An entity of the daily coordinator attached to a repository device.

    Attributes:
        _attr_has_entity_name (bool): The entity name is relative to its device.
        _attr_attribution (str): The attribution of the data.
        node_id (str): The repository node id.
        _attr_unique_id (str): ``<repository node id>_<key>``.
        _attr_device_info (DeviceInfo): The repository device.

    """

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: DailyCoordinator, main: MainCoordinator, node_id: str, key: str) -> None:
        """Attach the entity to the repository device.

        Args:
            coordinator (DailyCoordinator): The daily coordinator.
            main (MainCoordinator): The main coordinator, for the device info.
            node_id (str): The repository node id.
            key (str): The key of the entity, suffix of its unique id.

        """
        super().__init__(coordinator)
        self.node_id = node_id
        self._attr_unique_id = f"{node_id}_{key}"
        self._attr_device_info = repository_device_info(main, node_id)

    @property
    @override
    def available(self) -> bool:
        """Tell whether the cached daily data is still shown.

        Returns:
            bool: ``True`` while the daily snapshot is younger than its maximum age.

        """
        return self.coordinator.is_fresh()

    @property
    def gone(self) -> bool:
        """Tell whether the item of the entity disappeared on GitHub (deleted, turned off) after a successful refresh.

        Returns:
            bool: ``False`` by default; the entities of an item that can disappear override it.

        """
        return False

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Write the state, or stop providing the entity when its item is gone.

        The entity is removed from Home Assistant but kept in the entity registry: it shows as no longer provided,
        with its history, and the user can delete it. Nothing is removed from the registry automatically.

        """
        if self.gone:
            self.hass.async_create_task(self.async_remove(), f"{self.entity_id} no longer provided")
            return
        super()._handle_coordinator_update()
