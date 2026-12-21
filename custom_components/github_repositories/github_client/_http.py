"""Request helper of the GitHub client: headers, timeout, concurrency, status and rate-limit mapping."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import time
from typing import TYPE_CHECKING, Any

import aiohttp

from .exceptions import (
    GitHubAuthenticationError,
    GitHubConnectionError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubResponseError,
)
from .models import RateLimit

if TYPE_CHECKING:
    from collections.abc import Mapping

API_VERSION = "2026-03-10"
MAX_CONCURRENT_REQUESTS = 4
DEFAULT_RETRY_AFTER = 60.0

HTTP_NOT_MODIFIED = 304
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500


@dataclass(frozen=True, slots=True, kw_only=True)
class HttpResponse:
    """A successful (2xx or 304) GitHub answer.

    Attributes:
        status (int): The HTTP status.
        body (Any): The parsed JSON body; ``None`` for a 304.
        etag (str | None): The ``ETag`` header, if any.
        next_url (str | None): The ``next`` link of the ``Link`` header, if any.
        headers (Mapping[str, str]): The response headers.

    """

    status: int
    body: Any
    etag: str | None
    next_url: str | None
    headers: Mapping[str, str]


def _int_header(headers: Mapping[str, str], name: str) -> int | None:
    """Read an integer header.

    Args:
        headers (Mapping[str, str]): The response headers.
        name (str): The header name.

    Returns:
        int | None: The value, or ``None`` when absent or not an integer.

    """
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def retry_after_from_headers(headers: Mapping[str, str]) -> float:
    """Compute the delay before the next attempt after a rate limit.

    ``retry-after`` seconds if present, else ``x-ratelimit-reset`` minus now, else 60 seconds.

    Args:
        headers (Mapping[str, str]): The response headers.

    Returns:
        float: Seconds to wait, at least 1.

    """
    retry_after = _int_header(headers, "retry-after")
    if retry_after is not None:
        return float(max(retry_after, 1))
    reset = _int_header(headers, "x-ratelimit-reset")
    if reset is not None:
        return float(max(reset - time.time(), 1.0))
    return DEFAULT_RETRY_AFTER


def rate_limit_exhausted(headers: Mapping[str, str]) -> bool:
    """Tell whether the primary rate limit of the answer's resource is exhausted.

    Args:
        headers (Mapping[str, str]): The response headers.

    Returns:
        bool: ``True`` when ``x-ratelimit-remaining`` is ``0``.

    """
    return _int_header(headers, "x-ratelimit-remaining") == 0


class GitHubHttp:  # pylint: disable=too-few-public-methods
    """Send requests to GitHub and map the answers to the client's results and exceptions.

    Attributes:
        api_url (str): The base URL of the GitHub API, without a trailing slash.
        rate_limits (dict[str, RateLimit]): The last rate-limit state seen per resource.
        _session (aiohttp.ClientSession): The shared aiohttp session.
        _token (str): The personal access token.
        _timeout (aiohttp.ClientTimeout): The timeout of each request.
        _semaphore (asyncio.Semaphore): Bounds the requests in flight.

    """

    def __init__(self, session: aiohttp.ClientSession, token: str, api_url: str, timeout: float) -> None:
        """Keep the transport settings.

        Args:
            session (aiohttp.ClientSession): The shared aiohttp session; never created nor closed here.
            token (str): The personal access token.
            api_url (str): The base URL of the GitHub API.
            timeout (float): Total timeout of each request, in seconds.

        """
        self._session = session
        self._token = token
        self.api_url = api_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        self.rate_limits: dict[str, RateLimit] = {}

    def _record_rate_limit(self, headers: Mapping[str, str]) -> None:
        """Remember the rate-limit headers of an answer, per resource.

        Args:
            headers (Mapping[str, str]): The response headers.

        """
        resource = headers.get("x-ratelimit-resource")
        limit = _int_header(headers, "x-ratelimit-limit")
        remaining = _int_header(headers, "x-ratelimit-remaining")
        used = _int_header(headers, "x-ratelimit-used")
        reset = _int_header(headers, "x-ratelimit-reset")
        if resource is None or limit is None or remaining is None or used is None or reset is None:
            return
        self.rate_limits[resource] = RateLimit(
            limit=limit, remaining=remaining, used=used, reset_at=datetime.fromtimestamp(reset, UTC)
        )

    async def request(  # pylint: disable=too-many-locals
        self,
        method: str,
        path_or_url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        etag: str | None = None,
    ) -> HttpResponse:
        """Send one request to GitHub.

        Args:
            method (str): The HTTP method.
            path_or_url (str): A path relative to the API URL, or an absolute URL (pagination links).
            params (Mapping[str, str] | None): Query parameters.
            json_body (Any): The JSON body, if any.
            etag (str | None): An ``ETag`` to send as ``If-None-Match``.

        Returns:
            HttpResponse: The answer, for a 2xx or a 304.

        Raises:
            GitHubConnectionError: On a network error or a timeout.
            GitHubResponseError: On a body that is not JSON.

        """
        url = path_or_url if path_or_url.startswith(("http://", "https://")) else f"{self.api_url}{path_or_url}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }
        if path_or_url == "/graphql":
            headers["X-Github-Next-Global-ID"] = "1"
        if etag is not None:
            headers["If-None-Match"] = etag
        try:
            async with (
                self._semaphore,
                self._session.request(
                    method, url, params=params, json=json_body, headers=headers, timeout=self._timeout
                ) as response,
            ):
                response_headers: Mapping[str, str] = response.headers
                self._record_rate_limit(response_headers)
                text = await response.text()
                status = response.status
                next_link = response.links.get("next")
                next_url = str(next_link["url"]) if next_link is not None and "url" in next_link else None
        except TimeoutError as err:
            msg = f"Timeout calling {url}"
            raise GitHubConnectionError(msg) from err
        except aiohttp.ClientError as err:
            msg = f"Error calling {url}: {err}"
            raise GitHubConnectionError(msg) from err
        except UnicodeDecodeError as err:
            msg = f"Undecodable answer from {url}"
            raise GitHubResponseError(msg) from err

        etag_value = response_headers.get("etag")
        if status == HTTP_NOT_MODIFIED:
            return HttpResponse(
                status=status, body=None, etag=etag_value or etag, next_url=None, headers=response_headers
            )
        raise_for_status(status, response_headers, text)
        try:
            body = json.loads(text)
        except ValueError as err:
            msg = f"Answer of {url} is not JSON"
            raise GitHubResponseError(msg) from err
        return HttpResponse(status=status, body=body, etag=etag_value, next_url=next_url, headers=response_headers)


def raise_for_status(status: int, headers: Mapping[str, str], text: str) -> None:
    """Raise the client exception matching a non-successful status.

    Args:
        status (int): The HTTP status.
        headers (Mapping[str, str]): The response headers.
        text (str): The response body.

    Raises:
        GitHubAuthenticationError: On a 401.
        GitHubRateLimitError: On a rate-limited 403 or a 429.
        GitHubPermissionError: On another 403.
        GitHubNotFoundError: On a 404.
        GitHubConnectionError: On a 5xx.
        GitHubResponseError: On any other status that is not 2xx.

    """
    if 200 <= status < 300:
        return
    if status == HTTP_UNAUTHORIZED:
        msg = "GitHub rejected the token (401)"
        raise GitHubAuthenticationError(msg)
    if status in {HTTP_FORBIDDEN, HTTP_TOO_MANY_REQUESTS}:
        if (
            status == HTTP_TOO_MANY_REQUESTS
            or "retry-after" in headers
            or rate_limit_exhausted(headers)
            or "rate limit" in text.lower()
        ):
            msg = f"GitHub rate limit hit ({status})"
            raise GitHubRateLimitError(msg, retry_after_from_headers(headers))
        msg = "GitHub denied the request (403)"
        raise GitHubPermissionError(msg)
    if status == HTTP_NOT_FOUND:
        msg = "GitHub answered 404"
        raise GitHubNotFoundError(msg)
    if status >= HTTP_SERVER_ERROR:
        msg = f"GitHub answered {status}"
        raise GitHubConnectionError(msg)
    msg = f"Unexpected status {status}"
    raise GitHubResponseError(msg)
