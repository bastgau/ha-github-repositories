# Architecture: GitHub Repositories (v1)

Design of the `github_repositories` custom integration. The specification and the fixed decisions are in [`CLAUDE.md`](../CLAUDE.md); the shared conventions in [`.claude/ha-integration.md`](../.claude/ha-integration.md). The bundled API client is designed in [`design/github-client.md`](design/github-client.md).

Home Assistant APIs were read in the installed `homeassistant==2026.11.2` source; GitHub facts were checked on docs.github.com (December 2026). Anything not verified is marked **(assumption)**.

## 1. Goal and scope

**In (v1)**

- One config entry per GitHub account, the owner of a fine-grained personal access token (`viewer`). Several accounts = several entries.
- Account device: followers, following, public gists, public repositories.
- One device per followed repository: the latest-item sensors and diagnostic counters of the core `github` integration, one sensor per followed GitHub Actions workflow, one global Actions status, one installations sensor per integration domain found in the repository.
- Repository selection in the config flow and the reconfigure flow, with "follow new repositories automatically"; reauthentication; options for the update interval and the per-repository workflows to hide.
- Restart-friendly: cached data served after a restart, no full round of API calls.
- Repair issues for an unreachable repository and for a missing token permission.

**Out (v1), and why**

- Organisation repositories (spec: out of scope).
- Webhooks / event subscriptions (the core integration polls repository events; we do not: the conditional requests below make polling cheap, and an event stream per repository would multiply calls).
- Actions (services): nothing to act on in v1.
- Config subentries per repository (evaluated in §4.5, rejected).
- A binary sensor platform: the global Actions status is an enum sensor (§6.4).
- A rate-limit sensor: the remaining budget is in diagnostics only; add a disabled-by-default diagnostic sensor later if users need it.
- Guarding the options flow against an interval too short for the number of repositories: the budget in §7 shows it is not needed with conditional requests; revisit if users hit the limit.
- Translations other than English: v1 ships English only, but every user-facing string goes through translation keys (`translations/en.json`), so adding a language later is a new file and no code change (§11).

## 2. Module layout

```
custom_components/github_repositories/
├── __init__.py        # async_setup_entry, async_unload_entry, async_remove_entry,
│                      # async_remove_config_entry_device
├── const.py           # DOMAIN, CONF_* keys, defaults, intervals, max ages, chunk size
├── config_flow.py     # GitHubRepositoriesConfigFlow, GitHubRepositoriesOptionsFlow
├── coordinator.py     # MainCoordinator, DailyCoordinator, RuntimeData, GitHubRepositoriesConfigEntry
├── snapshot.py        # MainSnapshot, RepositoryState, ActionsState, DailySnapshot (+ JSON)
├── storage.py         # CacheStore: the per-entry Store of the snapshots
├── lifecycle.py       # registry clean-up, device renames, repair issues
├── entity.py          # AccountEntity, RepositoryEntity base classes (device info, availability)
├── sensor.py          # every entity of v1; PARALLEL_UPDATES = 0
├── repairs.py         # fix flow of the "repository unreachable" issue
├── diagnostics.py     # config entry diagnostics, redacted
├── icons.json
├── manifest.json
├── translations/en.json
└── github_client/     # see design/github-client.md; never imports homeassistant
```

### 2.1 Public signatures of the integration modules

```python
# const.py
DOMAIN = "github_repositories"
CONF_REPOSITORIES = "repositories"            # entry.data: list[str] of followed repository node ids
CONF_SEEN_REPOSITORIES = "seen_repositories"  # entry.data: list[str] of node ids already shown or added
CONF_FOLLOW_NEW = "follow_new_repositories"   # entry.data: bool
CONF_UPDATE_INTERVAL = "update_interval"      # entry.options: int, minutes
CONF_HIDDEN_WORKFLOWS = "hidden_workflows"    # entry.options: dict[str, list[str]] repo node id -> workflow ids
DEFAULT_UPDATE_INTERVAL = 120                 # minutes
MIN_UPDATE_INTERVAL = 15
MAX_UPDATE_INTERVAL = 1440
DAILY_INTERVAL = timedelta(days=1)
MAIN_MAX_AGE = timedelta(hours=6)             # see §5.3
DAILY_MAX_AGE = timedelta(days=7)
STORAGE_VERSION = 1
```

```python
# coordinator.py
type GitHubRepositoriesConfigEntry = ConfigEntry[RuntimeData]

@dataclass
class RuntimeData:
    client: GitHubClient
    main: MainCoordinator
    daily: DailyCoordinator
    store: CacheStore
    account_device_id: str

class MainCoordinator(DataUpdateCoordinator[MainSnapshot]):
    def __init__(self, hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry,
                 client: GitHubClient, store: CacheStore) -> None: ...
    async def async_restore(self, snapshot: MainSnapshot | None) -> None:  # setup only, §5.2
    async def _async_update_data(self) -> MainSnapshot: ...

class DailyCoordinator(DataUpdateCoordinator[DailySnapshot]):
    def __init__(self, hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry,
                 client: GitHubClient, analytics: AnalyticsClient, store: CacheStore) -> None: ...
    async def async_restore(self, snapshot: DailySnapshot | None) -> None: ...
    async def _async_update_data(self) -> DailySnapshot: ...
```

```python
# snapshot.py  (integration-side state, built from the client models)
@dataclass(frozen=True, slots=True, kw_only=True)
class ActionsState:
    workflows: tuple[Workflow, ...]               # last successful list, deleted ones excluded
    latest_runs: dict[int, WorkflowRun]           # workflow id -> latest run on the default branch
    runs_truncated: bool
    workflows_etag: str | None
    runs_etag: str | None
    workflow_run_etags: dict[int, str]            # fallback calls (design/github-client.md §5.3)

@dataclass(frozen=True, slots=True, kw_only=True)
class RepositoryState:
    repository: Repository | None                 # last good data; None if never fetched
    unreachable: Unreachable | None               # set when the last answer said so
    actions: ActionsState | None                  # None = never fetched successfully
    actions_error: str | None                     # last Actions failure, for diagnostics

@dataclass(frozen=True, slots=True, kw_only=True)
class MainSnapshot:
    fetched_at: datetime                          # UTC, time of the last successful refresh
    viewer: Viewer
    repositories: dict[str, RepositoryState]      # followed repositories only, by node id

@dataclass(frozen=True, slots=True, kw_only=True)
class DailySnapshot:
    fetched_at: datetime
    domains: dict[str, frozenset[str]]            # repo node id -> domains; absent = never fetched
    installations: dict[str, Installations] | None  # the whole analytics file (saved in its own Store); None = never fetched
    installations_fetched_at: datetime | None

def main_snapshot_to_json(snapshot: MainSnapshot) -> dict[str, Any]: ...
def main_snapshot_from_json(data: Mapping[str, Any]) -> MainSnapshot: ...
def daily_snapshot_to_json(snapshot: DailySnapshot) -> dict[str, Any]: ...
def daily_snapshot_from_json(data: Mapping[str, Any]) -> DailySnapshot: ...
```

