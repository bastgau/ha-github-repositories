"""Disposable caches of the integration: the snapshots and the analytics file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, override

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOGGER, SAVE_DELAY, STORAGE_VERSION
from .github_client import Installations
from .github_client.models import parse_datetime
from .snapshot import (
    DailySnapshot,
    MainSnapshot,
    daily_snapshot_from_json,
    daily_snapshot_to_json,
    main_snapshot_from_json,
    main_snapshot_to_json,
)

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import HomeAssistant


class _CacheStore(Store[dict[str, Any]]):
    """A Store whose format change costs one refresh instead of a migration."""

    @override
    async def _async_migrate_func(  # type: ignore[override]
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        """Drop data written in another format.

        Args:
            old_major_version (int): Major version of the stored data.
            old_minor_version (int): Minor version of the stored data.
            old_data (dict[str, Any]): The stored data.

        Returns:
            dict[str, Any]: An empty payload.

        """
        return {}


async def _async_load(store: Store[dict[str, Any]]) -> dict[str, Any] | None:
    """Load a Store, treating any failure as an empty cache.

    Args:
        store (Store[dict[str, Any]]): The Store.

    Returns:
        dict[str, Any] | None: The payload, or ``None``.

    """
    try:
        return await store.async_load()
    except (HomeAssistantError, ValueError):  # a cache that cannot be read is no cache
        LOGGER.debug("Ignoring unreadable cache %s", store.key, exc_info=True)
        return None


class CacheStore:
    """The per-entry Store of the main and daily snapshots (key ``github_repositories.<entry_id>``).

    Attributes:
        _store (Store[dict[str, Any]]): The underlying Store.
        _main (MainSnapshot | None): The main snapshot to write.
        _daily (DailySnapshot | None): The daily snapshot to write.

    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the Store.

        Args:
            hass (HomeAssistant): Home Assistant.
            entry_id (str): The config entry id.

        """
        self._store: Store[dict[str, Any]] = _CacheStore(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}", atomic_writes=True
        )
        self._main: MainSnapshot | None = None
        self._daily: DailySnapshot | None = None

    async def async_load(self) -> tuple[MainSnapshot | None, DailySnapshot | None]:
        """Load the snapshots; a missing or unreadable part is ``None``.

        Returns:
            tuple[MainSnapshot | None, DailySnapshot | None]: The main and daily snapshots.

        """
        data = await _async_load(self._store) or {}
        main: MainSnapshot | None = None
        daily: DailySnapshot | None = None
        try:
            if data.get("main"):
                main = main_snapshot_from_json(data["main"])
        except (KeyError, TypeError, ValueError):
            LOGGER.debug("Ignoring unreadable main cache", exc_info=True)
        try:
            if data.get("daily"):
                daily = daily_snapshot_from_json(data["daily"])
        except (KeyError, TypeError, ValueError):
            LOGGER.debug("Ignoring unreadable daily cache", exc_info=True)
        self._main, self._daily = main, daily
        return main, daily

    def _payload(self) -> dict[str, Any]:
        """Build the payload to write.

        Returns:
            dict[str, Any]: The JSON payload.

        """
        return {
            "main": main_snapshot_to_json(self._main) if self._main else None,
            "daily": daily_snapshot_to_json(self._daily) if self._daily else None,
        }

    @callback
    def async_schedule_save(self, main: MainSnapshot | None, daily: DailySnapshot | None) -> None:
        """Schedule a debounced write of the snapshots.

        Args:
            main (MainSnapshot | None): The main snapshot.
            daily (DailySnapshot | None): The daily snapshot.

        """
        self._main, self._daily = main, daily
        self._store.async_delay_save(self._payload, SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the snapshots now (called when the entry unloads)."""
        if self._main is not None or self._daily is not None:
            await self._store.async_save(self._payload())

    async def async_remove(self) -> None:
        """Delete the Store file."""
        await self._store.async_remove()


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalyticsCache:
    """The cached analytics file.

    Attributes:
        fetched_at (datetime): When it was last downloaded or confirmed unchanged (304).
        integrations (dict[str, Installations]): Its content.
        etag (str | None): Its ETag, sent as ``If-None-Match`` by the next download.

    """

    fetched_at: datetime
    integrations: dict[str, Installations]
    etag: str | None


class AnalyticsStore:
    """The whole analytics file, key ``github_repositories.<entry_id>.analytics``.

    Attributes:
        _store (Store[dict[str, Any]]): The underlying Store.

    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the Store.

        Args:
            hass (HomeAssistant): Home Assistant.
            entry_id (str): The config entry id.

        """
        self._store: Store[dict[str, Any]] = _CacheStore(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.analytics", atomic_writes=True
        )

    async def async_load(self) -> AnalyticsCache | None:
        """Load the cached analytics file.

        Returns:
            AnalyticsCache | None: The cached copy, or ``None``.

        """
        data = await _async_load(self._store)
        if not data:
            return None
        try:
            return AnalyticsCache(
                fetched_at=parse_datetime(data["fetched_at"]),
                integrations={domain: Installations.from_dict(value) for domain, value in data["integrations"].items()},
                etag=data.get("etag"),
            )
        except (KeyError, TypeError, ValueError):
            LOGGER.debug("Ignoring unreadable analytics cache", exc_info=True)
            return None

    async def async_save(self, cache: AnalyticsCache) -> None:
        """Save the analytics file.

        Args:
            cache (AnalyticsCache): The copy to save.

        """
        await self._store.async_save(
            {
                "fetched_at": cache.fetched_at.isoformat(),
                "etag": cache.etag,
                "integrations": {domain: value.to_dict() for domain, value in cache.integrations.items()},
            }
        )

    async def async_remove(self) -> None:
        """Delete the Store file."""
        await self._store.async_remove()
