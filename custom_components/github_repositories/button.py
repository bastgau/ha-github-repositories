# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Button of the GitHub Repositories integration: refresh every repository now, from the account device."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from homeassistant.components.button import ButtonEntity

from .entity import AccountEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import GitHubRepositoriesConfigEntry

PARALLEL_UPDATES = 0

REFRESH_KEY = "refresh"


class RefreshButton(AccountEntity, ButtonEntity):
    """Refresh the repositories, their counters and GitHub Actions now, without waiting for the update interval.

    The daily coordinator (manifests and installations analytics) is left alone: its data changes once a day.

    Attributes:
        _attr_translation_key (str): The translation key.

    """

    _attr_translation_key = REFRESH_KEY

    @property
    @override
    def available(self) -> bool:
        """Tell whether the button can be pressed: always, also when the data is too old, when a refresh helps most.

        Returns:
            bool: ``True``.

        """
        return True

    @override
    async def async_press(self) -> None:
        """Run the main refresh now; it moves the next scheduled refresh to one interval from now."""
        await self.coordinator.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: GitHubRepositoriesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the refresh button to the account device.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.
        async_add_entities (AddConfigEntryEntitiesCallback): Adds the entities.

    """
    main = entry.runtime_data.main
    if main.snapshot is not None:
        async_add_entities([RefreshButton(main, REFRESH_KEY)])