```python
# storage.py
class CacheStore:
    """One Store per config entry, key f"{DOMAIN}.{entry_id}", atomic writes."""
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None: ...
    async def async_load(self) -> tuple[MainSnapshot | None, DailySnapshot | None]: ...
    @callback
    def async_schedule_save(self, main: MainSnapshot | None, daily: DailySnapshot | None) -> None: ...
    async def async_flush(self) -> None: ...       # called in async_unload_entry
    async def async_remove(self) -> None: ...      # called in async_remove_entry

class AnalyticsStore:
    """The whole analytics file, key f"{DOMAIN}.{entry_id}.analytics", saved once per download."""
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None: ...
    async def async_load(self) -> tuple[datetime, dict[str, Installations]] | None: ...
    async def async_save(self, fetched_at: datetime, integrations: dict[str, Installations]) -> None: ...
    async def async_remove(self) -> None: ...      # called in async_remove_entry
```

The Store subclass overrides `_async_migrate_func` to return an empty payload: the Store is a cache, a format change simply costs one refresh. A payload that fails to deserialise is treated the same way (logged at debug, `None` returned).

```python
# lifecycle.py
@callback
def async_sync_registries(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Remove the devices and entities the current choices and data no longer justify (§8)."""
@callback
def async_sync_repository_devices(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Update the name and URL of repository devices after a rename."""
@callback
def async_sync_issues(hass: HomeAssistant, entry: GitHubRepositoriesConfigEntry) -> None:
    """Create or delete the repair issues from the main snapshot (§8.3)."""
```

## 3. Stored state

The rule: **what the user chose lives in the config entry; the Store is a disposable cache.** Losing the Store file costs one refresh, never a choice.

| What                                 | Where                                                                                     | Why                                                                                     |
| ------------------------------------ | ----------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Token                                | `entry.data[access_token]`                                                                | credential; replaced by reauth                                                          |
| Followed repositories (node ids)     | `entry.data[repositories]`                                                                | user choice, written by the config / reconfigure flows and by "follow new repositories" |
| Repositories already seen (node ids) | `entry.data[seen_repositories]`                                                           | must change atomically with the selection (one `async_update_entry`)                    |
| Follow new repositories              | `entry.data[follow_new_repositories]`                                                     | user choice, set in the same form as the selection                                      |
| Unticked repositories                | derived: `seen − repositories`                                                            | storing it would duplicate information that can disagree                                |
| Update interval                      | `entry.options[update_interval]`                                                          | option                                                                                  |
| Hidden workflows                     | `entry.options[hidden_workflows]` = `{repo_node_id: [workflow_id, ...]}` (ids as strings) | option per repository                                                                   |
| Last good main data, ETags           | Store `main`                                                                              | restart cache                                                                           |
| Whole analytics file                 | Store `analytics` (separate file)                                                         | resolve a newly followed repository without a download                                  |
| Manifests' domains                   | Store `daily`                                                                             | restart cache of the daily coordinator                                                  |

Store payload (version 1):

```json
{
  "main":  { "fetched_at": "...", "viewer": {...}, "repositories": { "<node_id>": {...RepositoryState...} } },
  "daily": { "fetched_at": "...", "domains": { "<node_id>": ["domain_a"] }, "installations_fetched_at": "..." }
}
```

Analytics Store payload (version 1, its own file `github_repositories.<entry_id>.analytics`):

```json
{
  "fetched_at": "...",
  "integrations": {
    "<domain>": { "total": 12, "versions": { "1.2.0": 10 } },
    "...": "every entry of the file"
  }
}
```

**Analytics cache: the whole file (user decision).** The whole `custom_integrations.json` (about 780 KB in December 2026) is kept on disk, in a Store of its own so the main Store stays small and is not rewritten with it. Reason: a newly followed repository (reconfigure or "follow new repositories") is resolved against the cached file, with no download; only its `manifest.json` files are fetched. The file itself is downloaded once a day by the daily coordinator, or at startup when the cache is older than 24 h. The installations sensors read their domain from this cache.

Saving: `async_schedule_save` uses `Store.async_delay_save(..., delay=10)` after each successful refresh of either coordinator; `async_unload_entry` calls `async_flush` (a final `async_save`), since the delayed write is tied to Home Assistant's stop, not to an entry reload. `async_remove_entry` calls `async_remove`.

## 4. Config flow

`GitHubRepositoriesConfigFlow(ConfigFlow, domain=DOMAIN)`, `VERSION = 1`, `MINOR_VERSION = 1`. Schemas use `probatio` and selectors. Each step builds a short-lived `GitHubClient` with `async_get_clientsession(hass)`.

### 4.1 `user`

- Field: `access_token`, `TextSelector(type=PASSWORD)`.
- Validation: `client.async_get_viewer()`. Errors on the form: `invalid_auth` (401), `cannot_connect` (connection), `rate_limited`, `unknown` (anything else, logged with `exception`).
- `await self.async_set_unique_id(str(viewer.database_id))`, then `self._abort_if_unique_id_configured()` (abort `already_configured`). The numeric user id survives a login rename.
- Then `client.async_list_repositories()` (same error handling) and go to `repositories`.

### 4.2 `repositories` (creation and reconfigure)

- `repositories`: `SelectSelector(SelectSelectorConfig(options=[...], multiple=True, mode=LIST, sort=False))`; options are `{"value": node_id, "label": name}` in the order of the list (by name), the label suffixed with a translated "(private)", "(archived)" or "(fork)" as applicable. Default: the current selection on reconfigure, empty on creation.
- `follow_new_repositories`: `BooleanSelector()`, default the current value on reconfigure, `False` on creation.
- **Followed repositories that are no longer in the list** (unreachable) are added as options labelled "(unreachable)" and stay ticked by default. `SelectSelector` rejects values that are not options (checked in `helpers/selector.py`), so without this a reconfigure would silently untick them.
- Zero repositories is accepted (the account device alone is still useful, and "follow new" may add some later).
- Creation: `async_create_entry(title=viewer.login, data={access_token, repositories, seen_repositories: every listed id, follow_new_repositories}, options={update_interval: DEFAULT_UPDATE_INTERVAL, hidden_workflows: {}})`.

### 4.3 `reconfigure`

`async_step_reconfigure` fetches the list with the entry's token, then shows the same `repositories` step (same `step_id`, same translations). On submit:

