# Home Assistant declares the entity properties as cached_property; overriding them with a property is the
# documented way of computing a state, which pyright reports as an incompatible override.
# pyright: reportIncompatibleVariableOverride=false
"""Sensors of the GitHub Repositories integration: account, repository, GitHub Actions and installations."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback

from .const import LOGGER, MAX_STATE_LENGTH
from .coordinator import followed_repositories, hidden_workflows
from .entity import AccountEntity, InstallationsEntity, RepositoryEntity

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import DailyCoordinator, GitHubRepositoriesConfigEntry, MainCoordinator
    from .github_client import Repository, Viewer, Workflow, WorkflowRun
    from .snapshot import ActionsState

PARALLEL_UPDATES = 0

WORKFLOW_STATES = [
    "queued",
    "in_progress",
    "waiting",
    "requested",
    "pending",
    "success",
    "failure",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "neutral",
    "stale",
    "startup_failure",
]
FAILURE_STATES = frozenset({"failure", "timed_out", "startup_failure"})
RUNNING_STATES = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})
ACTIONS_STATUS_STATES = ["failure", "in_progress", "success"]


def _truncate(value: str | None) -> str | None:
    """Truncate a text state to what Home Assistant accepts.

    Args:
        value (str | None): The text.

    Returns:
        str | None: The text, at most 255 characters.

    """
    return value[:MAX_STATE_LENGTH] if value is not None else None


def repository_type(repository: Repository) -> str:
    """Return the type of a repository; ``fork`` > ``mirror`` > ``template`` > ``source``.

    Args:
        repository (Repository): The repository.

    Returns:
        str: The type.

    """
    if repository.is_fork:
        return "fork"
    if repository.is_mirror:
        return "mirror"
    if repository.is_template:
        return "template"
    return "source"


def workflow_state(run: WorkflowRun | None) -> str | None:
    """Return the state of a workflow from its latest run.

    Args:
        run (WorkflowRun | None): The latest run on the default branch.

    Returns:
        str | None: The conclusion of a completed run, else its status; ``None`` without run or for a value
        outside the enum options.

    """
    if run is None:
        return None
    value = run.conclusion if run.status == "completed" else run.status
    if value not in WORKFLOW_STATES:
        LOGGER.debug("Unknown GitHub Actions state %s", value)
        return None
    return value


@dataclass(frozen=True, kw_only=True)
class AccountSensorDescription(SensorEntityDescription):
    """Describe an account sensor.

    Attributes:
        value_fn (Callable[[Viewer], int | None]): Reads the state from the viewer.

    """

    value_fn: Callable[[Viewer], int | None]


@dataclass(frozen=True, kw_only=True)
class RepositorySensorDescription(SensorEntityDescription):
    """Describe a repository sensor.

    Attributes:
        value_fn (Callable[[Repository], StateType]): Reads the state from the repository.
        attributes_fn (Callable[[Repository], dict[str, Any] | None]): Reads the attributes from the repository.

    """

    value_fn: Callable[[Repository], StateType]
    attributes_fn: Callable[[Repository], dict[str, Any] | None] = lambda _: None


ACCOUNT_SENSORS: tuple[AccountSensorDescription, ...] = (
    AccountSensorDescription(
        key="followers",
        translation_key="followers",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda viewer: viewer.followers,
    ),
    AccountSensorDescription(
        key="following",
        translation_key="following",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda viewer: viewer.following,
    ),
    AccountSensorDescription(
        key="public_gists",
        translation_key="public_gists",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda viewer: viewer.public_gists,
    ),
    AccountSensorDescription(
        key="public_repositories",
        translation_key="public_repositories",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda viewer: viewer.public_repositories,
    ),
)


def _counter(
    key: str, value_fn: Callable[[Repository], int], state_class: SensorStateClass
) -> RepositorySensorDescription:
    """Describe a diagnostic counter of a repository.

    Args:
        key (str): The key and translation key.
        value_fn (Callable[[Repository], int]): Reads the counter.
        state_class (SensorStateClass): The state class.

    Returns:
        RepositorySensorDescription: The description.

    """
    return RepositorySensorDescription(
        key=key,
        translation_key=key,
        state_class=state_class,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=value_fn,
    )


REPOSITORY_SENSORS: tuple[RepositorySensorDescription, ...] = (
    RepositorySensorDescription(
        key="latest_commit",
        translation_key="latest_commit",
        value_fn=lambda repo: _truncate(repo.latest_commit.message_headline) if repo.latest_commit else None,
        attributes_fn=lambda repo: (
            {"sha": repo.latest_commit.sha, "url": repo.latest_commit.url} if repo.latest_commit else None
        ),
    ),
    RepositorySensorDescription(
        key="latest_discussion",
        translation_key="latest_discussion",
        value_fn=lambda repo: _truncate(repo.latest_discussion.title) if repo.latest_discussion else None,
        attributes_fn=lambda repo: (
            {"number": repo.latest_discussion.number, "url": repo.latest_discussion.url}
            if repo.latest_discussion
            else None
        ),
    ),
    RepositorySensorDescription(
        key="latest_issue",
        translation_key="latest_issue",
        value_fn=lambda repo: _truncate(repo.latest_issue.title) if repo.latest_issue else None,
        attributes_fn=lambda repo: (
            {"number": repo.latest_issue.number, "url": repo.latest_issue.url} if repo.latest_issue else None
        ),
    ),
    RepositorySensorDescription(
        key="latest_pull_request",
        translation_key="latest_pull_request",
        value_fn=lambda repo: _truncate(repo.latest_pull_request.title) if repo.latest_pull_request else None,
        attributes_fn=lambda repo: (
            {"number": repo.latest_pull_request.number, "url": repo.latest_pull_request.url}
            if repo.latest_pull_request
            else None
        ),
    ),
    RepositorySensorDescription(
        key="latest_release",
        translation_key="latest_release",
        value_fn=lambda repo: (
            _truncate(repo.latest_release.name or repo.latest_release.tag) if repo.latest_release else None
        ),
        attributes_fn=lambda repo: (
            {"tag": repo.latest_release.tag, "url": repo.latest_release.url} if repo.latest_release else None
        ),
    ),
    RepositorySensorDescription(
        key="latest_tag",
        translation_key="latest_tag",
        value_fn=lambda repo: _truncate(repo.latest_tag.name) if repo.latest_tag else None,
        attributes_fn=lambda repo: {"url": repo.latest_tag.url} if repo.latest_tag else None,
    ),
    _counter("stars", lambda repo: repo.stars, SensorStateClass.MEASUREMENT),
    _counter("forks", lambda repo: repo.forks, SensorStateClass.MEASUREMENT),
    _counter("watchers", lambda repo: repo.watchers, SensorStateClass.MEASUREMENT),
    _counter("open_issues", lambda repo: repo.open_issues, SensorStateClass.MEASUREMENT),
    _counter("open_pull_requests", lambda repo: repo.open_pull_requests, SensorStateClass.MEASUREMENT),
    _counter("merged_pull_requests", lambda repo: repo.merged_pull_requests, SensorStateClass.TOTAL),
    _counter("discussions", lambda repo: repo.discussions, SensorStateClass.MEASUREMENT),
    _counter(
        "latest_release_downloads",
        lambda repo: repo.latest_release.downloads if repo.latest_release else 0,
        SensorStateClass.TOTAL_INCREASING,
    ),
    RepositorySensorDescription(
        key="repository_type",
        translation_key="repository_type",
        device_class=SensorDeviceClass.ENUM,
        options=["source", "fork", "template", "mirror"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=repository_type,
    ),
    RepositorySensorDescription(
        key="archive_status",
        translation_key="archive_status",
        device_class=SensorDeviceClass.ENUM,
        options=["active", "archived"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda repo: "archived" if repo.is_archived else "active",
    ),
    RepositorySensorDescription(
        key="visibility",
        translation_key="visibility",
        device_class=SensorDeviceClass.ENUM,
        options=["public", "private"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda repo: "private" if repo.is_private else "public",
    ),
)


class AccountSensor(AccountEntity, SensorEntity):
    """A counter of the account.

    Attributes:
        entity_description (AccountSensorDescription): The description.

    """

    entity_description: AccountSensorDescription

    def __init__(self, coordinator: MainCoordinator, description: AccountSensorDescription) -> None:
        """Create the sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            description (AccountSensorDescription): The description.

        """
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> int | None:
        """The counter.

        Returns:
            int | None: The value; ``None`` (unknown) when the token cannot read it, as the public gists count
            with a fine-grained token.

        """
        return self.entity_description.value_fn(self.coordinator.data.viewer)


class RepositorySensor(RepositoryEntity, SensorEntity):
    """A latest item, counter or flag of a repository.

    Attributes:
        entity_description (RepositorySensorDescription): The description.

    """

    entity_description: RepositorySensorDescription

    def __init__(self, coordinator: MainCoordinator, node_id: str, description: RepositorySensorDescription) -> None:
        """Create the sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.
            description (RepositorySensorDescription): The description.

        """
        super().__init__(coordinator, node_id, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> StateType:
        """The state, read from the repository.

        Returns:
            StateType: The value, ``None`` when the item does not exist.

        """
        repository = self.repository
        return self.entity_description.value_fn(repository) if repository is not None else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The attributes, read from the repository.

        Returns:
            dict[str, Any] | None: The attributes, or ``None``.

        """
        repository = self.repository
        return self.entity_description.attributes_fn(repository) if repository is not None else None


