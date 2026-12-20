"""Client of the Home Assistant analytics file of custom integrations."""

from __future__ import annotations

import json
from typing import Any

import aiohttp

from .exceptions import AnalyticsError
from .models import Conditional, Installations

DEFAULT_ANALYTICS_URL = "https://analytics.home-assistant.io/custom_integrations.json"
HTTP_OK = 200
HTTP_NOT_MODIFIED = 304


def _parse_entry(value: Any) -> Installations | None:
    """Read one entry of the analytics file.

    Args:
        value (Any): The value of one integration domain.

    Returns:
        Installations | None: The installations, or ``None`` when the entry is not of the expected shape.

    """
    if not isinstance(value, dict):
        return None
    total = value.get("total")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    versions = value.get("versions") or {}  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(total, int) or isinstance(total, bool) or not isinstance(versions, dict):
        return None
    return Installations(
        total=total,
        versions={
            str(version): count  # pyright: ignore[reportUnknownArgumentType]
            for version, count in versions.items()  # pyright: ignore[reportUnknownVariableType]
            if isinstance(count, int) and not isinstance(count, bool)
        },
    )


class AnalyticsClient:  # pylint: disable=too-few-public-methods
    """Download ``custom_integrations.json`` (integration domain -> total and count per version).

    Attributes:
        _session (aiohttp.ClientSession): The shared aiohttp session.
        _url (str): The URL of the analytics file.
        _timeout (aiohttp.ClientTimeout): The timeout of the download.

    """

    def __init__(
        self, session: aiohttp.ClientSession, *, url: str = DEFAULT_ANALYTICS_URL, timeout: float = 60.0
    ) -> None:
        """Create the client.

        Args:
            session (aiohttp.ClientSession): The shared aiohttp session; never created nor closed by the client.
            url (str): The URL of the analytics file (tests point it at a local server).
            timeout (float): Total timeout of the download, in seconds.

        """
        self._session = session
        self._url = url
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def async_get_installations(self, *, etag: str | None = None) -> Conditional[dict[str, Installations]]:
        """Download and parse the whole analytics file, conditionally when an ETag is given.

        Entries that are not of the expected shape are skipped. The server sends a weak ETag and answers 304 to
        ``If-None-Match`` (checked in December 2026), so an unchanged file is not downloaded again.

        Args:
            etag (str | None): The ETag of the cached copy, sent as ``If-None-Match``; ``None`` downloads the file.

        Returns:
            Conditional[dict[str, Installations]]: The installations per integration domain and the new ETag, or
            ``value=None`` and ``modified=False`` when the server answered 304.

        Raises:
            AnalyticsError: When the download fails or the body is not a JSON object.

        """
        headers = {"If-None-Match": etag} if etag else None
        try:
            async with self._session.get(self._url, timeout=self._timeout, headers=headers) as response:
                response_etag = response.headers.get("ETag")
                if response.status == HTTP_NOT_MODIFIED:
                    return Conditional(value=None, etag=response_etag or etag, modified=False)
                if response.status != HTTP_OK:
                    msg = f"Analytics server answered {response.status}"
                    raise AnalyticsError(msg)
                text = await response.text()
        except TimeoutError as err:
            msg = "Timeout downloading the analytics file"
            raise AnalyticsError(msg) from err
        except aiohttp.ClientError as err:
            msg = f"Error downloading the analytics file: {err}"
            raise AnalyticsError(msg) from err
        except UnicodeDecodeError as err:
            msg = "Analytics file is not valid text"
            raise AnalyticsError(msg) from err
        try:
            body = json.loads(text)
        except ValueError as err:
            msg = "Analytics file is not JSON"
            raise AnalyticsError(msg) from err
        if not isinstance(body, dict):
            msg = "Analytics file is not a JSON object"
            raise AnalyticsError(msg)
        result: dict[str, Installations] = {}
        for domain, value in body.items():  # pyright: ignore[reportUnknownVariableType]
            if (installations := _parse_entry(value)) is not None:
                result[str(domain)] = installations  # pyright: ignore[reportUnknownArgumentType]
        return Conditional(value=result, etag=response_etag, modified=True)