- `seen = entry.data[seen] ∪ every listed id`;
- `hidden_workflows` pruned of unticked repositories;
- `return self.async_update_reload_and_abort(entry, data_updates={repositories, seen_repositories, follow_new_repositories}, options={**entry.options, hidden_workflows: pruned})`.

The reload removes the unticked devices (§8) and costs no API call for repositories already in the cache (§5.2). A 401 while listing aborts with `reauth_required` text inviting the user to re-authenticate.

### 4.4 `reauth` / `reauth_confirm`

- Started by `ConfigEntryAuthFailed` (any 401).
- Field `access_token`; validate with `async_get_viewer()` (same form errors as `user`).
- `await self.async_set_unique_id(str(viewer.database_id))`; `self._abort_if_unique_id_mismatch(reason="wrong_account")`: the new token must belong to the same account.
- `return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates={access_token: token})`.

### 4.5 Options flow — and where the workflows blocklist lives

`GitHubRepositoriesOptionsFlow(OptionsFlowWithReload)`: every saved change reloads the entry, which is free thanks to the cache. The integration registers **no** update listener (`OptionsFlowWithReload` and `async_update_reload_and_abort` both refuse to run with one, checked in `config_entries.py`).

- `init`: `async_show_menu(menu_options=["interval", "hidden_workflows"])`.
- `interval`: `update_interval`, `NumberSelector(min=15, max=1440, step=1, unit="min", mode=BOX)` → `async_create_entry(data={**options, update_interval})`.
- `hidden_workflows` (step 1): a single `SelectSelector` of the followed repositories that have at least one known workflow (from `entry.runtime_data.main.data`); aborts `not_loaded` if the entry is not loaded, `no_workflows` if no repository has workflows.
- `hidden_workflows_repository` (step 2): `SelectSelector(multiple=True)` of that repository's workflows (`label = "{name} ({path})"`, `value = str(id)`), default the current hidden ones → `async_create_entry(data={**options, hidden_workflows: {..., repo: selected}})`. Ids of workflows no longer listed are dropped on save.

**Evaluated alternative: one config subentry per repository** (supported in 2026.11.2: `async_get_supported_subentry_types`, `ConfigSubentryFlow` with `user` and `reconfigure` sources; the core `github` integration itself uses subentries per repository). Rejected because:

1. The fixed decisions make the repository selection a multi-select in the config and reconfigure flows, plus automatic following. Subentries would add a second way to add and delete repositories (the subentry "+" button and its delete button), to keep in sync with `entry.data[repositories]` and `seen_repositories`: two sources of truth for the same choice.
2. "Follow new repositories" would have to create subentries programmatically (`async_add_subentry`), and a subentry `user` flow would have to exist anyway for the "+" button.
3. The only per-repository option in v1 is the blocklist; a two-step options menu covers it with less code.

Revisit if per-repository options multiply in a later version.

## 5. Coordinators and data flow

### 5.1 Setup sequence (`async_setup_entry`)

1. Build `GitHubClient(async_get_clientsession(hass), token)` and `AnalyticsClient(session)`.
2. `CacheStore.async_load()` → `(main, daily)` snapshots or `None`.
3. `await main.async_restore(main_snapshot)` (§5.2). May raise `ConfigEntryNotReady` or `ConfigEntryAuthFailed`.
4. Register the account device with `dr.async_get(hass).async_get_or_create(config_entry_id=..., identifiers={(DOMAIN, viewer.node_id)}, name=viewer.login, manufacturer="GitHub", model="Account", entry_type=DeviceEntryType.SERVICE, configuration_url=viewer.url)`; keep its `id` for repository devices' `via_device_id` (the `via_device` tuple is deprecated in 2026.11.2, removal planned in 2027.8, checked in `device_registry.py`).
5. `await daily.async_restore(daily_snapshot)` — never blocks setup on the network (§5.4).
6. `entry.runtime_data = RuntimeData(...)`.
7. Permanent listeners: `entry.async_on_unload(main.async_add_listener(_on_main_update))` and the same for `daily`. They keep both timers running even if every entity is disabled, and they run `lifecycle.async_sync_*` and the Store save after each update.
8. `lifecycle.async_sync_registries` (removes what the current choices exclude, e.g. after a reconfigure).
9. `await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])`.

`async_unload_entry`: `await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)` then `await store.async_flush()`; returns `None`. `async_remove_entry`: `await CacheStore(hass, entry.entry_id).async_remove()`.

### 5.2 Main coordinator

- `update_interval = timedelta(minutes=entry.options[update_interval])`. Default 120 min, minimum 15, maximum 1,440 (user decision).
- **Restore (`async_restore`)**, with `age = now − snapshot.fetched_at`:
  - snapshot present, `age < update_interval`, and every followed repository present in it → `async_set_updated_data(snapshot)` after setting `self.update_interval = update_interval − age`. No API call. The first scheduled refresh therefore happens at `fetched_at + interval`, not `now + interval`.
  - otherwise → `await self.async_config_entry_first_refresh()`. On `ConfigEntryNotReady`, if a snapshot exists and `age < MAIN_MAX_AGE`, serve it (`async_set_updated_data`) instead of failing setup; the timer retries at the normal interval. `ConfigEntryAuthFailed` always propagates (reauth).
  - `_async_update_data` starts with `self.update_interval = configured_interval`, which restores the normal cadence after the shortened first wait (the property is public; `_schedule_refresh` reads it after the refresh).
- **Refresh (`_async_update_data`)**:
  1. `ids = entry.data[repositories]`; `overview = await client.async_get_overview(ids)`.
  2. If `follow_new_repositories`: `listed = await client.async_list_repositories()`; `new = {r.node_id for r in listed} − seen`. If `new`: `hass.config_entries.async_update_entry(entry, data={**data, repositories: ids + new, seen_repositories: seen + new})` (no reload: no update listener), fetch `async_get_overview(new)` and merge, then `hass.async_create_task(daily.async_request_refresh())` for their manifests. With the option off, nothing is listed and `seen` is untouched; turning it on happens in the reconfigure form, which marks every listed repository as seen, so only repositories created afterwards are added.
  3. For each reachable followed repository with a default branch (bounded concurrency in the client): `async_list_workflows(etag)` then `async_get_branch_runs(branch, etag)`, then `async_get_latest_workflow_run` only for followed workflows missing from a truncated page. `304` keeps the previous `ActionsState` part. A per-repository `GitHubPermissionError`, `GitHubNotFoundError`, `GitHubConnectionError` or `GitHubResponseError` keeps the previous `ActionsState` and records `actions_error`; it does not fail the refresh.
  4. Build `MainSnapshot(fetched_at=utcnow(), ...)`: a repository answered `Unreachable` keeps its previous `repository` data and gets `unreachable` set; a repository that answered clears it.
  5. Return the snapshot. The permanent listener then saves the Store, renames devices, syncs issues and registries.
