"""Registration of the Lovelace card shipped with the integration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.loader import async_get_integration

from .const import CARD_FILE, DEV_VERSION, DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

FRONTEND_PATH = Path(__file__).parent / "frontend"


async def async_register_card(hass: HomeAssistant) -> str:
    """Serve the ``frontend`` folder and load the card on every dashboard.

    The folder is served under a URL that carries the version of the integration, so every module the card
    imports is fetched again after an update, and can be cached for good in between. A development copy
    (version ``0.0.0``) is served without cache headers, so an edit shows after a reload.

    Args:
        hass (HomeAssistant): Home Assistant.

    Returns:
        str: The URL of the card's entry module.

    """
    integration = await async_get_integration(hass, DOMAIN)
    version = str(integration.version or DEV_VERSION)
    base_url = f"/{DOMAIN}/{version}"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(base_url, str(FRONTEND_PATH), cache_headers=version != DEV_VERSION)]
    )
    url = f"{base_url}/{CARD_FILE}"
    add_extra_js_url(hass, url)
    return url
