"""Tests of the Lovelace card: its registration and its agreement with the sensors."""

from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.github_repositories import async_setup, frontend_card
from custom_components.github_repositories.const import CARD_FILE, DOMAIN
from custom_components.github_repositories.sensor import ACCOUNT_SENSORS, REPOSITORY_SENSORS

from homeassistant.core import HomeAssistant

FRONTEND = Path(frontend_card.__file__).parent / "frontend"


def fake_hass() -> MagicMock:
    """Return a Home Assistant whose HTTP server records the static paths."""
    hass = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    return hass


async def test_card_is_served_and_loaded() -> None:
    """The frontend folder is served under the version of the integration, and the entry module is loaded."""
    hass = fake_hass()
    with (
        patch.object(frontend_card, "async_get_integration", AsyncMock(return_value=SimpleNamespace(version="1.2.3"))),
        patch.object(frontend_card, "add_extra_js_url") as add_extra_js_url,
    ):
        url = await frontend_card.async_register_card(hass)

    assert url == f"/{DOMAIN}/1.2.3/{CARD_FILE}"
    add_extra_js_url.assert_called_once_with(hass, url)
    (config,) = hass.http.async_register_static_paths.call_args.args[0]
    assert config.url_path == f"/{DOMAIN}/1.2.3"
    assert config.path == str(FRONTEND)
    assert config.cache_headers is True
    assert (FRONTEND / CARD_FILE).is_file()


async def test_development_copy_is_not_cached() -> None:
    """An unreleased copy (version 0.0.0) is served without cache headers."""
    hass = fake_hass()
    with (
        patch.object(frontend_card, "async_get_integration", AsyncMock(return_value=SimpleNamespace(version=None))),
        patch.object(frontend_card, "add_extra_js_url"),
    ):
        url = await frontend_card.async_register_card(hass)

    assert url == f"/{DOMAIN}/0.0.0/{CARD_FILE}"
    (config,) = hass.http.async_register_static_paths.call_args.args[0]
    assert config.cache_headers is False


async def test_async_setup_registers_the_card(hass: HomeAssistant, mock_card: MagicMock) -> None:
    """The card is registered once, in the setup of the integration."""
    assert await async_setup(hass, {})
    mock_card.assert_awaited_once_with(hass)


def test_card_reads_the_sensors_of_the_integration() -> None:
    """Every sensor the card shows is a translation key of the integration (the card's mapping cannot drift)."""
    source = (FRONTEND / "discovery.js").read_text(encoding="utf-8")
    block = re.search(r"export const ENTITY_KEYS = \{(.*?)\};", source, re.DOTALL)
    assert block is not None
    mapped = set(re.findall(r"^\s+(\w+):", block.group(1), re.MULTILINE))

    keys = {description.translation_key for description in (*ACCOUNT_SENSORS, *REPOSITORY_SENSORS)}
    # The installations sensors have no description: one class, one translation key.
    keys.add("installations")
    assert mapped <= keys
    # Counters, latest items and account sensors: the card shows them all.
    assert keys - mapped == {"repository_type", "archive_status", "visibility"}