- `GitHubAuthenticationError` anywhere → `ConfigEntryAuthFailed` (translated). `GitHubRateLimitError` anywhere → `UpdateFailed(translation_key="rate_limited", retry_after=err.retry_after)` and the whole refresh is discarded (the previous snapshot stays). `GitHubConnectionError` / `GitHubResponseError` on the GraphQL calls → `UpdateFailed` (translated).

### 5.3 Staleness

- Entities show the cached data while it is younger than **the update interval plus `MAIN_MAX_AGE` (6 h)** (main; see §15.10) or **`DAILY_MAX_AGE` = 7 days** (installations). Past that, they are unavailable. Rationale: counters and latest items barely move in hours, but an Actions status older than a few hours is misleading; installations are a daily statistic.
- Availability therefore does **not** follow `coordinator.last_update_success` (the default of `CoordinatorEntity`): a failed refresh logs (once, by the coordinator) and keeps showing the cached data until the max age. This is a deliberate deviation from the quality-scale rule `entity-unavailable`, required by the restart and fall-back default of the template.
- The coordinator notifies listeners on the first failure only (consecutive failures return early, checked in `update_coordinator.py`), so each coordinator also arms a one-shot `async_call_later` at `fetched_at + max_age` that calls `async_update_listeners()`; re-armed after every success and at restore, cancelled on unload. Nothing time-dependent lives only in memory.

### 5.4 Daily coordinator

- `update_interval = 24 h`, `fetched_at`-anchored like the main one.
- **Restore**: snapshot present, `age < 24 h` and `domains` known for every followed repository → served, no call. Otherwise a background refresh: `entry.async_create_background_task(hass, daily.async_refresh(), "daily refresh")`; installations sensors appear when it completes (dynamic entities, §6.6). A failure keeps the cached snapshot (if `age < DAILY_MAX_AGE`) and the next attempt is the normal timer.
  - **"Also run at startup" (agreed with the user)**: at startup the daily coordinator runs only when its cache is older than 24 h or does not cover every followed repository.
- **Refresh**:
  1. `domains_result = await client.async_get_integration_domains(followed)`; per repository, an `IntegrationDomains` replaces the cached set, an `Unreachable` keeps the previous one.
  2. When the analytics cache is older than 24 h: `all_installations = await analytics.async_get_installations()`, saved whole in the `analytics` Store. Otherwise the cached file is used as is. On `AnalyticsError`, keep the cached file and its `fetched_at` (the refresh still succeeds for the domains part).
  3. Return `DailySnapshot`.
