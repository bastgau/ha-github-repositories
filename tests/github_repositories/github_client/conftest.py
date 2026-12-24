"""Fixtures of the GitHub client tests: a local aiohttp server playing GitHub."""

from collections.abc import AsyncIterator, Awaitable, Callable
import contextlib
import re
from typing import Any

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from custom_components.github_repositories.github_client import AnalyticsClient, GitHubClient
import pytest

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class FakeGitHub:
    """Route table of the fake server, with the requests it received.

    Attributes:
        routes (dict[tuple[str, str], Handler]): Handler per method and path.
        requests (list[tuple[web.Request, Any]]): Every request received, with its JSON body.

    """

    def __init__(self) -> None:
        """Start with no route and no request."""
        self.routes: dict[tuple[str, str], Handler] = {}
        self.requests: list[tuple[web.Request, Any]] = []

    def add(self, method: str, path: str, handler: Handler) -> None:
        """Register a handler for one method and path.

        Args:
            method (str): The HTTP method.
            path (str): The path.
            handler (Handler): The handler.

        """
        self.routes[(method, path)] = handler

    def json(
        self, method: str, path: str, *bodies: Any, status: int = 200, headers: dict[str, str] | None = None
    ) -> None:
        """Answer the given JSON bodies in turn (the last one repeats).

        Args:
            method (str): The HTTP method.
            path (str): The path.
            *bodies (Any): The JSON bodies to answer.
            status (int): The HTTP status.
            headers (dict[str, str] | None): Extra response headers.

        """
        queue = list(bodies)

        async def handler(request: web.Request) -> web.StreamResponse:
            body = queue.pop(0) if len(queue) > 1 else queue[0]
            return web.json_response(body, status=status, headers=headers)

        self.add(method, path, handler)

    async def dispatch(self, request: web.Request) -> web.StreamResponse:
        """Route a request and record it.

        Args:
            request (web.Request): The request.

        Returns:
            web.StreamResponse: The answer of the matching handler, or a 404.

        """
        body = await request.json() if request.can_read_body else None
        self.requests.append((request, body))
        handler = None
        if isinstance(body, dict) and (operation := re.match(r"\s*query\s+(\w+)", str(body.get("query", "")))):
            # A GraphQL operation can have its own route: "/graphql#<OperationName>".
            handler = self.routes.get((request.method, f"{request.path}#{operation.group(1)}"))
        handler = handler or self.routes.get((request.method, request.path))
        if handler is None:
            return web.json_response({"message": "Not Found"}, status=404)
        return await handler(request)


@pytest.fixture(autouse=True)
def allow_local_sockets(request: pytest.FixtureRequest) -> None:
    """Allow sockets when pytest-socket is installed (a local run with Home Assistant's test plugin).

    Args:
        request (pytest.FixtureRequest): The pytest request.

    """
    with contextlib.suppress(pytest.FixtureLookupError):
        request.getfixturevalue("socket_enabled")


@pytest.fixture(name="fake")
def fake_fixture() -> FakeGitHub:
    """Return a fake GitHub answering the public profile of ``octocat`` (5 public gists) and no releases.

    Returns:
        FakeGitHub: The fake.

    """
    fake = FakeGitHub()
    fake.json("GET", "/users/octocat", {"login": "octocat", "public_gists": 5})
    fake.json("POST", "/graphql#Releases", {"data": {"nodes": []}})
    return fake


@pytest.fixture(name="server")
async def server_fixture(fake: FakeGitHub) -> AsyncIterator[TestServer]:
    """Serve the fake GitHub on localhost.

    Args:
        fake (FakeGitHub): The fake GitHub.

    Yields:
        TestServer: The running server.

    """
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", fake.dispatch)
    test_server = TestServer(app)
    await test_server.start_server()
    yield test_server
    await test_server.close()


@pytest.fixture(name="session")
async def session_fixture() -> AsyncIterator[ClientSession]:
    """Open an aiohttp session.

    Yields:
        ClientSession: The session.

    """
    async with ClientSession() as client_session:
        yield client_session


@pytest.fixture(name="client")
def client_fixture(server: TestServer, session: ClientSession) -> GitHubClient:
    """Return a client pointed at the fake GitHub.

    Args:
        server (TestServer): The fake server.
        session (ClientSession): The aiohttp session.

    Returns:
        GitHubClient: The client.

    """
    return GitHubClient(session, "token", api_url=str(server.make_url("")))


@pytest.fixture(name="analytics")
def analytics_fixture(server: TestServer, session: ClientSession) -> AnalyticsClient:
    """Return an analytics client pointed at the fake server.

    Args:
        server (TestServer): The fake server.
        session (ClientSession): The aiohttp session.

    Returns:
        AnalyticsClient: The client.

    """
    return AnalyticsClient(session, url=str(server.make_url("/custom_integrations.json")))
