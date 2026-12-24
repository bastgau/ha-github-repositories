"""Tests of the setup, the coordinators, the removal guard and the sensors."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from custom_components.github_repositories.const import CONF_HIDDEN_WORKFLOWS, CONF_REPOSITORIES, DOMAIN
from custom_components.github_repositories.github_client import (
    Activity,
    BranchRuns,
    Conditional,
    GitHubConnectionError,
    GitHubRateLimitError,
    Unreachable,
    UnreachableReason,
)
from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir

from .fixtures import OTHER_ID, REPO_ID, make_repository, make_run, make_workflow, overview


def entity_id(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str | None:
    """Return the entity id of an entity by unique id."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


async def setup(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Add and set up the entry."""
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta) -> None:
    """Move the clock and let the timers fire."""
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_setup_creates_sensors(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Setup creates the account, repository, Actions and installations sensors."""
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    followers = entity_id(hass, "U_1_followers")
    assert followers is not None
    assert hass.states.get(followers).state == "3"
    assert hass.states.get(entity_id(hass, "U_1_private_repositories")).state == "2"

    commit = hass.states.get(entity_id(hass, f"{REPO_ID}_latest_commit"))
    assert commit.state == "Fix things"
    assert commit.attributes["sha"] == "abc"
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_repository_type")).state == "source"
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_archive_status")).state == "active"
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_visibility")).state == "private"
    # No open issue, no release: known to be empty, shown as "-".
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_latest_issue")).state == "-"
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_latest_release")).state == "-"

    ci = hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_1", "binary_sensor"))
    assert ci.state == "off"
    assert ci.attributes["status"] == "success"
    assert ci.entity_id.endswith("_action_ci")
    assert ci.attributes["workflow_url"] == "https://github.com/octocat/alpha/actions/workflows/ci.yml"
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_2", "binary_sensor")).state == "on"
    status = hass.states.get(entity_id(hass, f"{REPO_ID}_actions_status", "binary_sensor"))
    assert status.state == "on"
    # The Release workflow failed: the repository needs attention (no open pull request in the fixture).
    attention = hass.states.get(entity_id(hass, f"{REPO_ID}_needs_attention", "binary_sensor"))
    assert attention.state == "on"
    assert attention.attributes["reasons"] == ["ci_failure"]
    assert status.attributes["device_class"] == "problem"
    assert status.attributes["failing_workflows"] == ["Release"]
    assert status.attributes["failing_runs"] == [{"name": "Release", "url": "https://github.com/r", "attempt": 1}]
    assert (status.attributes["workflows_succeeded"], status.attributes["workflows_followed"]) == (1, 2)
    assert status.attributes["workflows_ignored"] == 0

    installations = hass.states.get(entity_id(hass, f"{REPO_ID}_installations_alpha"))
    assert installations.state == "12"
    assert list(installations.attributes["versions"]) == ["1.1.0", "1.0.0"]

    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, REPO_ID), config_entry.entry_id)
    assert device is not None
    assert device.name == "octocat/alpha"


