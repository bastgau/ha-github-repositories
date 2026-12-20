"""Registry clean-up, device renames and repair issues, run after setup and after each refresh."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir

from .const import ACTIONS_ERROR_PERMISSION, DOMAIN, ISSUE_MISSING_PERMISSION, ISSUE_REPOSITORY_UNREACHABLE
from .coordinator import followed_repositories, hidden_workflows
from .github_client import UnreachableReason

if TYPE_CHECKING:
    from .coordinator import GitHubRepositoriesConfigEntry
    from .snapshot import RepositoryState

# GitHub's names of the token permissions read by the main query and by the Actions calls.
OVERVIEW_PERMISSIONS = ("Metadata", "Issues", "Pull requests", "Discussions")
ACTIONS_PERMISSION = "Actions"


def repository_unreachable_issue_id(entry_id: str, node_id: str) -> str:
    """Return the issue id of an unreachable repository.

    Args:
        entry_id (str): The config entry id.
        node_id (str): The repository node id.

    Returns:
        str: The issue id.

    """
    return f"{ISSUE_REPOSITORY_UNREACHABLE}_{entry_id}_{node_id}"


def _repository_device_ids(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> dict[str, str]:
    """Remove the devices of repositories no longer followed and map the others to their node id.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    Returns:
        dict[str, str]: Device id to repository node id, for the followed repositories.

    """
    device_registry = dr.async_get(hass)
    followed = set(followed_repositories(entry))
    result: dict[str, str] = {}
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if device.id == entry.runtime_data.account_device_id:
            continue
        node_ids = [identifier for domain, identifier in device.identifiers if domain == DOMAIN]
        if not node_ids:
            continue
        if node_ids[0] not in followed:
            device_registry.async_remove_device(device.id)
            continue
        result[device.id] = node_ids[0]
    return result


def _is_justified(  # pylint: disable=too-many-return-statements
    entry: GitHubRepositoriesConfigEntry, node_id: str, suffix: str
) -> bool:
    """Tell whether the data still justifies a repository entity (the removal guard).

    An entity is unjustified only when a successful answer lacks its item: a failed call never removes anything.

    Args:
        entry (GitHubRepositoriesConfigEntry): The config entry.
        node_id (str): The repository node id.
        suffix (str): The unique id without the ``<node_id>_`` prefix.

    Returns:
        bool: ``False`` when the entity must be removed.

    """
    main = entry.runtime_data.main.snapshot
    daily = entry.runtime_data.daily.snapshot
    state = main.repositories.get(node_id) if main is not None else None
    actions = state.actions if state is not None else None

    if suffix.startswith("workflow_"):
        if actions is None:
            return True
        workflow_id = suffix.removeprefix("workflow_")
        known = {str(workflow.id) for workflow in actions.workflows}
        hidden = {str(workflow) for workflow in hidden_workflows(entry, node_id)}
        return workflow_id in known and workflow_id not in hidden

    if suffix == "actions_status":
        if actions is None:
            return True
        hidden_ids = hidden_workflows(entry, node_id)
        return any(workflow.id not in hidden_ids for workflow in actions.workflows)

    if suffix.startswith("installations_"):
        if daily is None or daily.installations is None or node_id not in daily.domains:
            return True
        domain = suffix.removeprefix("installations_")
        return domain in daily.domains[node_id] and domain in daily.installations

    return True


@callback
def async_sync_registries(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Remove the devices and entities the current choices and data no longer justify.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    repository_devices = _repository_device_ids(hass, entry)
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if entity.device_id is None or (node_id := repository_devices.get(entity.device_id)) is None:
            continue
        prefix = f"{node_id}_"
        if not entity.unique_id.startswith(prefix):
            continue
        if not _is_justified(entry, node_id, entity.unique_id.removeprefix(prefix)):
            entity_registry.async_remove(entity.entity_id)


@callback
def async_sync_repository_devices(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Update the name and URL of repository devices after a rename or a transfer.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    snapshot = entry.runtime_data.main.snapshot
    if snapshot is None:
        return
    device_registry = dr.async_get(hass)
    for node_id, state in snapshot.repositories.items():
        repository = state.repository
        if repository is None:
            continue
        device = device_registry.async_get_device_by_identifier((DOMAIN, node_id), entry.entry_id)
        if device is None:
            continue
        if device.name != repository.name_with_owner or device.configuration_url != repository.url:
            device_registry.async_update_device(
                device.id, name=repository.name_with_owner, configuration_url=repository.url
            )


def _display_name(node_id: str, state: RepositoryState) -> str:
    """Return the last known ``owner/name`` of a repository.

    Args:
        node_id (str): The repository node id.
        state (RepositoryState): Its state.

    Returns:
        str: The name, or the node id when the repository was never read.

    """
    return state.repository.name_with_owner if state.repository is not None else node_id


@callback
def async_sync_issues(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Create or delete the repair issues from the main snapshot.

    Args:
        hass (HomeAssistant): Home Assistant.
        entry (GitHubRepositoriesConfigEntry): The config entry.

    """
    snapshot = entry.runtime_data.main.snapshot
    if snapshot is None:
        return
    unreachable: dict[str, tuple[str, str]] = {}
    forbidden: list[str] = []
    actions_denied: list[str] = []
    for node_id in followed_repositories(entry):
        state = snapshot.repositories.get(node_id)
        if state is None:
            continue
        name = _display_name(node_id, state)
        if state.unreachable is not None:
            if state.unreachable.reason is UnreachableReason.FORBIDDEN:
                forbidden.append(name)
            elif state.unreachable.reason is UnreachableReason.NOT_FOUND:
                # A transient ERROR only makes the entities unavailable: no "repository deleted?" issue.
                unreachable[repository_unreachable_issue_id(entry.entry_id, node_id)] = (node_id, name)
        if state.actions_error == ACTIONS_ERROR_PERMISSION:
            actions_denied.append(name)

    issue_registry = ir.async_get(hass)
    prefix = repository_unreachable_issue_id(entry.entry_id, "")
    for domain, issue_id in list(issue_registry.issues):
        if domain == DOMAIN and issue_id.startswith(prefix) and issue_id not in unreachable:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, (node_id, name) in unreachable.items():
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            config_entry_id=entry.entry_id,
            data={"entry_id": entry.entry_id, "node_id": node_id},
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_REPOSITORY_UNREACHABLE,
            translation_placeholders={"repository": name},
        )

    permission_issue_id = f"{ISSUE_MISSING_PERMISSION}_{entry.entry_id}"
    if not forbidden and not actions_denied:
        ir.async_delete_issue(hass, DOMAIN, permission_issue_id)
        return
    permissions = [*(OVERVIEW_PERMISSIONS if forbidden else ()), *((ACTIONS_PERMISSION,) if actions_denied else ())]
    ir.async_create_issue(
        hass,
        DOMAIN,
        permission_issue_id,
        config_entry_id=entry.entry_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_MISSING_PERMISSION,
        translation_placeholders={
            "permission": ", ".join(permissions),
            "repositories": ", ".join(sorted({*forbidden, *actions_denied})),
        },
    )
