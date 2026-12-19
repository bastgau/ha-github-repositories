"""Exceptions raised by the GitHub client.

No exception of a library (aiohttp, json) leaves the package: every failure is one of these.
"""


class GitHubClientError(Exception):
    """Base of every exception the client raises."""


class GitHubConnectionError(GitHubClientError):
    """The service could not be reached: network failure, timeout or 5xx answer."""


class GitHubAuthenticationError(GitHubClientError):
    """GitHub answered 401: the token is invalid, expired or revoked."""


class GitHubPermissionError(GitHubClientError):
    """GitHub answered 403 for a reason other than a rate limit."""


class GitHubNotFoundError(GitHubClientError):
    """GitHub answered 404."""


class GitHubRateLimitError(GitHubClientError):
    """A primary or secondary rate limit was hit.

    Attributes:
        retry_after (float): Seconds to wait before the next attempt, always set.

    """

    def __init__(self, message: str, retry_after: float) -> None:
        """Store the delay to wait before the next attempt.

        Args:
            message (str): Description of the limit that was hit.
            retry_after (float): Seconds to wait before the next attempt.

        """
        super().__init__(message)
        self.retry_after = retry_after


class GitHubResponseError(GitHubClientError):
    """The answer was not of the expected shape, or carried a GraphQL error without a usable path."""


class AnalyticsError(GitHubClientError):
    """The Home Assistant analytics file could not be downloaded or parsed."""
