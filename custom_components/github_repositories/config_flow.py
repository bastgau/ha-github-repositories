"""Config flow of the GitHub Repositories integration: token, repositories, reconfigure, reauth, options."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

import probatio

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ACCESS_TOKEN, UnitOfTime
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,  # pyright: ignore[reportUnknownVariableType]
    NumberSelector,  # pyright: ignore[reportUnknownVariableType]
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,  # pyright: ignore[reportUnknownVariableType]
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,  # pyright: ignore[reportUnknownVariableType]
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.translation import async_get_translations

from .const import (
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
    DEFAULT_IGNORED_LABELS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    LOGGER,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
)
from .github_client import (
    GitHubAuthenticationError,
    GitHubClient,
    GitHubClientError,
    GitHubConnectionError,
    GitHubRateLimitError,
    RepositorySummary,
    ViewerIdentity,
    Workflow,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .coordinator import GitHubRepositoriesConfigEntry, RuntimeData

CONF_REPOSITORY = "repository"

TOKEN_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_ACCESS_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)


def _error_key(err: Exception) -> str:
    """Map an exception of the client to a form error or abort reason.

    Args:
        err (Exception): The exception.

    Returns:
        str: ``invalid_auth``, ``rate_limited``, ``cannot_connect`` or ``unknown``.

    """
    if isinstance(err, GitHubAuthenticationError):
        return "invalid_auth"
    if isinstance(err, GitHubRateLimitError):
        return "rate_limited"
    if isinstance(err, GitHubConnectionError):
        return "cannot_connect"
    return "unknown"


class GitHubRepositoriesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one GitHub account: its token, then the repositories to follow.

    Attributes:
        VERSION (int): Major version of the entry format.
        MINOR_VERSION (int): Minor version of the entry format.
        _token (str | None): The validated token.
        _viewer (ViewerIdentity | None): The account of the token.
        _repositories (list[RepositorySummary]): The account's repositories.

    """

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Start with nothing validated."""
        self._token: str | None = None
        self._viewer: ViewerIdentity | None = None
        self._repositories: list[RepositorySummary] = []

    @staticmethod
    @override
    def async_get_options_flow(config_entry: GitHubRepositoriesConfigEntry) -> GitHubRepositoriesOptionsFlow:  # type: ignore[override]
        """Return the options flow.

        Args:
            config_entry (GitHubRepositoriesConfigEntry): The entry.

        Returns:
            GitHubRepositoriesOptionsFlow: The options flow.

        """
        return GitHubRepositoriesOptionsFlow()

    def _client(self, token: str) -> GitHubClient:
        """Build a short-lived client.

        Args:
            token (str): The token.

        Returns:
            GitHubClient: The client.

        """
        return GitHubClient(async_get_clientsession(self.hass), token)

    async def _async_validate(self, token: str) -> tuple[ViewerIdentity | None, str | None]:
        """Read the account of a token.

        Args:
            token (str): The token.

        Returns:
            tuple[ViewerIdentity | None, str | None]: The account, or the form error.

        """
        try:
            return await self._client(token).async_get_viewer(), None
        except GitHubClientError as err:
            return None, _error_key(err)
        except Exception:  # pylint: disable=broad-exception-caught
            LOGGER.exception("Unexpected error validating the GitHub token")
            return None, "unknown"

    async def _async_list(self, token: str) -> str | None:
        """List the account's repositories into ``self._repositories``.

        Args:
            token (str): The token.

        Returns:
            str | None: The form error or abort reason, ``None`` on success.

        """
        try:
            self._repositories = await self._client(token).async_list_repositories()
        except GitHubClientError as err:
            return _error_key(err)
        except Exception:  # pylint: disable=broad-exception-caught
            LOGGER.exception("Unexpected error listing the GitHub repositories")
            return "unknown"
        return None

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the token and validate it.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The next step.

        """
        errors: dict[str, str] = {}
        if user_input is not None:
            token: str = user_input[CONF_ACCESS_TOKEN]
            viewer, error = await self._async_validate(token)
            if viewer is not None:
                await self.async_set_unique_id(str(viewer.database_id))
                self._abort_if_unique_id_configured()
                error = await self._async_list(token)
                if error is None:
                    self._token, self._viewer = token, viewer
                    return await self.async_step_repositories()
            errors["base"] = error or "unknown"
        return self.async_show_form(step_id="user", data_schema=TOKEN_SCHEMA, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List the repositories with the entry's token, then show the repositories step.

        Args:
            user_input (dict[str, Any] | None): Unused: the step has no form of its own.

        Returns:
            ConfigFlowResult: The repositories step, or an abort.

        """
        entry = self._get_reconfigure_entry()
        error = await self._async_list(entry.data[CONF_ACCESS_TOKEN])
        if error == "invalid_auth":
            return self.async_abort(reason="reauth_required")
        if error is not None:
            return self.async_abort(reason=error)
        return await self.async_step_repositories()

    async def _async_repository_options(self, selected: list[str]) -> list[SelectOptionDict]:
        """Build the options of the repositories selector.

        Args:
            selected (list[str]): Node ids currently followed; those missing from the list are kept as unreachable.

        Returns:
            list[SelectOptionDict]: One option per repository, labels suffixed with translated flags.

        """
        translations = await async_get_translations(self.hass, self.hass.config.language, "selector", [DOMAIN])

        def suffix(key: str) -> str:
            """Translate one label flag.

            Args:
                key (str): The flag key.

            Returns:
                str: The translated flag.

            """
            return translations.get(f"component.{DOMAIN}.selector.repository_label.options.{key}", key)

        options: list[SelectOptionDict] = []
        for repository in self._repositories:
            flags = [
                key
                for key, value in (
                    ("private", repository.is_private),
                    ("archived", repository.is_archived),
                    ("fork", repository.is_fork),
                    ("template", repository.is_template),
                    ("mirror", repository.is_mirror),
                )
                if value
            ]
            label = repository.name
            if flags:
                label = f"{label} ({', '.join(suffix(flag) for flag in flags)})"
            options.append(SelectOptionDict(value=repository.node_id, label=label))

        listed = {repository.node_id for repository in self._repositories}
        known_names = self._known_names()
        options.extend(
            SelectOptionDict(value=node_id, label=f"{known_names.get(node_id, node_id)} ({suffix('unreachable')})")
            for node_id in selected
            if node_id not in listed
        )
        return options

    def _known_names(self) -> dict[str, str]:
        """Return the last known names of the reconfigured entry's repositories.

        Returns:
            dict[str, str]: Node id to name, from the loaded main snapshot (empty when not loaded).

        """
        if self.source != SOURCE_RECONFIGURE:
            return {}
        entry: GitHubRepositoriesConfigEntry = self._get_reconfigure_entry()
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None or runtime.main.snapshot is None:
            return {}
        return {
            node_id: state.repository.name
            for node_id, state in runtime.main.snapshot.repositories.items()
            if state.repository is not None
        }

    async def async_step_repositories(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the repositories to follow and whether to follow new ones.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The created entry, the reloaded entry, or the form.

        """
        listed = [repository.node_id for repository in self._repositories]
        if user_input is not None:
            selected: list[str] = list(user_input.get(CONF_REPOSITORIES, []))
            follow_new = bool(user_input.get(CONF_FOLLOW_NEW, False))
            if self.source == SOURCE_RECONFIGURE:
                return self._async_finish_reconfigure(selected, follow_new, listed)
            if self._viewer is None or self._token is None:  # pragma: no cover - set by the user step
                return self.async_abort(reason="unknown")
            return self.async_create_entry(
                title=self._viewer.login,
                data={
                    CONF_ACCESS_TOKEN: self._token,
                    CONF_REPOSITORIES: selected,
                    CONF_SEEN_REPOSITORIES: listed,
                    CONF_FOLLOW_NEW: follow_new,
                },
                options={CONF_UPDATE_INTERVAL: DEFAULT_UPDATE_INTERVAL, CONF_HIDDEN_WORKFLOWS: {}},
            )

        current: list[str] = []
        follow_new_default = False
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            current = list(entry.data.get(CONF_REPOSITORIES, []))
            follow_new_default = bool(entry.data.get(CONF_FOLLOW_NEW, False))
        options = await self._async_repository_options(current)
        schema = probatio.Schema(
            {
                probatio.Required(CONF_REPOSITORIES, default=current): SelectSelector(
                    SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST, sort=False)
                ),
                probatio.Required(CONF_FOLLOW_NEW, default=follow_new_default): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="repositories", data_schema=schema)

    def _async_finish_reconfigure(self, selected: list[str], follow_new: bool, listed: list[str]) -> ConfigFlowResult:
        """Save the new selection of a reconfigure flow and reload the entry.

        Args:
            selected (list[str]): The followed repositories.
            follow_new (bool): Whether to follow new repositories.
            listed (list[str]): Every repository listed now.

        Returns:
            ConfigFlowResult: The abort that ends the flow after the reload is scheduled.

        """
        entry = self._get_reconfigure_entry()
        seen = list(dict.fromkeys([*entry.data.get(CONF_SEEN_REPOSITORIES, []), *listed]))
        hidden: Mapping[str, list[str]] = entry.options.get(CONF_HIDDEN_WORKFLOWS, {})
        pruned = {node_id: workflows for node_id, workflows in hidden.items() if node_id in selected}
        return self.async_update_reload_and_abort(
            entry,
            data_updates={CONF_REPOSITORIES: selected, CONF_SEEN_REPOSITORIES: seen, CONF_FOLLOW_NEW: follow_new},
            options={**entry.options, CONF_HIDDEN_WORKFLOWS: pruned},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start the reauthentication after GitHub answered 401.

        Args:
            entry_data (Mapping[str, Any]): The entry data.

        Returns:
            ConfigFlowResult: The confirm step.

        """
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a new token of the same account.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The reloaded entry, an abort, or the form.

        """
        errors: dict[str, str] = {}
        if user_input is not None:
            token: str = user_input[CONF_ACCESS_TOKEN]
            viewer, error = await self._async_validate(token)
            if viewer is not None:
                await self.async_set_unique_id(str(viewer.database_id))
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates={CONF_ACCESS_TOKEN: token}
                )
            errors["base"] = error or "unknown"
        return self.async_show_form(step_id="reauth_confirm", data_schema=TOKEN_SCHEMA, errors=errors)


class GitHubRepositoriesOptionsFlow(OptionsFlowWithReload):
    """Change the options from a menu: each step goes back to the menu, "Save" stores every change at once.

    Saving reloads the entry once.

    Attributes:
        _repository (str | None): Node id of the repository being edited.
        _pending (dict[str, Any] | None): The options edited so far, not saved yet.

    """

    def __init__(self) -> None:
        """Start with no repository chosen and nothing edited."""
        self._repository: str | None = None
        self._pending: dict[str, Any] | None = None

    @property
    def _options(self) -> dict[str, Any]:
        """The options as edited so far (the saved ones until a step changes them).

        Returns:
            dict[str, Any]: The pending options.

        """
        if self._pending is None:
            self._pending = dict(self.config_entry.options)
        return self._pending

    async def _async_back_to_menu(self, changes: dict[str, Any]) -> ConfigFlowResult:
        """Keep the changes of a step, then show the menu again.

        Args:
            changes (dict[str, Any]): The options changed by the step.

        Returns:
            ConfigFlowResult: The menu.

        """
        self._options.update(changes)
        return await self.async_step_init()

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store every change made in the menu, once (the entry reloads).

        Args:
            user_input (dict[str, Any] | None): Unused: a menu choice.

        Returns:
            ConfigFlowResult: The saved options.

        """
        return self.async_create_entry(data=self._options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the menu of the options.

        Args:
            user_input (dict[str, Any] | None): Unused: the step is a menu.

        Returns:
            ConfigFlowResult: The menu.

        """
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "interval",
                "hidden_workflows_everywhere",
                "hidden_workflows",
                "branches",
                "branches_repository_choice",
                "ignored_labels",
                "save",
            ],
        )

    async def async_step_ignored_labels(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the labels of the issues and pull requests that never make a repository need attention.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, or the form.

        """
        if user_input is not None:
            return await self._async_back_to_menu(
                {CONF_IGNORED_LABELS: _clean_patterns(user_input.get(CONF_IGNORED_LABELS, []))}
            )
        current = list(self._options.get(CONF_IGNORED_LABELS, DEFAULT_IGNORED_LABELS))
        return self.async_show_form(
            step_id="ignored_labels",
            data_schema=probatio.Schema(
                {probatio.Optional(CONF_IGNORED_LABELS, default=current): _patterns_selector()}
            ),
        )

    async def async_step_branches(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the branches watched for the GitHub Actions of every repository.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, or the form.

        """
        options = self._options
        if user_input is not None:
            return await self._async_back_to_menu({CONF_BRANCHES: _clean_patterns(user_input.get(CONF_BRANCHES, []))})
        return self.async_show_form(
            step_id="branches",
            data_schema=probatio.Schema(
                {probatio.Optional(CONF_BRANCHES, default=list(options.get(CONF_BRANCHES, []))): _patterns_selector()}
            ),
        )

    async def async_step_branches_repository_choice(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the repository whose watched branches replace the global ones.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The next step, an abort, or the form.

        """
        repositories = self._followed_names()
        if repositories is None:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            self._repository = user_input[CONF_REPOSITORY]
            return await self.async_step_branches_repository()
        options = [SelectOptionDict(value=node_id, label=name) for node_id, name in repositories.items()]
        schema = probatio.Schema(
            {
                probatio.Required(CONF_REPOSITORY): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, sort=True)
                )
            }
        )
        return self.async_show_form(step_id="branches_repository_choice", data_schema=schema)

    async def async_step_branches_repository(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the watched branches of one repository; empty to use the global ones.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, an abort, or the form.

        """
        repositories = self._followed_names()
        if repositories is None:
            return self.async_abort(reason="not_loaded")
        node_id = self._repository
        if node_id is None or node_id not in repositories:
            return self.async_abort(reason="not_loaded")
        own: dict[str, list[str]] = dict(self._options.get(CONF_REPOSITORY_BRANCHES, {}))
        if user_input is not None:
            patterns = _clean_patterns(user_input.get(CONF_BRANCHES, []))
            if patterns:
                own[node_id] = patterns
            else:
                own.pop(node_id, None)
            return await self._async_back_to_menu({CONF_REPOSITORY_BRANCHES: own})
        return self.async_show_form(
            step_id="branches_repository",
            data_schema=probatio.Schema(
                {probatio.Optional(CONF_BRANCHES, default=list(own.get(node_id, []))): _patterns_selector()}
            ),
            description_placeholders={"repository": repositories.get(node_id, node_id)},
        )

    def _followed_names(self) -> dict[str, str] | None:
        """Return the followed repositories by node id, with their ``owner/name``.

        Returns:
            dict[str, str] | None: The names; ``None`` when the entry is not loaded.

        """
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return None
        runtime: RuntimeData = entry.runtime_data
        snapshot = runtime.main.snapshot
        names: dict[str, str] = {}
        for node_id in entry.data.get(CONF_REPOSITORIES, []):
            state = snapshot.repositories.get(node_id) if snapshot is not None else None
            names[node_id] = state.repository.name_with_owner if state and state.repository else node_id
        return names

    async def async_step_interval(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the update interval of the main coordinator.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, or the form.

        """
        options = self._options
        if user_input is not None:
            return await self._async_back_to_menu({CONF_UPDATE_INTERVAL: int(user_input[CONF_UPDATE_INTERVAL])})
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_UPDATE_INTERVAL, default=options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_UPDATE_INTERVAL,
                        max=MAX_UPDATE_INTERVAL,
                        step=1,
                        unit_of_measurement=UnitOfTime.MINUTES,
                        mode=NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="interval", data_schema=schema)

    def _workflows_by_repository(self) -> dict[str, tuple[str, tuple[Workflow, ...]]] | None:
        """Return the known workflows of the followed repositories.

        Returns:
            dict[str, tuple[str, tuple[Workflow, ...]]] | None: Node id to its name and workflows, for the
            repositories with at least one workflow; ``None`` when the entry is not loaded.

        """
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return None
        runtime: RuntimeData = entry.runtime_data
        snapshot = runtime.main.snapshot
        result: dict[str, tuple[str, tuple[Workflow, ...]]] = {}
        if snapshot is None:
            return result
        for node_id in entry.data.get(CONF_REPOSITORIES, []):
            state = snapshot.repositories.get(node_id)
            if state is None or state.actions is None or not state.actions.workflows:
                continue
            name = state.repository.name_with_owner if state.repository else node_id
            result[node_id] = (name, state.actions.workflows)
        return result

    async def async_step_hidden_workflows_everywhere(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Hide workflows in every repository, by file, including the repositories followed later.

        Offers the workflow files found in at least two followed repositories (and those already hidden).

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, an abort, or the form.

        """
        repositories = self._workflows_by_repository()
        if repositories is None:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            return await self._async_back_to_menu(
                {CONF_HIDDEN_WORKFLOW_FILES: sorted(set(user_input.get(CONF_HIDDEN_WORKFLOW_FILES, [])))}
            )
        found: dict[str, tuple[str, int]] = {}
        for _, workflows in repositories.values():
            for workflow in workflows:
                name, count = found.get(workflow.path, (workflow.name, 0))
                found[workflow.path] = (name, count + 1)
        current = sorted(self._options.get(CONF_HIDDEN_WORKFLOW_FILES, []))
        offered = sorted({path for path, (_, count) in found.items() if count > 1} | set(current))
        if not offered:
            return self.async_abort(reason="no_common_workflows")
        options = [
            SelectOptionDict(
                value=path,
                label=f"{found[path][0]} ({path}) · {found[path][1]}" if path in found else path,
            )
            for path in offered
        ]
        schema = probatio.Schema(
            {
                probatio.Optional(CONF_HIDDEN_WORKFLOW_FILES, default=current): SelectSelector(
                    SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST, sort=True)
                )
            }
        )
        return self.async_show_form(step_id="hidden_workflows_everywhere", data_schema=schema)

    async def async_step_hidden_workflows(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the repository whose workflows to hide.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The next step, an abort, or the form.

        """
        repositories = self._workflows_by_repository()
        if repositories is None:
            return self.async_abort(reason="not_loaded")
        if not repositories:
            return self.async_abort(reason="no_workflows")
        if user_input is not None:
            self._repository = user_input[CONF_REPOSITORY]
            return await self.async_step_hidden_workflows_repository()
        options = [SelectOptionDict(value=node_id, label=name) for node_id, (name, _) in repositories.items()]
        schema = probatio.Schema(
            {
                probatio.Required(CONF_REPOSITORY): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, sort=True)
                )
            }
        )
        return self.async_show_form(step_id="hidden_workflows", data_schema=schema)

    async def async_step_hidden_workflows_repository(  # pylint: disable=too-many-locals
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the workflows of the repository to hide.

        Args:
            user_input (dict[str, Any] | None): The submitted form.

        Returns:
            ConfigFlowResult: The menu again, an abort, or the form.

        """
        repositories = self._workflows_by_repository()
        if repositories is None:
            return self.async_abort(reason="not_loaded")
        if self._repository not in repositories:
            return self.async_abort(reason="no_workflows")
        node_id = self._repository
        name, workflows = repositories[node_id]
        valid = {str(workflow.id) for workflow in workflows}
        hidden: dict[str, list[str]] = dict(self._options.get(CONF_HIDDEN_WORKFLOWS, {}))
        shown_again: dict[str, list[str]] = dict(self._options.get(CONF_SHOWN_WORKFLOWS, {}))
        files = set(self._options.get(CONF_HIDDEN_WORKFLOW_FILES, []))
        if user_input is not None:
            ticked = {workflow_id for workflow_id in user_input.get(CONF_HIDDEN_WORKFLOWS, []) if workflow_id in valid}
            # A workflow hidden everywhere is shown again here when unticked; another one is hidden here when ticked.
            own = sorted(str(w.id) for w in workflows if str(w.id) in ticked and w.path not in files)
            again = sorted(str(w.id) for w in workflows if str(w.id) not in ticked and w.path in files)
            for mapping, values in ((hidden, own), (shown_again, again)):
                if values:
                    mapping[node_id] = values
                else:
                    mapping.pop(node_id, None)
            return await self._async_back_to_menu({CONF_HIDDEN_WORKFLOWS: hidden, CONF_SHOWN_WORKFLOWS: shown_again})
        options = [
            SelectOptionDict(value=str(workflow.id), label=f"{workflow.name} ({workflow.path})")
            for workflow in workflows
        ]
        again_ids = set(shown_again.get(node_id, []))
        current = [
            str(w.id)
            for w in workflows
            if str(w.id) in hidden.get(node_id, []) or (w.path in files and str(w.id) not in again_ids)
        ]
        schema = probatio.Schema(
            {
                probatio.Required(CONF_HIDDEN_WORKFLOWS, default=current): SelectSelector(
                    SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST, sort=True)
                )
            }
        )
        return self.async_show_form(
            step_id="hidden_workflows_repository", data_schema=schema, description_placeholders={"repository": name}
        )


def _patterns_selector() -> Any:  # pyright: ignore[reportUnknownParameterType]
    """Return the selector of a list of branch patterns (free values: ``main``, ``release/*``, ``v*``, ``*``).

    Returns:
        Any: The selector (Home Assistant's ``SelectSelector`` is generic and untyped).

    """
    return SelectSelector(  # pyright: ignore[reportUnknownVariableType]
        SelectSelectorConfig(options=[], multiple=True, custom_value=True)
    )


def _clean_patterns(values: list[str]) -> list[str]:
    """Return the patterns without blanks or duplicates, in their order.

    Args:
        values (list[str]): The submitted values.

    Returns:
        list[str]: The patterns.

    """
    return list(dict.fromkeys(value.strip() for value in values if str(value).strip()))
