"""The GitHub Repositories integration: the repositories of a GitHub account, public and private."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import card, lifecycle
from .const import DOMAIN, MANUFACTURER
from .coordinator import (
    DailyCoordinator,
    GitHubRepositoriesConfigEntry,
    MainCoordinator,
    RuntimeData,
    followed_repositories,
)
from .github_client import AnalyticsClient, GitHubClient
from .storage import AnalyticsStore, CacheStore

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

# The integration is set up from the UI only (hassfest requires the schema because of async_setup).
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]  # pylint: disable=invalid-name


@callback
def _async_on_main_update(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Save the cache, re-arm the stale timer and sync devices, issues and registries after a main update.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    runtime = entry.runtime_data
    runtime.store.async_schedule_save(runtime.main.data, runtime.daily.data)
    runtime.main.async_arm_stale_timer()
    lifecycle.async_sync_repository_devices(hass, entry)
    lifecycle.async_sync_issues(hass, entry)
    lifecycle.async_sync_registries(hass, entry)


@callback
def _async_on_daily_update(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Save the cache, re-arm the stale timer and sync the registries after a daily update.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    runtime = entry.runtime_data
    runtime.store.async_schedule_save(runtime.main.data, runtime.daily.data)
    runtime.daily.async_arm_stale_timer()
    lifecycle.async_sync_registries(hass, entry)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Serve the Lovelace card, once for every config entry.

    Args:
        hass (HomeAssistant): Home Assistant.
        _config (ConfigType): The YAML configuration, unused: the integration is set up from the UI.

    Returns:
        bool: ``True``.

    """
    await card.async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Set up a GitHub account from its cache, refreshing only what the cache does not cover.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    session = async_get_clientsession(hass)
    client = GitHubClient(session, entry.data[CONF_ACCESS_TOKEN])
    store = CacheStore(hass, entry.entry_id)
    main_snapshot, daily_snapshot = await store.async_load()

    main = MainCoordinator(hass, entry, client, store)
    await main.async_restore(main_snapshot)

    viewer = main.data.viewer
    account = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, viewer.node_id)},
        name=viewer.login,
        manufacturer=MANUFACTURER,
        model="Account",
        entry_type=dr.DeviceEntryType.SERVICE,
        configuration_url=viewer.url,
    )

    daily = DailyCoordinator(hass, entry, client, AnalyticsClient(session), store)
    daily_needs_refresh = await daily.async_restore(daily_snapshot)

    entry.runtime_data = RuntimeData(client=client, main=main, daily=daily, store=store, account_device_id=account.id)

    # Permanent listeners: they keep both timers running even when every entity is disabled.
    entry.async_on_unload(main.async_add_listener(lambda: _async_on_main_update(hass, entry)))
    entry.async_on_unload(daily.async_add_listener(lambda: _async_on_daily_update(hass, entry)))
    main.async_arm_stale_timer()
    daily.async_arm_stale_timer()
    store.async_schedule_save(main.data, daily.data)

    lifecycle.async_sync_repository_devices(hass, entry)
    lifecycle.async_sync_issues(hass, entry)
    lifecycle.async_sync_registries(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if daily_needs_refresh:
        entry.async_create_background_task(hass, daily.async_refresh(), f"{DOMAIN} daily refresh")


async def async_unload_entry(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Unload the platforms and write the cache.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.store.async_flush()


async def async_remove_entry(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Delete the caches of a removed entry.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    await CacheStore(hass, entry.entry_id).async_remove()
    await AnalyticsStore(hass, entry.entry_id).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant,  # noqa: ARG001
    entry: GitHubRepositoriesConfigEntry,
    device: dr.DeviceEntry,
) -> bool:
    """Allow deleting a leftover device of a repository that is no longer followed.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.
        device (dr.DeviceEntry): The device.

    Returns:
        bool: ``True`` only for a repository device that is not followed; followed repositories are unticked in
        the reconfigure flow.

    """
    runtime: RuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None or device.id == runtime.account_device_id:
        # Not loaded (Home Assistant asks anyway): the account device cannot be told apart, refuse.
        return False
    followed = set(followed_repositories(entry))
    return not any(domain == DOMAIN and identifier in followed for domain, identifier in device.identifiers)