class _ActionsEntity(RepositoryEntity, SensorEntity):
    """A GitHub Actions sensor of a repository."""

    @property
    def actions(self) -> ActionsState | None:
        """The Actions state of the repository.

        Returns:
            ActionsState | None: The state, ``None`` until the Actions calls succeeded once.

        """
        state = self.repository_state
        return state.actions if state is not None else None

    @property
    @override
    def available(self) -> bool:
        """Tell whether the Actions data is shown.

        Returns:
            bool: ``True`` while the repository is available and its Actions state is known.

        """
        return super().available and self.actions is not None


class WorkflowSensor(_ActionsEntity):
    """The status of the latest run of a workflow on the default branch.

    Attributes:
        _attr_translation_key (str): The translation key (states and attributes; the name comes from GitHub).
        _attr_device_class (SensorDeviceClass): The enum device class.
        _attr_options (list[str]): The possible states.
        workflow_id (int): The workflow id.
        _attr_name (str): The workflow name, from GitHub.

    """

    _attr_translation_key = "workflow"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = WORKFLOW_STATES

    def __init__(self, coordinator: MainCoordinator, node_id: str, workflow: Workflow) -> None:
        """Create the sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.
            workflow (Workflow): The workflow.

        """
        super().__init__(coordinator, node_id, f"workflow_{workflow.id}")
        self.workflow_id = workflow.id
        self._attr_name = workflow.name

    @property
    def workflow(self) -> Workflow | None:
        """The workflow in the last successful list.

        Returns:
            Workflow | None: The workflow, or ``None`` when it is no longer listed.

        """
        actions = self.actions
        if actions is None:
            return None
        return next((workflow for workflow in actions.workflows if workflow.id == self.workflow_id), None)

    @property
    def latest_run(self) -> WorkflowRun | None:
        """The latest run of the workflow on the default branch.

        Returns:
            WorkflowRun | None: The run, or ``None``.

        """
        actions = self.actions
        return actions.latest_runs.get(self.workflow_id) if actions is not None else None

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Follow a rename of the workflow, then write the state."""
        if (workflow := self.workflow) is not None:
            self._attr_name = workflow.name
        super()._handle_coordinator_update()

    @property
    @override
    def available(self) -> bool:
        """Tell whether the workflow is shown.

        Returns:
            bool: ``True`` while the Actions data is available and the workflow is listed.

        """
        return super().available and self.workflow is not None

    @property
    @override
    def native_value(self) -> str | None:
        """The state of the latest run.

        Returns:
            str | None: The state, or ``None``.

        """
        return workflow_state(self.latest_run)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The workflow and its latest run.

        Returns:
            dict[str, Any]: The attributes.

        """
        workflow = self.workflow
        run = self.latest_run
        return {
            "workflow_path": workflow.path if workflow else None,
            "workflow_state": workflow.state if workflow else None,
            "run_number": run.run_number if run else None,
            "run_url": run.url if run else None,
            "event": run.event if run else None,
            "head_sha": run.head_sha if run else None,
            "run_started_at": run.run_started_at.isoformat() if run and run.run_started_at else None,
            "run_updated_at": run.updated_at.isoformat() if run else None,
        }


