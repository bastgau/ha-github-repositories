"""Fix flow of the "repository unreachable" repair issue: stop following the repository."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow, RepairsFlowResult

from .const import CONF_REPOSITORIES

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class StopFollowingRepairFlow(ConfirmRepairFlow):
    """Remove the unreachable repository from the followed ones, then reload the entry.

    The repository stays in the seen ones, so "follow new repositories" never brings it back.

    Attributes:
        _entry_id (str | None): The config entry id.
        _node_id (str | None): The repository node id.

    """

    def __init__(self, entry_id: str | None, node_id: str | None) -> None:
        """Keep the repository to stop following.

        Args:
            entry_id (str | None): The config entry id.
            node_id (str | None): The repository node id.

        """
        super().__init__()
        self._entry_id = entry_id
        self._node_id = node_id

    @override
    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        """Confirm, then stop following the repository.

        Args:
            user_input (dict[str, str] | None): The submitted (empty) form.

        Returns:
            RepairsFlowResult: The form, or the end of the flow.

        """
        if user_input is not None and self._entry_id is not None:
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            if entry is not None:
                followed = [node_id for node_id in entry.data.get(CONF_REPOSITORIES, []) if node_id != self._node_id]
                self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_REPOSITORIES: followed})
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(
    hass: HomeAssistant,  # noqa: ARG001
    issue_id: str,  # noqa: ARG001
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow of a repair issue.

    Args:
        hass (HomeAssistant): Home Assistant.
        issue_id (str): The issue id.
        data (dict[str, str | int | float | None] | None): The issue data: the entry id and the node id.

    Returns:
        RepairsFlow: The fix flow.

    """
    data = data or {}
    entry_id = data.get("entry_id")
    node_id = data.get("node_id")
    return StopFollowingRepairFlow(
        str(entry_id) if entry_id is not None else None, str(node_id) if node_id is not None else None
    )