async def test_removal_guard(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing is removed from the registry on an error or a deletion on GitHub: a deleted workflow is no longer provided."""
    await setup(hass, config_entry)
    release = f"{REPO_ID}_workflow_2"
    assert entity_id(hass, release, "binary_sensor") is not None

    # A failed list keeps the entity (and its cached state).
    mock_client.async_list_workflows.side_effect = GitHubConnectionError("down")
    await refresh(hass, freezer, timedelta(minutes=121))
    assert entity_id(hass, release, "binary_sensor") is not None
    assert hass.states.get(entity_id(hass, release, "binary_sensor")).state == "on"

    # A rate limit fails the whole refresh and keeps everything.
    mock_client.async_list_workflows.side_effect = GitHubRateLimitError("limit", 60)
    await refresh(hass, freezer, timedelta(minutes=121))
    assert entity_id(hass, release, "binary_sensor") is not None

    # A workflow deleted on GitHub stays in the registry, no longer provided (restored, unavailable): the user can
    # delete it.
    mock_client.async_list_workflows.side_effect = None
    mock_client.async_list_workflows.return_value = Conditional(
        value=(make_workflow(1, "CI"),), etag='"w2"', modified=True
    )
    await refresh(hass, freezer, timedelta(minutes=121))
    assert entity_id(hass, release, "binary_sensor") is not None
    gone = hass.states.get(entity_id(hass, release, "binary_sensor"))
    assert gone.state == STATE_UNAVAILABLE
    assert gone.attributes.get("restored") is True
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_1", "binary_sensor")).state == "off"

    # Every workflow deleted on GitHub: the global status is kept in the registry, no longer provided.
    mock_client.async_list_workflows.return_value = Conditional(value=(), etag='"w3"', modified=True)
    await refresh(hass, freezer, timedelta(minutes=121))
    status = entity_id(hass, f"{REPO_ID}_actions_status", "binary_sensor")
    assert status is not None
    assert hass.states.get(status).state == STATE_UNAVAILABLE


async def test_unreachable_repository(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An unreachable repository makes its entities unavailable and raises a repair issue, removing nothing."""
    await setup(hass, config_entry)
    mock_client.async_get_overview.return_value = overview(
        (REPO_ID, Unreachable(reason=UnreachableReason.NOT_FOUND, message="gone"))
    )
    await refresh(hass, freezer, timedelta(minutes=121))
    commit = entity_id(hass, f"{REPO_ID}_latest_commit")
    assert commit is not None
    assert hass.states.get(commit).state == STATE_UNAVAILABLE
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"repository_unreachable_{config_entry.entry_id}_{REPO_ID}")
    # The needs-attention sensor stays available to say so.
    attention = hass.states.get(entity_id(hass, f"{REPO_ID}_needs_attention", "binary_sensor"))
    assert attention.state == "on"
    assert attention.attributes["reasons"] == ["unreachable"]

    mock_client.async_get_overview.return_value = overview(make_repository())
    await refresh(hass, freezer, timedelta(minutes=121))
    assert hass.states.get(commit).state == "Fix things"
    assert not ir.async_get(hass).async_get_issue(DOMAIN, f"repository_unreachable_{config_entry.entry_id}_{REPO_ID}")


