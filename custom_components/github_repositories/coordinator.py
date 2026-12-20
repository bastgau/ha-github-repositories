"""Coordinators of the GitHub Repositories integration: the main one and the daily one."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    ACTIONS_ERROR_CONNECTION,
    ACTIONS_ERROR_NOT_FOUND,
    ACTIONS_ERROR_PERMISSION,
    ACTIONS_ERROR_RESPONSE,
    ANALYTICS_MAX_CACHE_AGE,
    CONF_BRANCHES,
    CONF_FOLLOW_NEW,
    CONF_HIDDEN_WORKFLOW_FILES,
    CONF_HIDDEN_WORKFLOWS,
    CONF_IGNORED_LABELS,
    CONF_REPOSITORIES,
    CONF_REPOSITORY_BRANCHES,
    CONF_SEEN_REPOSITORIES,
    CONF_SHOWN_WORKFLOWS,
    CONF_UPDATE_INTERVAL,
    DAILY_INTERVAL,
    DAILY_MAX_AGE,
    DEFAULT_IGNORED_LABELS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    LOGGER,
    MAIN_MAX_AGE,
)
from .github_client import (
    AnalyticsClient,
    AnalyticsError,
    GitHubAuthenticationError,
    GitHubClient,
    GitHubClientError,
    GitHubConnectionError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    Installations,
    IntegrationDomains,
    Repository,
    Unreachable,
    UnreachableReason,
    WorkflowRun,
)
from .snapshot import ActionsState, DailySnapshot, MainSnapshot, RepositoryState
from .storage import AnalyticsCache, AnalyticsStore, CacheStore

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from .github_client import Workflow

type GitHubRepositoriesConfigEntry = ConfigEntry[RuntimeData]


@dataclass
class RuntimeData:
    """What a loaded entry keeps in ``entry.runtime_data``.

    Attributes:
        client (GitHubClient): The GitHub client.
        main (MainCoordinator): The main coordinator.
        daily (DailyCoordinator): The daily coordinator.
        store (CacheStore): The cache of the snapshots.
        account_device_id (str): Device registry id of the account device.

    """

    client: GitHubClient
    main: MainCoordinator
    daily: DailyCoordinator
    store: CacheStore
    account_device_id: str


def followed_repositories(entry: ConfigEntry[Any]) -> list[str]:
    """Return the node ids of the followed repositories.

    Args:
        entry (ConfigEntry[Any]): The config entry.

    Returns:
        list[str]: The followed node ids, in the stored order.

    """
    return list(entry.data.get(CONF_REPOSITORIES, []))


def _ids(values: Iterable[Any]) -> set[int]:
    """Return the workflow ids of an option list (stored as strings).

    Args:
        values (Iterable[Any]): The stored ids.

    Returns:
        set[int]: The ids.

    """
    return {int(value) for value in values if str(value).isdigit()}


def ignored_labels(entry: ConfigEntry[Any]) -> tuple[str, ...]:
    """Return the labels of the issues and pull requests that never make a repository need attention.

    Args:
        entry (ConfigEntry[Any]): The config entry.

    Returns:
        tuple[str, ...]: The labels; ``no-attention`` until the option is set.

    """
    return tuple(entry.options.get(CONF_IGNORED_LABELS, DEFAULT_IGNORED_LABELS))


def hidden_workflows(entry: ConfigEntry[Any], node_id: str, workflows: Iterable[Workflow] = ()) -> set[int]:
    """Return the ids of the hidden workflows of a repository.

    A workflow is hidden when it is hidden for the repository, or when its file is hidden everywhere and the
    repository did not show it again.

    Args:
        entry (ConfigEntry[Any]): The config entry.
        node_id (str): The repository node id.
        workflows (Iterable[Workflow]): The workflows of the repository, to match the files hidden everywhere.

    Returns:
        set[int]: The hidden workflow ids.

    """
    own: dict[str, list[str]] = entry.options.get(CONF_HIDDEN_WORKFLOWS, {})
    files = set(entry.options.get(CONF_HIDDEN_WORKFLOW_FILES, []))
    shown_again: dict[str, list[str]] = entry.options.get(CONF_SHOWN_WORKFLOWS, {})
    shown = _ids(shown_again.get(node_id, []))
    everywhere = {workflow.id for workflow in workflows if workflow.path in files and workflow.id not in shown}
    return _ids(own.get(node_id, [])) | everywhere


def watched_branches(entry: ConfigEntry[Any], node_id: str) -> tuple[str, ...]:
    """Return the branch patterns watched for the GitHub Actions of a repository.

    Args:
        entry (ConfigEntry[Any]): The config entry.
        node_id (str): The repository node id.

    Returns:
        tuple[str, ...]: The repository's own list when set, else the global one; empty for the default branch.

    """
    own: dict[str, list[str]] = entry.options.get(CONF_REPOSITORY_BRANCHES, {})
    patterns = own.get(node_id) or entry.options.get(CONF_BRANCHES, [])
    return tuple(dict.fromkeys(str(p).strip() for p in patterns if str(p).strip()))


async def _translate_errors[T](call: Callable[[], Awaitable[T]]) -> T:
    """Run a client call and turn its exceptions into Home Assistant's.

    Args:
        call (Callable[[], Awaitable[T]]): The call.

    Returns:
        T: Its result.

    Raises:
        ConfigEntryAuthFailed: On a 401.
        UpdateFailed: On a rate limit, a connection error or an unexpected answer.

    """
    try:
        return await call()
    except GitHubAuthenticationError as err:
        raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="auth_failed") from err
    except GitHubRateLimitError as err:
        raise UpdateFailed(
            translation_domain=DOMAIN, translation_key="rate_limited", retry_after=err.retry_after
        ) from err
    except GitHubConnectionError as err:
        raise UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect") from err
    except GitHubClientError as err:
        raise UpdateFailed(translation_domain=DOMAIN, translation_key="unexpected_response") from err


class _CachedCoordinator[T: (MainSnapshot, DailySnapshot)](DataUpdateCoordinator[T]):
    """A coordinator whose data carries ``fetched_at`` and is shown until a maximum age.

    Attributes:
        config_entry (GitHubRepositoriesConfigEntry): The config entry.
        max_age (timedelta): How long the data is shown after ``fetched_at``.
        _unsub_stale (CALLBACK_TYPE | None): Cancels the timer that fires when the data becomes stale.

    """

    config_entry: GitHubRepositoriesConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GitHubRepositoriesConfigEntry,
        *,
        name: str,
        update_interval: timedelta,
        max_age: timedelta,
    ) -> None:
        """Create the coordinator.

        Args:
            hass (HomeAssistant): Home Assistant.
            entry (GitHubRepositoriesConfigEntry): The config entry.
            name (str): The coordinator name, for the logs.
            update_interval (timedelta): The refresh interval.
            max_age (timedelta): How long the data is shown after ``fetched_at``.

        """
        super().__init__(hass, LOGGER, config_entry=entry, name=name, update_interval=update_interval)
        self.max_age = max_age
        self._unsub_stale: CALLBACK_TYPE | None = None
        entry.async_on_unload(self.async_cancel_stale_timer)

    @property
    def snapshot(self) -> T | None:
        """The data, ``None`` before the first successful refresh or restore.

        Returns:
            T | None: The data.

        """
        return self.data

    def is_fresh(self, now: datetime | None = None) -> bool:
        """Tell whether the data is younger than the maximum age.

        Args:
            now (datetime | None): The current time; ``utcnow()`` when omitted.

        Returns:
            bool: ``True`` when there is data and it is not stale.

        """
        snapshot = self.snapshot
        if snapshot is None:
            return False
        return (now or dt_util.utcnow()) - snapshot.fetched_at < self.max_age

    @callback
    def async_cancel_stale_timer(self) -> None:
        """Cancel the stale timer."""
        if self._unsub_stale is not None:
            self._unsub_stale()
            self._unsub_stale = None

    @callback
    def async_arm_stale_timer(self) -> None:
        """Arm a timer that refreshes the entities when the data becomes stale.

        The coordinator only notifies its listeners on the first failure, so without this timer the entities
        would stay available past the maximum age while the source keeps failing.

        """
        self.async_cancel_stale_timer()
        snapshot = self.snapshot
        if snapshot is None:
            return
        delay = (snapshot.fetched_at + self.max_age - dt_util.utcnow()).total_seconds()
        if delay <= 0:
            return

        @callback
        def _stale(_now: datetime) -> None:
            """Notify the listeners that the data became stale.

            Args:
                _now (datetime): The time the timer fired.

            """
            self._unsub_stale = None
            self.async_update_listeners()

        self._unsub_stale = async_call_later(self.hass, delay, HassJob(_stale, cancel_on_shutdown=True))


class MainCoordinator(_CachedCoordinator[MainSnapshot]):
    """Fetch the account, the followed repositories and their GitHub Actions.

    Attributes:
        client (GitHubClient): The GitHub client.
        configured_interval (timedelta): The interval set in the options.
        _store (CacheStore): The cache of the snapshots.

    """

    def __init__(
        self, hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry, client: GitHubClient, store: CacheStore
    ) -> None:
        """Create the coordinator.

        Args:
            hass (HomeAssistant): Home Assistant.
            entry (GitHubRepositoriesConfigEntry): The config entry.
            client (GitHubClient): The GitHub client.
            store (CacheStore): The cache of the snapshots.

        """
        self.configured_interval = timedelta(minutes=entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL))
        super().__init__(
            hass,
            entry,
            name=f"{DOMAIN} main",
            update_interval=self.configured_interval,
            # Shown until one interval plus MAIN_MAX_AGE: with an interval longer than MAIN_MAX_AGE, a fixed
            # limit would make every entity unavailable between two successful refreshes.
            max_age=self.configured_interval + MAIN_MAX_AGE,
        )
        self.client = client
        self._store = store

    async def async_restore(self, snapshot: MainSnapshot | None) -> None:
        """Serve the cached snapshot at setup when it is fresh, else refresh (falling back to the cache).

        Args:
            snapshot (MainSnapshot | None): The cached snapshot.

        """
        now = dt_util.utcnow()
        followed = set(followed_repositories(self.config_entry))
        if snapshot is not None:
            snapshot = replace(
                snapshot,
                repositories={key: value for key, value in snapshot.repositories.items() if key in followed},
            )
            age = now - snapshot.fetched_at
            if (
                timedelta(0) <= age < self.configured_interval
                and followed <= snapshot.repositories.keys()
                and self._branches_unchanged(snapshot)
            ):
                # The first refresh happens at fetched_at + interval, not now + interval.
                self.update_interval = self.configured_interval - age
                self.async_set_updated_data(snapshot)
                return
        try:
            await self.async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            if snapshot is not None and now - snapshot.fetched_at < self.max_age:
                LOGGER.debug("First refresh failed, serving the cached data")
                self.async_set_updated_data(snapshot)
                return
            raise

    async def _async_update_data(self) -> MainSnapshot:
        """Fetch a new snapshot.

        Returns:
            MainSnapshot: The snapshot.

        """
        self.update_interval = self.configured_interval
        return await _translate_errors(self._async_fetch)

    async def _async_fetch(self) -> MainSnapshot:  # pylint: disable=too-many-locals,too-many-branches
        """Fetch the overview, the new repositories and the Actions.

        Returns:
            MainSnapshot: The snapshot.

        Raises:
            GitHubAuthenticationError: When an Actions call answered 401.
            GitHubRateLimitError: When an Actions call hit a rate limit.
            UpdateFailed: When an Actions call failed unexpectedly.

        """
        entry = self.config_entry
        ids = followed_repositories(entry)
        overview = await self.client.async_get_overview(ids)
        answers: dict[str, Repository | Unreachable] = dict(overview.repositories)

        if entry.data.get(CONF_FOLLOW_NEW):
            ids, new_answers = await self._async_follow_new(ids)
            answers.update(new_answers)

        previous = self.snapshot.repositories if self.snapshot is not None else {}
        states: dict[str, RepositoryState] = {}
        tasks: dict[str, asyncio.Task[ActionsState]] = {}
        for node_id in ids:
            answer = answers.get(node_id) or Unreachable(reason=UnreachableReason.ERROR, message=None)
            prev = previous.get(node_id)
            if isinstance(answer, Repository):
                states[node_id] = RepositoryState(
                    repository=answer, unreachable=None, actions=prev.actions if prev else None, actions_error=None
                )
                if answer.default_branch:
                    tasks[node_id] = asyncio.create_task(
                        self._async_fetch_actions(
                            answer,
                            answer.default_branch,
                            watched_branches(self.config_entry, node_id),
                            prev.actions if prev else None,
                        )
                    )
            else:
                states[node_id] = RepositoryState(
                    repository=prev.repository if prev else None,
                    unreachable=answer,
                    actions=prev.actions if prev else None,
                    actions_error=prev.actions_error if prev else None,
                )

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for result in results:
            if isinstance(result, GitHubAuthenticationError):
                raise GitHubAuthenticationError(str(result)) from result
        for result in results:
            if isinstance(result, GitHubRateLimitError):
                raise GitHubRateLimitError(str(result), result.retry_after) from result
        for node_id, result in zip(tasks, results, strict=True):
            if isinstance(result, ActionsState):
                states[node_id] = replace(states[node_id], actions=result, actions_error=None)
            elif isinstance(result, GitHubClientError):
                states[node_id] = replace(states[node_id], actions_error=_actions_error(node_id, result))
            else:
                raise UpdateFailed(translation_domain=DOMAIN, translation_key="unexpected_response") from result

        return MainSnapshot(fetched_at=dt_util.utcnow(), viewer=overview.viewer, repositories=states)

    async def _async_follow_new(self, ids: list[str]) -> tuple[list[str], dict[str, Repository | Unreachable]]:
        """Add the repositories never seen before when "follow new repositories" is on.

        Args:
            ids (list[str]): The followed node ids.

        Returns:
            tuple[list[str], dict[str, Repository | Unreachable]]: The new followed ids and the answers for the new
            repositories.

        """
        entry = self.config_entry
        seen: list[str] = list(entry.data.get(CONF_SEEN_REPOSITORIES, []))
        known = set(seen)
        listed = await self.client.async_list_repositories()
        new = [repository.node_id for repository in listed if repository.node_id not in known]
        if not new:
            return ids, {}
        LOGGER.debug("Following %s new repositories", len(new))
        extra = await self.client.async_get_overview(new)
        # Rebuilt from the entry as it is now, not as it was before the awaits: a reconfigure submitted
        # meanwhile (a repository unticked) must not be overwritten with the list read at the start.
        current = followed_repositories(entry)
        current_seen: list[str] = list(entry.data.get(CONF_SEEN_REPOSITORIES, []))
        new = [node_id for node_id in new if node_id not in set(current_seen)]
        if not new:
            return current, {}
        ids = [*current, *(node_id for node_id in new if node_id not in current)]
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REPOSITORIES: ids, CONF_SEEN_REPOSITORIES: [*current_seen, *new]}
        )
        runtime: RuntimeData | None = getattr(entry, "runtime_data", None)
        if runtime is not None:
            # The daily coordinator reads the manifests of the new repositories.
            entry.async_create_background_task(
                self.hass, runtime.daily.async_request_refresh(), f"{DOMAIN} daily refresh for new repositories"
            )
        return ids, dict(extra.repositories)

    def _branches_unchanged(self, snapshot: MainSnapshot) -> bool:
        """Tell whether the cached GitHub Actions were read for the branches watched now.

        Args:
            snapshot (MainSnapshot): The cached snapshot.

        Returns:
            bool: ``False`` when the watched branches of a repository changed since (option edited): refresh at once.

        """
        return all(
            state.actions is None or state.actions.branches == watched_branches(self.config_entry, node_id)
            for node_id, state in snapshot.repositories.items()
        )

    async def _async_fetch_actions(  # pylint: disable=too-many-locals
        self, repository: Repository, default_branch: str, branches: tuple[str, ...], prev: ActionsState | None
    ) -> ActionsState:
        """Fetch the GitHub Actions state of one repository with conditional requests.

        Args:
            repository (Repository): The repository, as answered by this refresh.
            default_branch (str): Its default branch, watched when ``branches`` is empty.
            branches (tuple[str, ...]): The watched branch patterns; empty for the default branch.
            prev (ActionsState | None): The previous state, whose ETags are sent; dropped when it was read for other
            branches.

        Returns:
            ActionsState: The new state.

        """
        if prev is not None and prev.branches != branches:
            prev = None
        # One exact branch: filtered by GitHub. Patterns or several branches: every run, filtered by the client.
        if not branches:
            branch, patterns = default_branch, None
        elif len(branches) == 1 and not any(c in branches[0] for c in "*?["):
            branch, patterns = branches[0], None
        else:
            branch, patterns = None, branches
        full_name = repository.name_with_owner
        listed = await self.client.async_list_workflows(full_name, etag=prev.workflows_etag if prev else None)
        workflows = listed.value if listed.modified or prev is None else prev.workflows
        workflows = workflows or ()

        runs = await self.client.async_get_branch_runs(
            full_name, branch, patterns=patterns, etag=prev.runs_etag if prev else None
        )
        if runs.value is not None or prev is None:
            page = dict(runs.value.latest_by_workflow) if runs.value else {}
            truncated = runs.value.truncated if runs.value else False
        else:
            # 304: the previous page part (the runs not fetched by the fallback calls) is still valid.
            page = {key: run for key, run in prev.latest_runs.items() if key not in prev.workflow_run_etags}
            truncated = prev.runs_truncated

        latest: dict[int, WorkflowRun] = dict(page)
        run_etags: dict[int, str] = {}
        if truncated:
            hidden = hidden_workflows(self.config_entry, repository.node_id, workflows)
            for workflow in workflows:
                if workflow.id in hidden or workflow.id in page:
                    continue
                old_etag = prev.workflow_run_etags.get(workflow.id) if prev else None
                answer = await self.client.async_get_latest_workflow_run(
                    full_name, workflow.id, branch, patterns=patterns, etag=old_etag
                )
                run = answer.value if answer.modified else (prev.latest_runs.get(workflow.id) if prev else None)
                if run is not None:
                    latest[workflow.id] = run
                if answer.etag:
                    run_etags[workflow.id] = answer.etag

        return ActionsState(
            workflows=tuple(workflows),
            latest_runs=latest,
            runs_truncated=truncated,
            workflows_etag=listed.etag,
            runs_etag=runs.etag,
            workflow_run_etags=run_etags,
            branches=branches,
        )


def _actions_error(node_id: str, error: GitHubClientError) -> str:
    """Map the failure of a repository's Actions calls to an ``ACTIONS_ERROR_*`` value.

    Args:
        node_id (str): The repository node id, for the log.
        error (GitHubClientError): The failure.

    Returns:
        str: The recorded error.

    """
    if isinstance(error, GitHubPermissionError):
        code = ACTIONS_ERROR_PERMISSION
    elif isinstance(error, GitHubNotFoundError):
        code = ACTIONS_ERROR_NOT_FOUND
    elif isinstance(error, GitHubConnectionError):
        code = ACTIONS_ERROR_CONNECTION
    else:
        code = ACTIONS_ERROR_RESPONSE
    LOGGER.debug("Actions of %s not refreshed: %s", node_id, error)
    return code


class DailyCoordinator(_CachedCoordinator[DailySnapshot]):
    """Fetch the integration domains of the followed repositories and the analytics file, once a day.

    Attributes:
        client (GitHubClient): The GitHub client.
        analytics (AnalyticsClient): The analytics client.
        _store (CacheStore): The cache of the snapshots.
        _analytics_store (AnalyticsStore): The cache of the analytics file.
        _analytics_cache (AnalyticsCache | None): The cached analytics file and its ETag.

    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GitHubRepositoriesConfigEntry,
        client: GitHubClient,
        analytics: AnalyticsClient,
        store: CacheStore,
    ) -> None:
        """Create the coordinator.

        Args:
            hass (HomeAssistant): Home Assistant.
            entry (GitHubRepositoriesConfigEntry): The config entry.
            client (GitHubClient): The GitHub client.
            analytics (AnalyticsClient): The analytics client.
            store (CacheStore): The cache of the snapshots.

        """
        super().__init__(hass, entry, name=f"{DOMAIN} daily", update_interval=DAILY_INTERVAL, max_age=DAILY_MAX_AGE)
        self.client = client
        self.analytics = analytics
        self._store = store
        self._analytics_store = AnalyticsStore(hass, entry.entry_id)
        self._analytics_cache: AnalyticsCache | None = None

    async def async_restore(self, snapshot: DailySnapshot | None) -> bool:
        """Serve the cached snapshot at setup; never call the network here.

        Args:
            snapshot (DailySnapshot | None): The cached snapshot, without the analytics file.

        Returns:
            bool: ``True`` when a background refresh is needed (cache older than 24 h, or missing a followed
            repository or the analytics file).

        """
        self._analytics_cache = await self._analytics_store.async_load()
        if snapshot is None:
            return True
        if self._analytics_cache is not None:
            snapshot = replace(
                snapshot,
                installations=self._analytics_cache.integrations,
                installations_fetched_at=self._analytics_cache.fetched_at,
            )
        else:
            snapshot = replace(snapshot, installations=None, installations_fetched_at=None)
        age = dt_util.utcnow() - snapshot.fetched_at
        followed = set(followed_repositories(self.config_entry))
        if (
            timedelta(0) <= age < DAILY_INTERVAL
            and followed <= snapshot.domains.keys()
            and snapshot.installations is not None
        ):
            self.update_interval = DAILY_INTERVAL - age
            self.async_set_updated_data(snapshot)
            return False
        if age < DAILY_MAX_AGE:
            self.async_set_updated_data(snapshot)
        return True

    async def _async_update_data(self) -> DailySnapshot:
        """Fetch a new snapshot.

        Returns:
            DailySnapshot: The snapshot.

        """
        self.update_interval = DAILY_INTERVAL
        return await _translate_errors(self._async_fetch)

    async def _async_fetch(self) -> DailySnapshot:
        """Fetch the domains, and the analytics file when its copy is older than a day.

        Returns:
            DailySnapshot: The snapshot.

        """
        followed = followed_repositories(self.config_entry)
        previous = self.snapshot
        domains = {
            node_id: value for node_id, value in (previous.domains.items() if previous else ()) if node_id in followed
        }
        if followed:
            answers = await self.client.async_get_integration_domains(followed)
            for node_id, answer in answers.items():
                # An unreachable repository or an unreadable manifest keeps the previous set (removal guard).
                if isinstance(answer, IntegrationDomains):
                    domains[node_id] = answer.domains

        installations: dict[str, Installations] | None = None
        installations_fetched_at: datetime | None = None
        if previous is not None and previous.installations is not None:
            installations, installations_fetched_at = previous.installations, previous.installations_fetched_at
        elif self._analytics_cache is not None:
            installations, installations_fetched_at = (
                self._analytics_cache.integrations,
                self._analytics_cache.fetched_at,
            )

        now = dt_util.utcnow()
        if (
            installations is None
            or installations_fetched_at is None
            or now - installations_fetched_at >= ANALYTICS_MAX_CACHE_AGE
        ):
            # Conditional only when the cached copy is the one in use: a 304 then keeps it.
            cache = self._analytics_cache
            etag = cache.etag if cache is not None and installations is cache.integrations else None
            try:
                answer = await self.analytics.async_get_installations(etag=etag)
            except AnalyticsError as err:
                LOGGER.debug("Analytics file not refreshed: %s", err)
            else:
                if answer.modified and answer.value is not None:
                    installations = answer.value
                installations_fetched_at = now
                if installations is not None:
                    self._analytics_cache = AnalyticsCache(fetched_at=now, integrations=installations, etag=answer.etag)
                    await self._analytics_store.async_save(self._analytics_cache)

        return DailySnapshot(
            fetched_at=now,
            domains=domains,
            installations=installations,
            installations_fetched_at=installations_fetched_at,
        )
