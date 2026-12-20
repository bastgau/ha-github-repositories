"""Tests of the options flow, the repair fix flow and the diagnostics."""

from unittest.mock import MagicMock

from custom_components.github_repositories.const import (
    CONF_HIDDEN_WORKFLOWS,
    CONF_REPOSITORIES,
    CONF_SEEN_REPOSITORIES,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
)
from custom_components.github_repositories.diagnostics import async_get_config_entry_diagnostics
from custom_components.github_repositories.repairs import async_create_fix_flow
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from .fixtures import OTHER_ID, REPO_ID, make_repository, overview
from .test_init import setup


async def test_options_interval(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The interval step saves the new update interval."""
    await setup(hass, config_entry)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "interval"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_UPDATE_INTERVAL: 30})
    # Back to the menu: nothing saved until "Save and close".
    assert config_entry.options[CONF_UPDATE_INTERVAL] == 120
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_UPDATE_INTERVAL] == 30


async def test_options_hidden_workflows_removes_entity(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Hiding a workflow saves it in the options and removes its entity after the reload."""
    await setup(hass, config_entry)
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{REPO_ID}_workflow_2")

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "hidden_workflows"})
    assert result["step_id"] == "hidden_workflows"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"repository": REPO_ID})
    assert result["step_id"] == "hidden_workflows_repository"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_HIDDEN_WORKFLOWS: ["2"]})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_HIDDEN_WORKFLOWS] == {REPO_ID: ["2"]}
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{REPO_ID}_workflow_2") is None
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{REPO_ID}_workflow_1")


async def test_repair_stop_following(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The fix flow stops following the repository and keeps it in the seen ones."""
    await setup(hass, config_entry)

    flow = await async_create_fix_flow(
        hass, "repository_unreachable", {"entry_id": config_entry.entry_id, "node_id": REPO_ID}
    )
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "fix"
    result = await flow.async_step_confirm({})
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.data[CONF_REPOSITORIES] == []
    assert REPO_ID in config_entry.data[CONF_SEEN_REPOSITORIES]


async def test_diagnostics_redacts_secrets(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Diagnostics redact the token and the account login."""
    await setup(hass, config_entry)

    data = await async_get_config_entry_diagnostics(hass, config_entry)

    assert data["entry"]["data"]["access_token"] == REDACTED
    assert data["main"]["viewer"]["login"] == REDACTED
    assert REPO_ID in data["main"]["repositories"]


async def test_options_watched_branches(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Global patterns, then a repository's own list: saved, and the Actions read again for them at once."""
    await setup(hass, config_entry)
    assert mock_client.async_get_branch_runs.call_args.args[1] == "main"

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "branches"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"branches": ["main", " v* ", "main", ""]}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert config_entry.options["branches"] == ["main", "v*"]
    # Patterns: every run read (no branch), filtered by the client; the cache of the default branch is not reused.
    call = mock_client.async_get_branch_runs.call_args
    assert call.args[1] is None
    assert call.kwargs["patterns"] == ("main", "v*")

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "branches_repository_choice"}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"repository": REPO_ID})
    assert result["step_id"] == "branches_repository"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"branches": ["develop"]})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert config_entry.options["repository_branches"] == {REPO_ID: ["develop"]}
    # One exact branch: filtered by GitHub.
    call = mock_client.async_get_branch_runs.call_args
    assert call.args[1] == "develop"
    assert call.kwargs["patterns"] is None


async def test_options_several_changes_saved_once(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Several steps, one save: every change is stored together."""
    await setup(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "interval"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_UPDATE_INTERVAL: 45})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "branches"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"branches": ["main"]})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_UPDATE_INTERVAL] == 45
    assert config_entry.options["branches"] == ["main"]


async def test_options_hide_workflow_everywhere_and_show_it_again(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock
) -> None:
    """A workflow file hidden everywhere leaves every repository; one repository can show it again."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="octocat",
        unique_id="1",
        data={
            "access_token": "token",
            CONF_REPOSITORIES: [REPO_ID, OTHER_ID],
            CONF_SEEN_REPOSITORIES: [REPO_ID, OTHER_ID],
            "follow_new_repositories": False,
        },
        options={CONF_UPDATE_INTERVAL: 120, CONF_HIDDEN_WORKFLOWS: {}},
    )
    mock_client.async_get_overview.return_value = overview(make_repository(), make_repository(OTHER_ID, "beta"))
    await setup(hass, entry)
    registry = er.async_get(hass)
    ci = (f"{REPO_ID}_workflow_1", f"{OTHER_ID}_workflow_1")
    assert all(registry.async_get_entity_id("binary_sensor", DOMAIN, uid) for uid in ci)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "hidden_workflows_everywhere"}
    )
    assert result["step_id"] == "hidden_workflows_everywhere"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"hidden_workflow_files": [".github/workflows/ci.yml"]}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["hidden_workflow_files"] == [".github/workflows/ci.yml"]
    assert not any(registry.async_get_entity_id("binary_sensor", DOMAIN, uid) for uid in ci)

    # Shown again for one repository: CI is unticked in its own list (Release stays shown).
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "hidden_workflows"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"repository": OTHER_ID})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_HIDDEN_WORKFLOWS: []})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["shown_workflows"] == {OTHER_ID: ["1"]}
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{OTHER_ID}_workflow_1")
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{REPO_ID}_workflow_1") is None