async def test_restart_uses_fresh_cache(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A reload with a fresh cache makes no GitHub call."""
    await setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    mock_client.async_get_overview.reset_mock()
    mock_client.async_get_integration_domains.reset_mock()
    mock_analytics.async_get_installations.reset_mock()

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    mock_client.async_get_overview.assert_not_called()
    mock_client.async_get_integration_domains.assert_not_called()
    mock_analytics.async_get_installations.assert_not_called()
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_1", "binary_sensor")).state == "off"


async def test_actions_not_modified_keeps_state(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A 304 keeps the previous Actions state and sends the stored ETags."""
    await setup(hass, config_entry)
    mock_client.async_list_workflows.return_value = Conditional(value=None, etag='"w"', modified=False)
    mock_client.async_get_branch_runs.return_value = Conditional[BranchRuns](value=None, etag='"r"', modified=False)
    await refresh(hass, freezer, timedelta(minutes=121))
    assert mock_client.async_list_workflows.call_args.kwargs["etag"] == '"w"'
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_2", "binary_sensor")).state == "on"


async def test_setup_without_cache_fails(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Without cache, a failing first refresh makes setup retry."""
    mock_client.async_get_overview.side_effect = GitHubConnectionError("down")
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_long_interval_keeps_entities_available(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    """With a 24 h interval, the data stays shown between two refreshes (interval plus 6 h), then goes unavailable."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=config_entry.title,
        unique_id=config_entry.unique_id,
        data=dict(config_entry.data),
        options={**config_entry.options, "update_interval": 1440},
    )
    await setup(hass, entry)
    stars = entity_id(hass, f"{REPO_ID}_stars")

    mock_client.async_get_overview.side_effect = GitHubConnectionError("down")
    await refresh(hass, freezer, timedelta(hours=20))
    assert hass.states.get(stars).state != STATE_UNAVAILABLE

    await refresh(hass, freezer, timedelta(hours=11))
    assert hass.states.get(stars).state == STATE_UNAVAILABLE


async def test_daily_analytics_not_modified(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    """The daily download sends the cached ETag, and a 304 keeps the cached installations."""
    await setup(hass, config_entry)
    installations = entity_id(hass, f"{REPO_ID}_installations_alpha")
    assert hass.states.get(installations).state == "12"
    mock_analytics.async_get_installations.assert_called_with(etag=None)

    mock_analytics.async_get_installations.return_value = Conditional(value=None, etag='W/"a"', modified=False)
    await refresh(hass, freezer, timedelta(hours=24, minutes=1))

    mock_analytics.async_get_installations.assert_called_with(etag='W/"a"')
    assert hass.states.get(installations).state == "12"


async def test_disabled_features_have_no_sensor(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Issues or Discussions turned off in the repository settings: their sensors are not created."""
    mock_client.async_get_overview.return_value = overview(
        make_repository(has_issues_enabled=False, has_discussions_enabled=False)
    )
    await setup(hass, config_entry)

    for key in ("latest_issue", "open_issues", "latest_discussion", "discussions"):
        assert entity_id(hass, f"{REPO_ID}_{key}") is None
    assert entity_id(hass, f"{REPO_ID}_latest_pull_request") is not None


async def test_latest_activity_sensor(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The latest activity is a timestamp sensor with its source and URL."""
    at = datetime(2026, 12, 3, 8, 30, tzinfo=UTC)
    mock_client.async_get_overview.return_value = overview(
        make_repository(latest_activity=Activity(at=at, source="issue", url="https://github.com/i"))
    )
    await setup(hass, config_entry)

    state = hass.states.get(entity_id(hass, f"{REPO_ID}_latest_activity"))
    assert state.state == at.isoformat()
    assert state.attributes["device_class"] == "timestamp"
    assert state.attributes["source"] == "issue"
    assert state.attributes["url"] == "https://github.com/i"


async def test_needs_attention_for_open_pull_requests(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """An open pull request needs attention; nothing wrong means off."""
    mock_client.async_get_overview.return_value = overview(make_repository(open_pull_requests=2))
    mock_client.async_get_branch_runs.return_value = Conditional(
        value=BranchRuns(latest_by_workflow={1: make_run(1), 2: make_run(2)}, truncated=False),
        etag='"r"',
        modified=True,
    )
    await setup(hass, config_entry)
    attention = entity_id(hass, f"{REPO_ID}_needs_attention", "binary_sensor")
    assert hass.states.get(attention).attributes["reasons"] == ["open_pull_requests"]
    assert hass.states.get(attention).state == "on"


async def test_refresh_button(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The refresh button of the account runs the main refresh at once, and leaves the analytics file alone."""
    await setup(hass, config_entry)
    button = er.async_get(hass).async_get_entity_id("button", DOMAIN, "U_1_refresh")
    assert button is not None
    overview_calls = mock_client.async_get_overview.call_count
    analytics_calls = mock_analytics.async_get_installations.call_count

    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert mock_client.async_get_overview.call_count == overview_calls + 1
    assert mock_analytics.async_get_installations.call_count == analytics_calls


async def test_feature_turned_off_is_no_longer_provided(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Discussions turned off after setup: their sensors stay in the registry, no longer provided, so deletable."""
    await setup(hass, config_entry)
    discussions = entity_id(hass, f"{REPO_ID}_discussions")
    assert hass.states.get(discussions).state == "0"

    mock_client.async_get_overview.return_value = overview(make_repository(has_discussions_enabled=False))
    await refresh(hass, freezer, timedelta(minutes=121))

    assert entity_id(hass, f"{REPO_ID}_discussions") == discussions
    state = hass.states.get(discussions)
    assert state.state == STATE_UNAVAILABLE
    assert state.attributes.get("restored") is True


async def test_workflow_without_run_is_unknown(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A workflow without any run on the watched branches is unknown, not off (no false success)."""
    mock_client.async_get_branch_runs.return_value = Conditional(
        value=BranchRuns(latest_by_workflow={1: make_run(1)}, truncated=False), etag='"r"', modified=True
    )
    await setup(hass, config_entry)
    assert hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_1", "binary_sensor")).state == "off"
    release = hass.states.get(entity_id(hass, f"{REPO_ID}_workflow_2", "binary_sensor"))
    assert release.state == "unknown"
    assert release.attributes["status"] is None
    # In the Actions counts, a workflow without run counts as OK: 2 OK out of 2.
    actions = hass.states.get(entity_id(hass, f"{REPO_ID}_actions_status", "binary_sensor"))
    assert (actions.attributes["workflows_succeeded"], actions.attributes["workflows_followed"]) == (2, 2)


async def test_ignored_labels(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Open issues and pull requests need attention unless they carry an ignored label (no-attention by default)."""
    mock_client.async_get_overview.return_value = overview(
        make_repository(
            open_issues=2,
            open_issue_labels=(("No-Attention", "bug"), ()),
            open_pull_requests=1,
            open_pull_request_labels=(("no-attention",),),
        )
    )
    mock_client.async_get_branch_runs.return_value = Conditional(
        value=BranchRuns(latest_by_workflow={1: make_run(1), 2: make_run(2)}, truncated=False),
        etag='"r"',
        modified=True,
    )
    await setup(hass, config_entry)
    attention = hass.states.get(entity_id(hass, f"{REPO_ID}_needs_attention", "binary_sensor"))
    # One issue without the label (case ignored) counts; the only pull request is ignored.
    assert attention.state == "on"
    assert attention.attributes["reasons"] == ["open_issues"]
    assert attention.attributes["open_issues"] == 1
    assert attention.attributes["open_pull_requests"] == 0


async def test_actions_counts_ok_unless_failed(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Skipped, cancelled or running workflows are OK in the Actions counts; only a failure is not."""
    mock_client.async_list_workflows.return_value = Conditional(
        value=tuple(make_workflow(i, f"W{i}") for i in range(1, 5)), etag='"w"', modified=True
    )
    mock_client.async_get_branch_runs.return_value = Conditional(
        value=BranchRuns(
            latest_by_workflow={
                1: make_run(1, "skipped"),
                2: make_run(2, "cancelled"),
                3: make_run(3, None),
                4: make_run(4, "failure"),
            },
            truncated=False,
        ),
        etag='"r"',
        modified=True,
    )
    await setup(hass, config_entry)
    actions = hass.states.get(entity_id(hass, f"{REPO_ID}_actions_status", "binary_sensor"))
    assert (actions.attributes["workflows_succeeded"], actions.attributes["workflows_followed"]) == (3, 4)


async def test_downloads_total_sensor(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The downloads total is a "total" sensor: deleting a release lowers it without resetting its statistics."""
    await setup(hass, config_entry)
    state = hass.states.get(entity_id(hass, f"{REPO_ID}_downloads_total"))
    assert state.entity_id.endswith("_downloads_total")
    assert state.state == "42"
    assert state.attributes["state_class"] == "total"


ACCOUNT_ACTIONS = "U_1_account_actions_status"


def branch_runs(release: str = "failure", attempt: int = 1) -> Conditional[BranchRuns]:
    """Return the runs of a repository: CI succeeded, Release as given."""
    return Conditional(
        value=BranchRuns(latest_by_workflow={1: make_run(1), 2: make_run(2, release, attempt)}, truncated=False),
        etag=None,
        modified=True,
    )


async def test_account_actions_problem(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_analytics: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The account sensor gathers the failed runs of every followed repository, and follows re-runs and fixes."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, CONF_REPOSITORIES: [REPO_ID, OTHER_ID]}
    )
    both = overview(make_repository(), make_repository(OTHER_ID, "beta"))
    mock_client.async_get_overview.return_value = both
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    account = entity_id(hass, ACCOUNT_ACTIONS, "binary_sensor")
    state = hass.states.get(account)
    assert state.entity_id == "binary_sensor.octocat_github_actions"
    assert state.state == "on"
    assert state.attributes["device_class"] == "problem"
    assert state.attributes["failing_repositories"] == ["octocat/alpha", "octocat/beta"]
    failure = {"name": "Release", "url": "https://github.com/r", "attempt": 1}
    assert state.attributes["failing_runs"] == [
        {"repository": "octocat/alpha", **failure},
        {"repository": "octocat/beta", **failure},
    ]

    # A repository GitHub does not return keeps its last known runs: its failure must not leave the list and come back.
    mock_client.async_get_overview.return_value = overview(
        make_repository(), (OTHER_ID, Unreachable(reason=UnreachableReason.ERROR, message=None))
    )
    await refresh(hass, freezer, timedelta(minutes=121))
    assert hass.states.get(account).attributes["failing_runs"] == state.attributes["failing_runs"]

    # The same run, run again and failed again: same URL, next attempt.
    mock_client.async_get_overview.return_value = both
    mock_client.async_get_branch_runs.return_value = branch_runs(attempt=2)
    await refresh(hass, freezer, timedelta(minutes=121))
    assert [run["attempt"] for run in hass.states.get(account).attributes["failing_runs"]] == [2, 2]

    mock_client.async_get_branch_runs.return_value = branch_runs("success")
    await refresh(hass, freezer, timedelta(minutes=121))
    state = hass.states.get(account)
    assert state.state == "off"
    assert state.attributes["failing_repositories"] == []
    assert state.attributes["failing_runs"] == []


async def test_account_actions_problem_ignores_hidden_workflows(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A hidden workflow does not count in the account sensor."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, CONF_HIDDEN_WORKFLOWS: {REPO_ID: [2]}}
    )
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(entity_id(hass, ACCOUNT_ACTIONS, "binary_sensor")).state == "off"


async def test_account_actions_problem_unknown_without_data(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The account sensor is unknown, not off, while the Actions of no repository could be read."""
    mock_client.async_list_workflows.side_effect = GitHubConnectionError("down")
    await setup(hass, config_entry)
    assert hass.states.get(entity_id(hass, ACCOUNT_ACTIONS, "binary_sensor")).state == "unknown"