class ActionsStatusSensor(_ActionsEntity):
    """The global status of the followed workflows of a repository.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_device_class (SensorDeviceClass): The enum device class.
        _attr_options (list[str]): The possible states.

    """

    _attr_translation_key = "actions_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ACTIONS_STATUS_STATES

    def __init__(self, coordinator: MainCoordinator, node_id: str) -> None:
        """Create the sensor.

        Args:
            coordinator (MainCoordinator): The main coordinator.
            node_id (str): The repository node id.

        """
        super().__init__(coordinator, node_id, "actions_status")

    def _states(self) -> list[tuple[str, str | None]]:
        """Return the name and state of each followed workflow.

        Returns:
            list[tuple[str, str | None]]: Name and state, for the workflows that are not hidden.

        """
        actions = self.actions
        if actions is None:
            return []
        hidden = hidden_workflows(self.coordinator.config_entry, self.node_id)
        return [
            (workflow.name, workflow_state(actions.latest_runs.get(workflow.id)))
            for workflow in actions.workflows
            if workflow.id not in hidden
        ]

    @property
    @override
    def available(self) -> bool:
        """Tell whether the global status is shown.

        Returns:
            bool: ``True`` while the Actions data is available and at least one followed workflow is still listed;
            ``False`` once every workflow was deleted on GitHub (the entity is kept, never removed).

        """
        return super().available and bool(self._states())

    @property
    @override
    def native_value(self) -> str | None:
        """The global status: ``failure`` before ``in_progress`` before ``success``.

        Returns:
            str | None: The status, ``None`` when no followed workflow has a run.

        """
        states = [state for _, state in self._states() if state is not None]
        if not states:
            return None
        if any(state in FAILURE_STATES for state in states):
            return "failure"
        if any(state in RUNNING_STATES for state in states):
            return "in_progress"
        return "success"

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The failing and running workflows.

        Returns:
            dict[str, Any]: The attributes.

        """
        states = self._states()
        return {
            "failing_workflows": [name for name, state in states if state in FAILURE_STATES],
            "running_workflows": [name for name, state in states if state in RUNNING_STATES],
        }


class InstallationsSensor(InstallationsEntity, SensorEntity):
    """The installations of one integration domain found in a repository.

    Attributes:
        _attr_translation_key (str): The translation key.
        _attr_state_class (SensorStateClass): The state class.
        _unrecorded_attributes (frozenset[str]): ``versions`` is not recorded: it can hold dozens of entries.
        domain (str): The integration domain.
        _attr_translation_placeholders (dict[str, str]): The domain, for the translated name.

    """

    _attr_translation_key = "installations"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"versions"})

    def __init__(self, coordinator: DailyCoordinator, main: MainCoordinator, node_id: str, domain: str) -> None:
        """Create the sensor.

        Args:
            coordinator (DailyCoordinator): The daily coordinator.
            main (MainCoordinator): The main coordinator, for the device info.
            node_id (str): The repository node id.
            domain (str): The integration domain.

        """
        super().__init__(coordinator, main, node_id, f"installations_{domain}")
        self.domain = domain
        self._attr_translation_placeholders = {"domain": domain}

    @property
    @override
    def available(self) -> bool:
        """Tell whether the installations are shown.

        Returns:
            bool: ``True`` while the daily data is fresh and the domain is in the analytics file.

        """
        data = self.coordinator.snapshot
        return (
            super().available
            and data is not None
            and data.installations is not None
            and self.domain in data.installations
            and self.domain in data.domains.get(self.node_id, frozenset())
        )

    @property
    @override
    def native_value(self) -> int | None:
        """The total of installations.

        Returns:
            int | None: The total, or ``None``.

        """
        installations = self.coordinator.snapshot.installations if self.coordinator.snapshot else None
        if installations is None or self.domain not in installations:
            return None
        return installations[self.domain].total

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The domain and the installations per version, most installed first.

        Returns:
            dict[str, Any] | None: The attributes, or ``None``.

        """
        installations = self.coordinator.snapshot.installations if self.coordinator.snapshot else None
        if installations is None or self.domain not in installations:
            return None
        versions = installations[self.domain].versions
        return {
            "domain": self.domain,
            "versions": dict(sorted(versions.items(), key=lambda item: item[1], reverse=True)),
        }


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: GitHubRepositoriesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors justified by the snapshots, and add new ones after each refresh.

    Removal is not done here but in ``lifecycle.async_sync_registries``, where the removal guard lives.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.
        async_add_entities (AddConfigEntryEntitiesCallback): Adds the entities.

    """
    main = entry.runtime_data.main
    daily = entry.runtime_data.daily
    added: set[str] = set()

    def _add(entities: list[SensorEntity]) -> None:
        """Add the entities not added yet; an entity removed since (registry clean-up) can come back.

        Args:
            entities (list[SensorEntity]): The candidate entities.

        """
        new: list[SensorEntity] = []
        for entity in entities:
            unique_id = entity.unique_id
            if unique_id is None or unique_id in added:
                continue
            added.add(unique_id)
            entity.async_on_remove(partial(added.discard, unique_id))
            new.append(entity)
        if new:
            async_add_entities(new)

    @callback
    def _add_main_entities() -> None:
        """Add the account, repository and Actions sensors justified by the main snapshot."""
        snapshot = main.snapshot
        if snapshot is None:
            return
        entities: list[SensorEntity] = [AccountSensor(main, description) for description in ACCOUNT_SENSORS]
        for node_id in followed_repositories(entry):
            state = snapshot.repositories.get(node_id)
            if state is None or state.repository is None:
                continue
            entities.extend(RepositorySensor(main, node_id, description) for description in REPOSITORY_SENSORS)
            if state.actions is None:
                continue
            hidden = hidden_workflows(entry, node_id)
            workflows = [workflow for workflow in state.actions.workflows if workflow.id not in hidden]
            entities.extend(WorkflowSensor(main, node_id, workflow) for workflow in workflows)
            if workflows:
                entities.append(ActionsStatusSensor(main, node_id))
        _add(entities)

    @callback
    def _add_daily_entities() -> None:
        """Add the installations sensors justified by the daily snapshot."""
        snapshot = daily.snapshot
        if snapshot is None or snapshot.installations is None or main.snapshot is None:
            return
        entities: list[SensorEntity] = []
        for node_id in followed_repositories(entry):
            state = main.snapshot.repositories.get(node_id)
            if state is None or state.repository is None:
                continue
            entities.extend(
                InstallationsSensor(daily, main, node_id, domain)
                for domain in sorted(snapshot.domains.get(node_id, ()))
                if domain in snapshot.installations
            )
        _add(entities)

    entry.async_on_unload(main.async_add_listener(_add_main_entities))
    entry.async_on_unload(daily.async_add_listener(_add_daily_entities))
    entry.async_on_unload(main.async_add_listener(_add_daily_entities))
    _add_main_entities()
    _add_daily_entities()
