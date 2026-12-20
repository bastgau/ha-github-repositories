"""Tests of the config flow: token, repositories, reconfigure and reauth."""

from unittest.mock import MagicMock

from custom_components.github_repositories.const import (
    CONF_FOLLOW_NEW,
    CONF_HIDDEN_WORKFLOWS,
    CONF_REPOSITORIES,
    CONF_SEEN_REPOSITORIES,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
)
from custom_components.github_repositories.github_client import (
    GitHubAuthenticationError,
    ViewerIdentity,
)
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .fixtures import OTHER_ID, REPO_ID


async def test_user_flow(hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock) -> None:
    """The token is validated, then the ticked repositories create the entry."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    mock_client.async_get_viewer.side_effect = GitHubAuthenticationError("401")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "bad"})
    assert result["errors"] == {"base": "invalid_auth"}

    mock_client.async_get_viewer.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "token"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "repositories"
    options = result["data_schema"].schema[CONF_REPOSITORIES].config["options"]
    assert [option["value"] for option in options] == [REPO_ID, OTHER_ID]
    assert options[0]["label"] == "alpha (private)"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REPOSITORIES: [REPO_ID], CONF_FOLLOW_NEW: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "octocat"
    assert result["result"].unique_id == "1"
    assert result["data"] == {
        "access_token": "token",
        CONF_REPOSITORIES: [REPO_ID],
        CONF_SEEN_REPOSITORIES: [REPO_ID, OTHER_ID],
        CONF_FOLLOW_NEW: True,
    }
    assert result["options"] == {CONF_UPDATE_INTERVAL: 120, CONF_HIDDEN_WORKFLOWS: {}}


async def test_user_flow_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The same account cannot be added twice."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "token"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new token of the same account replaces the old one; another account is refused."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    mock_client.async_get_viewer.return_value = ViewerIdentity(node_id="U_2", database_id=2, login="other", url="u")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "other"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"

    result = await config_entry.start_reauth_flow(hass)
    mock_client.async_get_viewer.return_value = ViewerIdentity(node_id="U_1", database_id=1, login="octocat", url="u")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "new"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data["access_token"] == "new"
    # The successful reauth sets the entry up in the background: let it finish inside the test.
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_reconfigure_keeps_unreachable_and_prunes(
    hass: HomeAssistant, mock_client: MagicMock, mock_analytics: MagicMock, config_entry: MockConfigEntry
) -> None:
    """An unreachable followed repository stays ticked; seen is a union; hidden workflows are pruned."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry,
        data={**config_entry.data, CONF_REPOSITORIES: [REPO_ID, "R_gone"]},
        options={**config_entry.options, CONF_HIDDEN_WORKFLOWS: {REPO_ID: ["1"], "R_gone": ["2"]}},
    )
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "repositories"
    options = result["data_schema"].schema[CONF_REPOSITORIES].config["options"]
    assert options[-1] == {"value": "R_gone", "label": "R_gone (unreachable)"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REPOSITORIES: [REPO_ID, OTHER_ID], CONF_FOLLOW_NEW: False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_REPOSITORIES] == [REPO_ID, OTHER_ID]
    assert config_entry.options[CONF_HIDDEN_WORKFLOWS] == {REPO_ID: ["1"]}
    await hass.async_block_till_done()
