"""Diagnostics of the GitHub Repositories integration, with secrets and private names redacted."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.diagnostics import async_redact_data  # pyright: ignore[reportUnknownVariableType]
from homeassistant.const import CONF_ACCESS_TOKEN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import GitHubRepositoriesConfigEntry

TO_REDACT = {
    CONF_ACCESS_TOKEN,
    "login",
    "name",
    "name_with_owner",
    "url",
    "run_url",
    "title",
    "message_headline",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001
    entry: GitHubRepositoriesConfigEntry,
) -> dict[str, Any]:
    """Return the diagnostics of an entry.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    Returns:
        dict[str, Any]: The redacted diagnostics.

    """
    runtime = entry.runtime_data
    main = runtime.main.snapshot
    daily = runtime.daily.snapshot
    data: dict[str, Any] = {
        "entry": {"data": dict(entry.data), "options": dict(entry.options)},
        "main": None,
        "daily": None,
        "rate_limits": {resource: limit.to_dict() for resource, limit in runtime.client.rate_limits.items()},
        "coordinators": {
            name: {
                "last_update_success": coordinator.last_update_success,
                "last_exception": repr(coordinator.last_exception) if coordinator.last_exception else None,
            }
            for name, coordinator in (("main", runtime.main), ("daily", runtime.daily))
        },
    }
    if main is not None:
        data["main"] = {
            "fetched_at": main.fetched_at.isoformat(),
            "viewer": main.viewer.to_dict(),
            "repositories": {
                node_id: {
                    "node_id": node_id,
                    "is_private": state.repository.is_private if state.repository else None,
                    "is_archived": state.repository.is_archived if state.repository else None,
                    "has_data": state.repository is not None,
                    "unreachable": state.unreachable.to_dict() if state.unreachable else None,
                    "actions_error": state.actions_error,
                    "workflow_count": len(state.actions.workflows) if state.actions else None,
                    "latest_runs": (
                        {
                            str(workflow_id): {
                                "status": run.status,
                                "conclusion": run.conclusion,
                                "run_url": run.url,
                                "updated_at": run.updated_at.isoformat(),
                            }
                            for workflow_id, run in state.actions.latest_runs.items()
                        }
                        if state.actions
                        else None
                    ),
                }
                for node_id, state in main.repositories.items()
            },
        }
    if daily is not None:
        data["daily"] = {
            "fetched_at": daily.fetched_at.isoformat(),
            "installations_fetched_at": (
                daily.installations_fetched_at.isoformat() if daily.installations_fetched_at else None
            ),
            "domains": {node_id: sorted(domains) for node_id, domains in daily.domains.items()},
            "installation_totals": {
                domain: daily.installations[domain].total
                for domains in daily.domains.values()
                for domain in domains
                if daily.installations is not None and domain in daily.installations
            },
        }
    return cast("dict[str, Any]", async_redact_data(data, TO_REDACT))