- Also requested when a repository is added: by the reconfigure flow (the reload's restore finds an uncovered repository) and by "follow new repositories" (explicit `async_request_refresh`). Such a refresh fetches the new repositories' `manifest.json` files and resolves their domains against the cached analytics file: no download unless that cache is older than 24 h.
- 401 → `ConfigEntryAuthFailed`; rate limit → `UpdateFailed(retry_after)`.

### 5.5 How data reaches the entities

Entities read `coordinator.data` (a `MainSnapshot` or `DailySnapshot`) through small pure functions of the entity descriptions; nothing is copied into entity attributes at construction except identifiers. `_handle_coordinator_update` writes the state; values are recomputed from the snapshot and the current time.

## 6. Entities

Platform `sensor` only. `PARALLEL_UPDATES = 0`. All entities: `_attr_has_entity_name = True`, `translation_key`, `_attr_attribution = "Data provided by GitHub"`. Unique ids are prefixed with GitHub node ids, so renames keep entities and history.

### 6.1 Devices

| Device     | Identifiers                    | Name                                                    | Other                                                                                                                                      |
| ---------- | ------------------------------ | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Account    | `(DOMAIN, viewer.node_id)`     | `login`                                                 | manufacturer `GitHub`, model `Account`, `entry_type=SERVICE`, `configuration_url` = profile URL                                            |
| Repository | `(DOMAIN, repository.node_id)` | `owner/name` (`nameWithOwner`, as the core integration) | manufacturer `GitHub`, model `Repository`, `entry_type=SERVICE`, `configuration_url` = repository URL, `via_device_id` = account device id |

After a rename, `lifecycle.async_sync_repository_devices` updates `name` and `configuration_url` with `DeviceRegistry.async_update_device` (the user's `name_by_user` is untouched).

### 6.2 Account sensors (main coordinator)

| Key / translation_key | State                        | state_class | Category | Enabled |
| --------------------- | ---------------------------- | ----------- | -------- | ------- |
| `followers`           | `viewer.followers`           | measurement | —        | yes     |
| `following`           | `viewer.following`           | measurement | —        | yes     |
| `public_gists`        | `viewer.public_gists`        | measurement | —        | yes     |
| `public_repositories` | `viewer.public_repositories` | measurement | —        | yes     |

unique*id `f"{viewer.node_id}*{key}"`. Enabled by default (user decision; the core integration disables them).

### 6.3 Repository sensors (main coordinator)

unique*id `f"{repo_node_id}*{key}"`. Text states truncated to 255 characters. When the item does not exist (no release, no open issue…), the state is `None` (unknown) rather than unavailable.

| Key                        | State                  | Attributes      | state_class      | Category   |
| -------------------------- | ---------------------- | --------------- | ---------------- | ---------- |
| `latest_commit`            | message headline       | `sha`, `url`    | —                | —          |
| `latest_discussion`        | title                  | `number`, `url` | —                | —          |
| `latest_issue`             | title (newest open)    | `number`, `url` | —                | —          |
| `latest_pull_request`      | title (newest open)    | `number`, `url` | —                | —          |
| `latest_release`           | name, else tag         | `tag`, `url`    | —                | —          |
| `latest_tag`               | tag name               | `url`           | —                | —          |
| `stars`                    | int                    | —               | measurement      | diagnostic |
| `forks`                    | int                    | —               | measurement      | diagnostic |
| `watchers`                 | int                    | —               | measurement      | diagnostic |
| `open_issues`              | int                    | —               | measurement      | diagnostic |
| `open_pull_requests`       | int                    | —               | measurement      | diagnostic |
| `merged_pull_requests`     | int                    | —               | total            | diagnostic |
| `discussions`              | int                    | —               | measurement      | diagnostic |
| `latest_release_downloads` | int (first 100 assets) | —               | total_increasing | diagnostic |
| `downloads_total`          | int (every release)    | —               | total            | diagnostic |

All enabled by default, as in the core integration.

**Repository type, archive status and visibility** (user decision: archived and forked repositories are listed like the others; type, archive status and visibility are three separate sensors):

| Key               | State                                        | Category   |
| ----------------- | -------------------------------------------- | ---------- |
| `repository_type` | enum: `source`, `fork`, `template`, `mirror` | diagnostic |
| `archive_status`  | enum: `active`, `archived`                   | diagnostic |
| `visibility`      | enum: `public`, `private`                    | diagnostic |

All three: `device_class=SensorDeviceClass.ENUM`, no attributes. `repository_type` priority when several flags are set: `fork` > `mirror` > `template` > `source`. Enum sensors rather than binary sensors, to keep the platform `sensor` only (§1). GraphQL fields: `isFork`, `isMirror`, `isTemplate`, `isArchived`, `isPrivate` (`isMirror` and `isTemplate` to confirm against the schema).

### 6.4 GitHub Actions (main coordinator)

**Workflow sensor**, one per followed workflow (known in a successful list, not hidden):

- unique*id `f"{repo_node_id}\_workflow*{workflow.id}"`; `translation_key="workflow"`; `\_attr_name = workflow.name` (the name comes from the source; HA allows a source-provided name).
- `device_class=SensorDeviceClass.ENUM`; `options` = `queued, in_progress, waiting, requested, pending, success, failure, cancelled, skipped, timed_out, action_required, neutral, stale, startup_failure`. State = `conclusion` if `status == "completed"`, else `status`; `None` if the workflow has no run on the default branch or GitHub returns a value outside `options` (logged once at debug: an enum sensor rejects unknown values).
- Attributes: `workflow_path`, `workflow_state` (`active`, `disabled_manually`…), `run_number`, `run_url`, `event`, `head_sha`, `run_started_at`, `run_updated_at`. Small and bounded.
- Icons per state in `icons.json`.

**Global Actions status**, one per repository that has at least one followed workflow:

- unique_id `f"{repo_node_id}_actions_status"`; `translation_key="actions_status"`.
- **Recommendation: an enum sensor, not a binary sensor.** States: `failure` if any followed workflow's latest run concluded `failure`, `timed_out` or `startup_failure`; else `in_progress` if any is `queued`, `in_progress`, `waiting`, `requested` or `pending`; else `success`. `None` when no followed workflow has a run. A `problem` binary sensor would lose "running", which is what a dashboard most often shows; automations still use a single `state == failure` condition. `cancelled`, `skipped`, `neutral`, `stale` and `action_required` do not count as failure (user decision): they neither raise `failure` nor `in_progress`.
- Attributes: `failing_workflows`, `running_workflows` (lists of workflow names, bounded by the workflow count).

### 6.5 Installations (daily coordinator)

One sensor per domain `d` such that `d ∈ domains[repo]` and `d ∈ installations` (a key of `custom_integrations.json`).

- unique*id `f"{repo_node_id}\_installations*{d}"`; `translation_key="installations"`, `translation_placeholders={"domain": d}` → name "Installations {domain}".
- State `total`; `state_class=measurement` (counts go up and down); no unit.
- Attributes: `domain`, `versions` (`{version: count}`, sorted by count descending; keys are version strings from the source). `_unrecorded_attributes = frozenset({"versions"})` as a class attribute: popular integrations have dozens of versions, which would bloat the recorder.

### 6.6 Dynamic entities

`sensor.async_setup_entry` creates the entities justified by the current snapshots and registers, on each coordinator, a listener that compares the justified unique ids with the ones already added and calls `async_add_entities` for the new ones (new repository through "follow new", new workflow, new domain). Removal is never done here: it is the job of `lifecycle.async_sync_registries` (§8), so the guard lives in one place.

### 6.7 Availability (base classes in `entity.py`)

- Account sensors: snapshot younger than `MAIN_MAX_AGE`.
- Repository sensors: the above, and the repository has data and is not `unreachable`.
- Workflow and global status: the above, and `ActionsState` is known.
- Installations: daily snapshot younger than `DAILY_MAX_AGE` and the domain present.

## 7. Rate-limit budget

Per main refresh, for **N** followed repositories:

- GraphQL: `ceil(N/50)` overview calls of about 4 points, plus `ceil(total/100)` 1-point list calls when "follow new" is on. For N = 100 at the 15 min minimum: about 4 × 10 = 40 points per hour out of 5,000 (separate budget from REST).
- REST: 2 conditional calls per repository (workflows + branch runs), plus rare fallback calls.

| N   | Interval | REST calls per hour, worst case (no `304`) |
| --- | -------- | ------------------------------------------ |
| 20  | 120 min  | 20                                         |
| 50  | 120 min  | 50                                         |
| 50  | 15 min   | 400                                        |
| 200 | 15 min   | 1,600                                      |

With conditional requests, an unchanged workflow list or run page answers `304`, which does not count against the primary limit (verified); an idle account then costs close to zero REST calls. Whether these endpoints' `etag`s are stable is an assumption to confirm (design/github-client.md §5). The per-workflow alternative (`1 + W` calls per repository) was rejected: it grows with the number of workflows. Daily coordinator: 2 GraphQL calls per 50 repositories and one analytics download per day. ETags are persisted in the Store, so the first refresh after a restart is also conditional.

## 8. Lifecycle and the removal guard

### 8.1 What justifies an entity or a device

`async_sync_registries` runs after setup and after each successful refresh of either coordinator. It computes the justified sets and removes every device / entity of the entry outside them:

- **Repository devices**: node id in `entry.data[repositories]`. Not justified → `DeviceRegistry.async_remove_device(device.id)` (its entities go with it; `remove_config_entry_id` is deprecated in 2026.11.2). The account device is always justified.
- **Workflow entities** of a repository: removed only if the repository's `ActionsState` is not `None` (a successful answer exists) **and** the workflow is either hidden or absent from `ActionsState.workflows`. With `ActionsState is None` (never fetched successfully, e.g. Store lost and the first call failed) nothing is removed.
- **Global status**: removed only if `ActionsState` is not `None` and no followed workflow remains.
- **Installations entities**: removed only if `domains[repo]` is known (a successful answer for that repository) and `installations` is not `None`, and the domain is absent from either.
- **Repository sensors** follow their device.

Because each per-repository part of the snapshot is replaced only by a successful answer, "absent from the snapshot" always means "absent from a successful answer": a network error, a rate limit, a 403/404 on Actions or an unparseable manifest never removes anything.

### 8.2 Events (fixed decisions)

| Event                                          | Path                                                                    |
| ---------------------------------------------- | ----------------------------------------------------------------------- |
| Repository unticked                            | reconfigure → reload → `async_sync_registries` removes the device       |
| Workflow hidden                                | options → reload → removes the entity                                   |
| Workflow deleted on GitHub                     | entity unavailable, never removed (user decision, §15.14)               |
| Domain or `manifest.json` gone                 | entity unavailable, never removed (user decision, §15.14)               |
| Domain no longer in `custom_integrations.json` | successful download without it → removed (rule "created only if a key") |
| Repository unreachable                         | entities unavailable, repair issue; nothing removed                     |

`async_remove_config_entry_device` returns `True` only for a repository device that is no longer followed (a leftover); `False` for the account device and followed repositories (the user unticks them in the reconfigure flow).

### 8.3 Repair issues

Created with `ir.async_create_issue(..., config_entry_id=entry.entry_id)`, so Home Assistant deletes them with the entry.

- `repository_unreachable` — issue id `f"repository_unreachable_{entry.entry_id}_{node_id}"`, severity warning, placeholders `repository` (last known name). Created when the repository answers `NOT_FOUND`/`ERROR`; deleted when it answers again or is unticked. **Fixable**: `repairs.py` returns a `ConfirmRepairFlow` subclass whose confirm step removes the repository from `entry.data[repositories]` (it stays in `seen`, so it never comes back) and schedules a reload.
- `missing_permission` — issue id `f"missing_permission_{entry.entry_id}"`, not fixable, placeholders `permission` and `repositories`. Created when GraphQL answers `FORBIDDEN` for a repository or Actions answers 403; deleted after a refresh with no such error. Explains how to edit the token's permissions.

## 9. Error handling summary

| Where                  | Condition                                | Raised                                                                    | User sees                                             |
| ---------------------- | ---------------------------------------- | ------------------------------------------------------------------------- | ----------------------------------------------------- |
| Config / reauth flow   | 401 / connection / rate limit / other    | form error `invalid_auth` / `cannot_connect` / `rate_limited` / `unknown` | message on the form                                   |
| Reauth flow            | other account                            | abort `wrong_account`                                                     | abort message                                         |
| Setup, no usable cache | connection, rate limit                   | `ConfigEntryNotReady` (via first refresh, `retry_after` passed on)        | entry "retrying setup"                                |
| Any refresh            | 401                                      | `ConfigEntryAuthFailed`                                                   | reauth notification                                   |
| Any refresh            | rate limit                               | `UpdateFailed(retry_after=…)`                                             | one log line; cached data kept                        |
| Main refresh           | GraphQL connection / unexpected response | `UpdateFailed`                                                            | one log line; cached data kept                        |
| Main refresh           | one repository unreachable               | none (partial)                                                            | that device unavailable + repair issue                |
| Main refresh           | Actions failure for one repository       | none (partial)                                                            | that repository's Actions entities keep cached values |
| Daily refresh          | analytics download fails                 | none (partial)                                                            | installations keep cached values                      |
| Any                    | cache older than the max age             | —                                                                         | entities unavailable                                  |

Exceptions raised to Home Assistant carry `translation_domain=DOMAIN` and a `translation_key` (rule `exception-translations`). The coordinators log nothing themselves for expected failures; `DataUpdateCoordinator` logs the first failure and the recovery (rule `log-when-unavailable`).

Deliberate deviation: **`test-before-setup`** is satisfied only when the cache is stale; with a fresh cache setup makes no call, so an expired token surfaces at the next refresh (reauth starts then). This is the restart default of the template.

## 10. Diagnostics

`async_get_config_entry_diagnostics` returns `async_redact_data` of:

- `entry`: `data` and `options` (token redacted; node ids kept);
- `main`: `fetched_at`, viewer counters, per repository `{node_id, is_private, is_archived, has_data, unreachable, actions_error, workflow_count, latest_runs}`;
- `daily`: `fetched_at`, `installations_fetched_at`, domains per repository, installation totals;
- `rate_limits` from the client, `last_update_success` and `last_exception` of each coordinator.

Redacted keys: `access_token`, `login`, `name`, `name_with_owner`, `url`, `run_url`, `title`, `message_headline`. Diagnostics are attached to public issues; private repository names must not leak.

## 11. Translations, icons, manifest

`translations/en.json` (custom integrations ship translations directly; there is no `strings.json` build step). **English only in v1, translation-ready**: no user-facing string in Python (names, errors, issues, selector labels all use translation keys), so a later `translations/fr.json` needs no code change:

- `config.step`: `user` (`access_token`, with a description linking to token creation and the required permissions), `repositories` (`repositories`, `follow_new_repositories`), `reauth_confirm`; `config.error`: `invalid_auth`, `cannot_connect`, `rate_limited`, `unknown`; `config.abort`: `already_configured`, `wrong_account`, `reauth_successful`, `reconfigure_successful`, `reauth_required`.
- `options.step`: `init` (menu `interval`, `hidden_workflows`), `interval`, `hidden_workflows`, `hidden_workflows_repository`; `options.abort`: `not_loaded`, `no_workflows`.
- `selector.repository_label.options`: label suffixes `private`, `archived`, `fork`, `template`, `mirror`, `unreachable`. The labels are dynamic (repository names), so a selector `translation_key` cannot translate them; the flow loads the suffixes with `homeassistant.helpers.translation.async_get_translations(hass, hass.config.language, "selector", [DOMAIN])` (server language, the best a backend-built label can do).
- `entity.sensor`: every key of §6 with its name; `workflow.state` and `actions_status.state` for each enum value; `installations` name `"Installations {domain}"`; `repository_type.state`, `archive_status.state` and `visibility.state` for each enum value; attribute names.
- `exceptions`: `auth_failed`, `rate_limited`, `cannot_connect`, `unexpected_response`.
- `issues`: `repository_unreachable` (with `fix_flow.step.confirm`), `missing_permission`.

`icons.json`: an icon per sensor `translation_key`, state icons for `workflow` and `actions_status` (rule `icon-translations`).

`manifest.json` changes: `"config_flow": true`; keep `"iot_class": "cloud_polling"`, `"integration_type": "service"`, `"requirements": []` (HA's shared aiohttp session; no third-party GitHub library — the core integration's `aiogithubapi` does not do the batched `nodes(ids:)` query and would add a pinned dependency for little). No `single_config_entry`: one entry per account.

## 12. Test plan

Coverage floor 95 % in each scope (`scripts/test`).

**Client scope** (`tests/github_repositories/github_client`, no Home Assistant): see [design/github-client.md §9](design/github-client.md#9-client-test-plan-testsgithub_repositoriesgithub_client-no-home-assistant).

**Integration scope** (`tests/`, `pytest-homeassistant`, the client classes patched where `__init__.py` and `config_flow.py` import them; fixtures built from the client models; time controlled with `freezer`):

- Config flow: happy path (entry data, options, unique id, title); each form error with recovery; `already_configured`; zero repositories; labels and order of options.
- Reconfigure: preselection; unreachable followed repository kept as an option; `seen` union; hidden workflows pruned; reload removes the unticked device.
- Reauth: success; `wrong_account`; form errors.
- Options: interval saved and reload; hidden workflows two-step path; `not_loaded`, `no_workflows`; hidden workflow entity removed after the reload.
- Setup / restart: fresh cache → no client call and first refresh at `fetched_at + interval`; stale cache → refresh; stale cache and failure within `MAIN_MAX_AGE` → setup succeeds with cached data; beyond → `ConfigEntryNotReady`; no cache and failure → `ConfigEntryNotReady`; 401 at first refresh → reauth flow started; cache missing a followed repository → refresh; Store version mismatch or corrupt payload → treated as no cache.
- Staleness: entities available with a failed refresh before the max age, unavailable after it (timer fires without another refresh).
- Main refresh: partial unreachable repository (issue created, entities unavailable, nothing removed; issue removed on recovery); `FORBIDDEN` → `missing_permission`; Actions failure for one repository keeps its entities; `304` keeps previous Actions state; rate limit → `UpdateFailed` with `retry_after` and snapshot unchanged; rename updates the device name and URL.
- Follow new repositories: new repository added to data and seen, entities added dynamically, daily refresh requested; an unticked (seen) repository never comes back; option off → no listing call.
- Removal rule: a workflow deleted on GitHub, a failed list, a rate limit → entity kept (unavailable when its item is gone); a hidden workflow → removed.
- Daily coordinator: fresh cache → no call; whole analytics file saved in its Store and reused for a newly followed repository without a download; analytics failure keeps the cached file; installations sensor only for domains that are analytics keys.
- Entities: states, attributes, 255-character truncation, enum mapping including unknown values → `None`, global status precedence, `versions` unrecorded.
- Diagnostics: snapshot test with redaction.
- Repairs: fix flow unticks the repository and reloads.
- Unload / remove: Store flushed on unload, removed on `async_remove_entry`; `async_remove_config_entry_device` rules.

## 13. Implementation plan (for ha-developer)

1. Client models, exceptions and `_http.py`; client tests for the status and rate-limit mapping.
2. GraphQL: viewer, repository list, overview (chunking, partial errors); then the two-pass integration domains query; client tests with recorded fixtures (record real responses once with a test token, sanitise ids and names).
3. REST Actions methods with conditional requests; `AnalyticsClient`; finish the client test scope at 95 %.
4. `const.py`, `snapshot.py` (+ JSON round trip), `storage.py`.
5. Config flow (user, repositories, reconfigure, reauth) and its tests; `manifest.json` `config_flow: true`; `translations/en.json` config part.
6. `MainCoordinator` with restore / staleness / auto-follow, `__init__.py` setup / unload / remove.
7. `entity.py`, `sensor.py` (account, repository, Actions), dynamic entity listener, `icons.json`.
8. `DailyCoordinator` and installations sensors.
9. `lifecycle.py` (registry sync with the guard, device renames, issues), `repairs.py`.
10. Options flow (interval, hidden workflows).
11. Diagnostics.
12. Integration tests to 95 %; `scripts/lint` and `scripts/test` green; confirm the `etag` assumption against the real API and note the result here.
13. README (token permissions, "All repositories" access, configuration, entities) once it works.

## 14. Decisions taken with the user (answers to the open questions)

1. **Daily coordinator at startup**: only when its cache is older than 24 h or misses a followed repository.
2. **Analytics cache**: the whole file, in its own Store, so newly followed repositories are resolved without a download (§3).
3. **Maximum age of cached data**: 6 h for repository / Actions data, 7 days for installations.
4. **Update interval**: default 120 min, minimum 15, maximum 1,440 (24 h).
5. **Global Actions status**: `cancelled` and `action_required` do not count as failure (§6.4).
6. **Repositories form at creation**: nothing ticked, "follow new repositories" off.
7. **Archived and forked repositories**: listed with a label, plus three sensors `repository_type`, `archive_status` and `visibility` (§6.3).
8. **Repository device name**: `owner/name`.
9. **Account sensors**: enabled by default.
10. **Translations**: English only, every string translation-ready (§11).
11. **Repair fix flow** "stop following this repository": kept (§8.3).

## 15. Implementation notes (deviations found while coding)

Small fixes made by ha-developer against the design above, each the smallest change that keeps the design working:

1. **Analytics download threshold (§5.4)**: the file is downloaded again when its copy is older than **23 h** (`ANALYTICS_MAX_CACHE_AGE`), not 24 h. The daily timer fires about 24 h after the previous refresh, when the copy downloaded during that refresh is a few seconds younger than 24 h: a strict 24 h threshold would skip the download for a whole extra day.
2. **Daily restore (§5.4)**: a missing analytics Store also triggers the background refresh (otherwise no installations sensor appears for up to a day). `DailyCoordinator.async_restore` returns whether a refresh is needed, and `async_setup_entry` starts the background task **after** `entry.runtime_data` is set and the platforms are forwarded, so the refresh never reaches a listener that needs `runtime_data` before it exists (§5.1 step 5 moved to the end of the sequence).
3. **Reconfigure errors (§4.3)**: besides `reauth_required` on a 401, a failure to list the repositories aborts with `cannot_connect`, `rate_limited` or `unknown` (there is no form to show the error on).
4. **Actions failures (§5.2 step 3)**: an exception that is not a client exception (a bug) fails the whole refresh with `UpdateFailed(unexpected_response)` instead of being recorded per repository.
5. **Device lookup (§6.1)**: `DeviceRegistry.async_get_device(identifiers=…)` is deprecated in 2026.11.2 and raises in tests; device renames use `async_get_device_by_identifier((DOMAIN, node_id), entry_id)`.
6. **`missing_permission` placeholders (§8.3)**: `permission` lists GitHub's permission names, `Metadata, Issues, Pull requests, Discussions` for a GraphQL `FORBIDDEN` and `Actions` for a 403 on the Actions endpoints (GitHub does not say which permission is missing).
7. **Untranslated strings (§11)**: the device `model` (`Account`, `Repository`) and the attribution (`Data provided by GitHub`) stay in Python: Home Assistant offers no translation key for either.
8. **Pyright**: `entity.py` and `sensor.py` turn off `reportIncompatibleVariableOverride` (Home Assistant declares the entity properties as `cached_property`; overriding them with `@property` is the documented pattern).
9. **Fallback ETags (§5.2)**: after a `304` on the branch runs page, the runs of the page are recovered as the stored runs that have no fallback ETag. A fallback answer without an `ETag` header is therefore treated as part of the page until the page changes; harmless (the run is kept, just not re-fetched).
10. **Main maximum age (§5.3), found in review**: a fixed 6 h limit contradicted the 24 h maximum interval (every entity unavailable between two refreshes). The main data is shown until `update interval + MAIN_MAX_AGE`, so 6 h of tolerance after a missed refresh, whatever the interval.
11. **Repair issue `repository_unreachable` (§8.3)**: raised only when GitHub answers `NOT_FOUND`. A transient `ERROR` on one repository only makes its entities unavailable.
12. **Diagnostics (§10)**: the integration domains found in each repository are replaced by their count, and the installation totals per domain are dropped: a domain usually reveals the name of a private project.
13. **Follow new repositories (§5.2)**: the followed and seen lists are re-read from the entry just before writing, so a reconfigure submitted during the refresh is never overwritten.
14. **No removal for what happens on GitHub (user decision, after review)**: a workflow deleted on GitHub and a domain gone from the manifests or from the analytics file no longer remove their entity. The entity stays in the registry and becomes unavailable (after a restart it is no longer provided by the integration); the user deletes it from Home Assistant, whose `config/entity_registry/remove` command accepts any registry entry (checked in 2026.11.2). Only the user's choices remove something: an unticked repository (device and entities) and a hidden workflow (its entity, and the global status when every workflow is hidden).
15. **Conditional analytics download**: the analytics server answers `304` to `If-None-Match` (checked with the Bruno collection). The `analytics` Store keeps the file's ETag, and the daily download sends it when the cached copy is the one in use: a `304` keeps the cached file and only moves its `fetched_at`.
16. **Public gists count (found with a real token)**: GitHub answers FORBIDDEN on `viewer.gists` to a fine-grained token, which nulled the whole overview answer. The count is read from the public REST profile `GET /users/{login}` instead (one REST call per refresh); if that call is refused, only the "Public gists" sensor is unknown. See design/github-client.md §11.
17. **Empty items and disabled features (user decision)**: a latest-item sensor shows `-` when the item does not exist (known to be empty, not unknown; free-text states are not translated, hence a sign rather than a word). The overview reads `hasIssuesEnabled` and `hasDiscussionsEnabled`; when the repository settings turn Issues or Discussions off, their latest-item sensor and counter are not created (turned off later: unavailable, never removed).
18. **GitHub Actions problem (user decision)**: the global status is a `binary_sensor` with device class `problem` (on when a followed workflow's latest run failed), replacing the enum sensor of §6.4. Running workflows stay visible in the `running_workflows` attribute. The unique id keeps the key `actions_status`, so the removal rule (every workflow hidden) is unchanged.
19. **Latest activity (user decision)**: a timestamp sensor per repository, the most recent of the latest commit on the default branch (`committedDate`), release (`publishedAt`), tag (commit date), newest open issue, pull request and discussion (`createdAt`), and the most recently updated issue, pull request and discussion, open or closed (`updatedAt`, ordered by `UPDATED_AT`: a comment, a close or a merge moves it). Pushes on other branches are ignored. No extra call: a few fields and three `first: 1` connections in the overview. The latest-item sensors get their date as an attribute.
20. **Needs attention (user decision)**: a `binary_sensor` of device class `problem` per repository, on for a failed followed workflow, an open pull request, or an unreachable repository (`reasons` attribute). It stays available while GitHub does not return the repository, unlike the other entities, and is unavailable only when the main data is stale. The card groups the repositories by it.
21. **Refresh button (user decision)**: a `button` "Refresh now" on the account device runs the main coordinator's refresh at once (`async_refresh`: repositories, counters, latest items, Actions; the timer restarts from it). The daily coordinator is not refreshed: the analytics file changes once a day. The button is always available, also when the data is stale.
22. **Workflows as problem sensors (user decision)**: each followed workflow is a `binary_sensor` of device class `problem` named "Action <workflow>" (entity id `binary_sensor.<owner>_<repository>_action_<workflow>`), on when its latest run on the default branch failed; the detailed state is the `status` attribute. It replaces the enum sensor; the unique id `<node id>_workflow_<id>` is kept.
23. **No longer provided, at once**: an entity whose item disappears on GitHub after a successful refresh (deleted workflow, every workflow deleted, domain gone, Issues or Discussions turned off) is removed from Home Assistant with `Entity.async_remove()`, which keeps the registry entry: it shows as no longer provided and the user can delete it at once, instead of after a reload. Nothing is removed from the registry automatically; if the item comes back, the entity is provided again.
24. **Watched branches (user decision)**: options `branches` (patterns for every repository) and `repository_branches` (a repository's own list, which replaces it); empty means the default branch. One exact branch is filtered by GitHub (`branch=`, as before); patterns or several branches read the 100 latest runs of every branch and tag and filter them by `head_branch` with `fnmatch` (the fallback call per missing workflow reads 30 runs and filters too). Each workflow keeps one entity: its latest run among the watched branches, with a `branch` attribute. `ActionsState.branches` records what the runs were read for: a change of the option drops the cached Actions and their ETags, and refreshes at once after the reload.
25. **No run, unknown (user decision)**: an "Action" problem sensor whose workflow has no run on the watched branches is `unknown`, not `off`: GitHub answers an empty list for a branch that does not exist, and `off` would read as a success.
26. **Options menu (user decision)**: every step of the options flow returns to the menu with its changes kept in the flow; "Save and close" stores them all at once, so the entry reloads once.
27. **Workflows hidden everywhere (user decision)**: option `hidden_workflow_files` (workflow files, matched by path, so a rename keeps them hidden), applied to every repository including those followed later; `shown_workflows` holds, per repository, the ids shown again. `hidden_workflows(entry, node_id, workflows)` returns the repository's own hidden ids plus the ids of its workflows whose file is hidden everywhere and not shown again.
28. **Ignored labels (user decision)**: option `ignored_labels`, default `no-attention`. The overview reads the labels of the 50 newest open issues and pull requests (`labels(first: 10)`); one carrying an ignored label (case ignored) does not count, older ones beyond the 50 always count. "Needs attention" gains the reason `open_issues`, and the attributes `open_issues` / `open_pull_requests` give the counts that need attention. Not verified with a real token yet (Bruno overview requests updated).
29. **Downloads total (user decision)**: `downloads_total` sums the files of every release, read by a query of its own (`Releases`, 10 repositories per call, next pages one repository at a time): about 1 GraphQL point per repository and per refresh, so about 400 points per hour for 100 repositories at the 15 min minimum. A total that could not be read completely is unknown, never short, and does not fail the other values of the refresh; a rate limit or a refused token still does. State class `total`: deleting a release lowers the sum without being a counter reset.
30. **GitHub Actions problem of the account (user decision)**: a `binary_sensor` of device class `problem` on the account device (unique id `<viewer node id>_account_actions_status`), on when a followed workflow failed in any followed repository, so that an automation follows one entity instead of one per repository. `failing_runs` gives the repository, workflow, URL and attempt of each failed run (a re-run keeps its id and URL, only `run_attempt` changes) and `failing_repositories` the repositories; neither is recorded. An unreachable repository keeps its last known runs, so a failure is not announced twice. No extra call.
