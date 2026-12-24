# Design: the bundled GitHub client (`github_client/`)

Part of the v1 design, see [`../architecture.md`](../architecture.md). This note covers what the client sends to GitHub and to the Home Assistant analytics server, what it returns and what it raises. The client never imports `homeassistant`; its tests run without Home Assistant (`tests/github_repositories/github_client`).

Facts checked on docs.github.com in December 2026 are marked **(verified)**. Facts not found in the documentation are marked **(assumption)**: the developer confirms them against a real response (recorded and sanitised as a test fixture) before relying on them.

## 1. Package layout

```
custom_components/github_repositories/github_client/
├── __init__.py      # re-exports the public names below, nothing else
├── client.py        # GitHubClient
├── analytics.py     # AnalyticsClient
├── models.py        # frozen dataclasses, enums, to_dict()/from_dict()
├── exceptions.py    # exception hierarchy
├── queries.py       # GraphQL documents and the builder of the manifest query
└── _http.py         # request helper: headers, timeout, status and rate-limit mapping
```

Dependency: `aiohttp` only (already shipped with Home Assistant, pinned in the `test-client` group). No new requirement in `manifest.json`.

## 2. Transport rules (`_http.py`)

- **Session**: injected `aiohttp.ClientSession` (Home Assistant's shared session in production, quality-scale rule `inject-websession`). The client never creates or closes a session.
- **Timeout**: every request runs under `aiohttp.ClientTimeout(total=timeout)`, `timeout` a constructor argument, default 30 s. GitHub itself aborts GraphQL calls after 10 s with a 502/504 **(verified)**.
- **Headers on GitHub calls**:
  - `Authorization: Bearer <token>`
  - `Accept: application/vnd.github+json`
  - `X-GitHub-Api-Version: 2026-03-10`. Its breaking changes (removal of `has_downloads` on runs, `type: "submodule"` in contents listings, `rate` in `/rate_limit`) do not touch the fields used here **(verified)**. `2022-11-28` stays supported until 2028-03-10 **(verified)** and is the fallback if a problem appears.
  - `X-Github-Next-Global-ID: 1` on GraphQL calls: forces the new global node id format in every `id` field **(verified)**. Entities and devices are keyed by node ids; without the header a repository created before the migration could return a legacy id today and a new one later, which would duplicate every entity.
  - No custom `User-Agent`: the shared session already sends Home Assistant's, which satisfies GitHub's requirement.
- **Concurrency**: GitHub asks for serial requests to avoid secondary rate limits **(verified)**. The client holds an `asyncio.Semaphore(4)` shared by all its calls: at most 4 requests in flight.
- **Rate-limit bookkeeping**: after every GitHub response, the client records `x-ratelimit-limit`, `-remaining`, `-used`, `-reset` per `x-ratelimit-resource` (`core`, `graphql`) **(verified header names)** and exposes them through `GitHubClient.rate_limits` (for diagnostics and logs only).

### Status mapping

| Response                                                                                             | Raised / returned                                                                                                                      |
| ---------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `200`                                                                                                | parsed result (GraphQL: see §4 for the `errors` array)                                                                                 |
| `304` (REST conditional request)                                                                     | `Conditional(value=None, modified=False, etag=<same>)`                                                                                 |
| `401`                                                                                                | `GitHubAuthenticationError`                                                                                                            |
| `403` or `429` with `retry-after`, or with `x-ratelimit-remaining: 0`, or a body saying "rate limit" | `GitHubRateLimitError(retry_after=…)`: `retry-after` seconds if present, else `x-ratelimit-reset − now`, else 60 s **(verified rule)** |
| other `403`                                                                                          | `GitHubPermissionError` (typically a fine-grained token without the needed permission, or not granted that repository)                 |
| `404`                                                                                                | `GitHubNotFoundError`                                                                                                                  |
| `5xx`, `aiohttp.ClientError`, `TimeoutError`                                                         | `GitHubConnectionError`                                                                                                                |
| body not JSON, or not of the expected shape                                                          | `GitHubResponseError`                                                                                                                  |

Never retried inside the client: the coordinator schedules the next attempt.

## 3. Exceptions (`exceptions.py`)

```python
class GitHubClientError(Exception): ...            # base of everything the package raises
class GitHubConnectionError(GitHubClientError): ...   # network, timeout, 5xx
class GitHubAuthenticationError(GitHubClientError): ...  # 401: token invalid, expired or revoked
class GitHubPermissionError(GitHubClientError): ...  # 403 that is not a rate limit
class GitHubNotFoundError(GitHubClientError): ...    # 404
class GitHubRateLimitError(GitHubClientError):
    retry_after: float                               # seconds, always set (see §2)
class GitHubResponseError(GitHubClientError): ...   # unexpected payload or GraphQL error without a path
class AnalyticsError(GitHubClientError): ...         # analytics download or parse failure
```

No `aiohttp` exception leaves the package.

## 4. GraphQL

Endpoint `POST {api_url}/graphql`. Cost: connections with `first`/`last` are summed assuming they are full, then divided by 100 and rounded, minimum 1 point; the user budget is 5,000 points per hour **(verified)**. The primary rate limit answers **200** with an error and `x-ratelimit-remaining: 0`; a secondary limit answers 200 or 403 **(verified)**: both become `GitHubRateLimitError`.

### 4.1 Errors inside a 200

A GraphQL answer can carry both `data` and `errors`. Rule:

- an error with `type == "RATE_LIMITED"`, or any error while `x-ratelimit-remaining` is `0` → `GitHubRateLimitError`;
- an error whose `path` starts with `["nodes", i]` concerns the i-th requested id only: the client returns `Unreachable(reason)` for that repository, with `reason = NOT_FOUND` for `type == "NOT_FOUND"`, `FORBIDDEN` for `type == "FORBIDDEN"`, `ERROR` otherwise; a `null` node without any error is `NOT_FOUND`;
- any other error (no path, or a path outside `nodes`) → `GitHubResponseError`.

The `type` values `NOT_FOUND`, `FORBIDDEN`, `RATE_LIMITED` are **(assumption)**: not in the documentation, widely observed. A field the token may not read (for example `discussions` without the Discussions permission) is non-nullable in the schema, so its error nulls the whole repository node: distinguishing `FORBIDDEN` from `NOT_FOUND` is what keeps a permission problem from being reported as a deleted repository.

### 4.2 Viewer (config flow validation, reauth)

```graphql
query Viewer {
  viewer {
    id
    databaseId
    login
    url
  }
}
```

### 4.3 Repository list (config flow, reconfigure, "follow new repositories")

```graphql
query Repositories($after: String) {
  viewer {
    repositories(
      first: 100
      after: $after
      ownerAffiliations: [OWNER]
      orderBy: { field: NAME, direction: ASC }
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        id
        databaseId
        name
        nameWithOwner
        url
        isPrivate
        isArchived
        isFork
        isMirror
        isTemplate
      }
    }
  }
}
```

Paginate on `endCursor` while `hasNextPage`: one call (1 point) per 100 repositories. With a fine-grained token the list contains only the repositories the token was granted **(assumption, consistent with how fine-grained tokens work)**: the README must tell the user to grant "All repositories" (or to add repositories to the token before ticking them).

### 4.4 Main query (main coordinator)

Followed repositories are fetched by node id, which survives renames and is what entities are keyed on. One call per chunk of **50** ids (`MAIN_CHUNK_SIZE`): `nodes(ids:)` has a cap that is not documented (100 is the commonly reported value, **assumption**), and 50 keeps each call well under GitHub's 10 s server timeout. The viewer block is sent in the first chunk only.

```graphql
query Overview($ids: [ID!]!, $withViewer: Boolean!) {
  rateLimit {
    cost
    remaining
    resetAt
  }
  viewer @include(if: $withViewer) {
    id
    databaseId
    login
    url
    followers {
      totalCount
    }
    following {
      totalCount
    }
    gists(privacy: PUBLIC) {
      totalCount
    }
    repositories(privacy: PUBLIC, ownerAffiliations: [OWNER]) {
      totalCount
    }
  }
  nodes(ids: $ids) {
    __typename
    ... on Repository {
      id
      databaseId
      name
      nameWithOwner
      url
      isPrivate
      isArchived
      isFork
      isMirror
      isTemplate
      defaultBranchRef {
        name
        target {
          ... on Commit {
            messageHeadline
            oid
            url
          }
        }
      }
      stargazerCount
      forkCount
      watchers {
        totalCount
      }
      discussionsCount: discussions {
        totalCount
      }
      latestDiscussion: discussions(
        first: 1
        orderBy: { field: CREATED_AT, direction: DESC }
      ) {
        nodes {
          title
          number
          url
        }
      }
      openIssues: issues(
        first: 1
        states: OPEN
        orderBy: { field: CREATED_AT, direction: DESC }
      ) {
        totalCount
        nodes {
          title
          number
          url
        }
      }
      openPullRequests: pullRequests(
        first: 1
        states: OPEN
        orderBy: { field: CREATED_AT, direction: DESC }
      ) {
        totalCount
        nodes {
          title
          number
          url
        }
      }
      mergedPullRequests: pullRequests(states: MERGED) {
        totalCount
      }
      latestRelease {
        name
        tagName
        url
        releaseAssets(first: 100) {
          nodes {
            downloadCount
          }
        }
      }
      latestTag: refs(
        first: 1
        refPrefix: "refs/tags/"
        orderBy: { field: TAG_COMMIT_DATE, direction: DESC }
      ) {
        nodes {
          name
          target {
            ... on Commit {
              url
            }
            ... on Tag {
              target {
                ... on Commit {
                  url
                }
              }
            }
          }
        }
      }
    }
  }
}
```

- Connections asked for `totalCount` only carry no `first` (**assumption**: GitHub accepts it, as the core `github` integration's query shows for `watchers(first: 1)`; if GitHub rejects a connection without `first`, add `first: 1`).
- The `latestTag` target handles both lightweight tags (a `Commit`) and annotated tags (a `Tag` pointing at a commit).
- Cost of one chunk of 50: about 50 × 7 connections + 5 viewer connections ≈ 355 requests → **4 points**.

### 4.5 Integration domains (daily coordinator)

Two calls, both by node id and in chunks of 50.

Pass 1, the directory names under `custom_components/` on the default branch (`HEAD`):

```graphql
query ManifestDirs($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on Repository {
      id
      customComponents: object(expression: "HEAD:custom_components") {
        ... on Tree {
          entries {
            name
            type
          }
        }
      }
    }
  }
}
```

Pass 2, only the `manifest.json` blobs (fetching every blob of each directory in pass 1 would download the whole Python source). The query is generated with one alias per repository and per directory; paths travel as variables, never interpolated into the document:

```graphql
query Manifests($id0: ID!, $p0_0: String!, $p0_1: String!, ...) {
  r0: node(id: $id0) {
    ... on Repository {
      m0: object(expression: $p0_0) { ... on Blob { text isTruncated } }
      m1: object(expression: $p0_1) { ... on Blob { text isTruncated } }
    }
  }
  ...
}
```

with `$p0_0 = "HEAD:custom_components/<dir>/manifest.json"`. `HEAD:` resolving to the default branch is **(assumption, standard git rev syntax that GitHub's `object(expression:)` accepts)**. Reading blobs needs the Contents permission (a fixed decision).

Per repository, the result is:

- `IntegrationDomains(domains=frozenset(...))` when the repository answered: `customComponents` is `null` (no folder) → empty set; each directory with a manifest whose JSON parses and whose `domain` is a string matching `^[a-z0-9_]+$` contributes that domain; a directory without `manifest.json` contributes nothing;
- `Unreachable(...)` when the node errored (rules of §4.1), **or** when any `manifest.json` of the repository fails to parse or is truncated: the coordinator must not take an unreadable manifest as "domain gone" (removal guard).

Cost: 1 point per call; 2 calls per 50 repositories per day.

## 5. REST: GitHub Actions

All three are conditional `GET`s. A `304` does not count against the primary rate limit when the request is authorised **(verified)**. Whether these particular endpoints return a stable `etag` while nothing changes is **(assumption)**: the developer logs `x-ratelimit-used` before and after a refresh of an idle account to confirm it; the design stays within budget without it (see architecture §7).

1. `GET /repos/{owner}/{repo}/actions/workflows?per_page=100` → every workflow (`id`, `node_id`, `name`, `path`, `state` ∈ `active`, `deleted`, `disabled_fork`, `disabled_inactivity`, `disabled_manually`, `html_url`) **(verified)**. Pages beyond the first followed through the `Link` header (a repository with more than 100 workflows is unlikely but handled). A workflow in state `deleted` is dropped by the client.
2. `GET /repos/{owner}/{repo}/actions/runs?branch={default_branch}&per_page=100&exclude_pull_requests=true` → the 100 most recent runs on the default branch **(verified parameters)**. The client reduces them to the most recent run per `workflow_id` and reports `truncated = total_count > len(workflow_runs)`.
3. Only when (2) is truncated and a followed, non-hidden workflow has no run in the page: `GET /repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs?branch={default_branch}&per_page=1&exclude_pull_requests=true`. When (2) is not truncated, a workflow absent from the page simply has no run on the default branch.

`{owner}/{repo}` come from the `nameWithOwner` of the same refresh's GraphQL answer, so a renamed repository keeps working. Run `status` values: `queued`, `in_progress`, `completed`, `waiting`, `requested`, `pending`; `conclusion` when completed: `success`, `failure`, `neutral`, `cancelled`, `skipped`, `timed_out`, `action_required`, `stale` **(verified)**, and `startup_failure` **(assumption, observed in practice)**.

A repository without workflows answers `200` with `total_count: 0`. A `404` or `403` on these endpoints raises (`GitHubNotFoundError` / `GitHubPermissionError`): only a `200` (or `304`) counts as a successful answer for the removal guard.

## 6. Analytics

`GET https://analytics.home-assistant.io/custom_integrations.json`, no authentication. A single JSON object (about 780 KB in December 2026) mapping integration domain → `{"total": int, "versions": {version: int}}` **(verified shape)**. Parsed with the standard `json` module (a few milliseconds; no executor needed). Any failure → `AnalyticsError`. Conditional request: the server sends a weak `etag` and answers `304` to `If-None-Match` (checked in December 2026); `async_get_installations(etag=...)` returns a `Conditional`, `value=None` on a `304`. The integration keeps the whole parsed file in a Store (architecture §3).

## 7. Public interface

```python
class GitHubClient:
    def __init__(self, session: aiohttp.ClientSession, token: str, *,
                 api_url: str = "https://api.github.com", timeout: float = 30.0) -> None: ...

    @property
    def rate_limits(self) -> Mapping[str, RateLimit]: ...   # keyed by resource: "core", "graphql"

    async def async_get_viewer(self) -> ViewerIdentity: ...
    async def async_list_repositories(self) -> list[RepositorySummary]: ...
    async def async_get_overview(self, repository_ids: Sequence[str]) -> Overview: ...
    async def async_get_integration_domains(
        self, repository_ids: Sequence[str]
    ) -> dict[str, IntegrationDomains | Unreachable]: ...
    async def async_list_workflows(
        self, full_name: str, *, etag: str | None = None
    ) -> Conditional[tuple[Workflow, ...]]: ...
    async def async_get_branch_runs(
        self, full_name: str, branch: str, *, etag: str | None = None
    ) -> Conditional[BranchRuns]: ...
    async def async_get_latest_workflow_run(
        self, full_name: str, workflow_id: int, branch: str, *, etag: str | None = None
    ) -> Conditional[WorkflowRun | None]: ...


class AnalyticsClient:
    def __init__(self, session: aiohttp.ClientSession, *,
                 url: str = "https://analytics.home-assistant.io/custom_integrations.json",
                 timeout: float = 60.0) -> None: ...
    async def async_get_installations(self) -> dict[str, Installations]: ...
```

`api_url` and `url` exist so the client tests point the client at a local `aiohttp.test_utils.TestServer`.

## 8. Models (`models.py`)

All `@dataclass(frozen=True, slots=True, kw_only=True)`; datetimes are timezone-aware UTC. Each model has `to_dict() -> dict[str, Any]` and `from_dict(data) -> Self` (JSON-safe; used by the integration's Store, so the client tests cover the round trip).

```python
class UnreachableReason(StrEnum):
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    ERROR = "error"

@dataclass(...)
class Unreachable:
    reason: UnreachableReason
    message: str | None

@dataclass(...)
class RateLimit:
    limit: int; remaining: int; used: int; reset_at: datetime

@dataclass(...)
class ViewerIdentity:
    node_id: str; database_id: int; login: str; url: str

@dataclass(...)
class Viewer(ViewerIdentity):
    followers: int; following: int; public_gists: int; public_repositories: int

@dataclass(...)
class RepositorySummary:
    node_id: str; database_id: int; name: str; name_with_owner: str; url: str
    is_private: bool; is_archived: bool; is_fork: bool; is_mirror: bool; is_template: bool

@dataclass(...)
class Commit:
    message_headline: str; sha: str; url: str

@dataclass(...)
class Item:                     # an issue, a pull request or a discussion
    title: str; number: int; url: str

@dataclass(...)
class Release:
    name: str | None; tag: str; url: str; downloads: int   # downloads: sum over the first 100 assets

@dataclass(...)
class Tag:
    name: str; url: str | None

@dataclass(...)
class Repository(RepositorySummary):
    default_branch: str | None          # None for an empty repository
    stars: int; forks: int; watchers: int
    open_issues: int; open_pull_requests: int; merged_pull_requests: int; discussions: int
    latest_commit: Commit | None
    latest_issue: Item | None
    latest_pull_request: Item | None
    latest_discussion: Item | None
    latest_release: Release | None
    latest_tag: Tag | None

@dataclass(...)
class Overview:
    viewer: Viewer
    repositories: dict[str, Repository | Unreachable]   # keyed by node id, one entry per requested id
    graphql_cost: int                                   # sum of rateLimit.cost over the chunks

@dataclass(...)
class Workflow:
    id: int; node_id: str; name: str; path: str; state: str; url: str

@dataclass(...)
class WorkflowRun:
    id: int; workflow_id: int; run_number: int; run_attempt: int
    status: str; conclusion: str | None; event: str; head_sha: str; url: str
    created_at: datetime; updated_at: datetime; run_started_at: datetime | None

@dataclass(...)
class BranchRuns:
    latest_by_workflow: dict[int, WorkflowRun]
    truncated: bool

@dataclass(...)
class IntegrationDomains:
    domains: frozenset[str]

@dataclass(...)
class Installations:
    total: int; versions: dict[str, int]

@dataclass(...)
class Conditional[T]:
    value: T | None        # None when not modified
    etag: str | None
    modified: bool
```

`Workflow.state` and `WorkflowRun.status` / `conclusion` stay strings: GitHub adds values from time to time, and the entity layer maps unknown values to an unknown state instead of the client failing.

## 9. Client test plan (`tests/github_repositories/github_client`, no Home Assistant)

Served by an `aiohttp.test_utils.TestServer` returning recorded, sanitised fixtures (no new test dependency).

- Headers: bearer token, API version, `X-Github-Next-Global-ID: 1` on GraphQL; timeout applied.
- Status mapping of §2, each row; `retry-after`, `x-ratelimit-reset` and the 60 s default for `GitHubRateLimitError.retry_after`; GraphQL primary rate limit answered with 200.
- `rate_limits` updated per resource.
- Repository list pagination over 2+ pages.
- Overview: chunking (e.g. 120 ids → 3 calls, viewer only in the first), `null` node, `NOT_FOUND` / `FORBIDDEN` / other errors with a `nodes` path → `Unreachable` with the right reason, error without path → `GitHubResponseError`, empty repository (`defaultBranchRef: null`), no release / no tag / annotated and lightweight tags, release downloads sum.
- Integration domains: no `custom_components`, several directories, a directory without manifest, invalid JSON or truncated blob → `Unreachable`, invalid domain string ignored, variables used for paths (no interpolation).
- Actions: workflows pagination, `deleted` dropped, `304` → `Conditional(modified=False)`, runs reduced to the latest per workflow, `truncated` flag, latest run of one workflow, empty runs.
- Analytics: parse, malformed body → `AnalyticsError`, connection error → `AnalyticsError`.
- `to_dict()` / `from_dict()` round trip of every model.
- No `homeassistant` import anywhere in the package (a test that imports the package with `homeassistant` absent from `sys.modules`, or a grep-style test over the source files).

## 10. Implementation notes (deviations found while coding)

- A `429` is always a `GitHubRateLimitError`, even without `retry-after` or `x-ratelimit-remaining: 0` (it means "too many requests" by definition); the 403 rule is unchanged.
- `retry_after` is at least 1 s (a `x-ratelimit-reset` already in the past would give a negative delay).
- Analytics: an entry of `custom_integrations.json` that is not of the expected shape (no integer `total`, `versions` not an object) is skipped; only a body that is not a JSON object raises `AnalyticsError`.
- Manifests query (§4.5): each repository selection also asks for `id`, so a selection is never empty. In pass 2, a `null` node (the repository vanished between the two passes) is `Unreachable(NOT_FOUND)`.
- Overview (§4.4): a node whose `__typename` is not `Repository` (an id of another type) is `Unreachable(NOT_FOUND)`.
- `Conditional` has no `to_dict()` / `from_dict()`: it is never persisted.
- No answer was recorded from the real API (no token available): every **(assumption)** above is still unverified, and the client tests use hand-written fixtures shaped after docs.github.com.

## 11. Bruno collection

`custom_components/github_repositories/github_client/bruno/` holds a Bruno collection (conventions of `ha-betaseries`: environment `local` with the secret `token`) with every request of the client and the requests checking the assumptions above (GraphQL error types, `nodes(ids:)` limit, `HEAD:`, schema fields, ETags and `304` on the Actions endpoints, analytics file). The release zip leaves `bruno/` out.

Checked from the Claude Code session, without a personal token (December 2026):

- REST Actions (`/actions/workflows`, `/actions/runs`): weak ETags `W/"..."`, stable between calls; `If-None-Match` answers `304`, with the weak or the plain form of the ETag; a `304` does not decrease `X-Ratelimit-Remaining`.
- `X-GitHub-Api-Version: 2026-03-10` is accepted (`X-Github-Api-Version-Selected: 2026-03-10`; supported versions: 2026-03-10 and 2022-11-28).
- Analytics file: about 780 KB, 7,977 entries with `total` and `versions`; the server sends a weak ETag and answers `304` to `If-None-Match`; the client now uses it.
- GraphQL could not be checked: the session's proxy refuses GraphQL calls. The GraphQL assumptions stay open until the collection is run with a personal token.

Checked by the user with a real fine-grained token and the Bruno collection (December 2026):

- **Unknown node id**: HTTP 200, `data.nodes[0]` null, an error of `type` `NOT_FOUND` with `path` `["nodes", 0]` ("Could not resolve to a node with the global id of '...'"): the assumption of §4.1 holds.
- **`viewer.gists` is FORBIDDEN** for a fine-grained token with the six repository permissions ("Resource not accessible by personal access token", `path` `["viewer", "gists"]`), and fine-grained tokens offer no permission for it. `viewer` is non-null, so the error nulled the whole overview answer (`data` absent): every refresh failed. The public gists count is now read from the public REST profile `GET /users/{login}` (field `public_gists`), after the overview; a 403 or 404 there leaves `Viewer.public_gists` at `None` (sensor unknown) and the refresh goes on. Confirmed with a fine-grained token (Bruno request "Public gists (REST profile)": HTTP 200, integer `public_gists`).

Full run of the collection by the user with a real fine-grained token (December 2026), every test green:

| Assumption                                                                                                                            | Result                                             |
| ------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| Token accepted, `databaseId` a number                                                                                                 | confirmed (Viewer)                                 |
| `isMirror`, `isTemplate` and the other Repository fields exist                                                                        | confirmed (Repositories, Repository schema fields) |
| Node ids in the new format with `X-Github-Next-Global-ID: 1` (no legacy `MDEw...`)                                                    | confirmed                                          |
| Repository list pagination                                                                                                            | confirmed (page 2 answers)                         |
| Connections queried with `totalCount` only, without `first`                                                                           | confirmed (Overview)                               |
| `@include(if: false)` skips the viewer in later chunks                                                                                | confirmed                                          |
| A chunk of the account's repositories answers one node per id                                                                         | confirmed                                          |
| `nodes(ids:)` accepts 100 ids (the client sends 50)                                                                                   | confirmed                                          |
| `HEAD:` in `object(expression:)` is the default branch                                                                                | confirmed                                          |
| `custom_components/` tree and `manifest.json` blobs read with paths as variables                                                      | confirmed (Manifest dirs, Manifests)               |
| Unknown node id: HTTP 200, null node, `NOT_FOUND` on `["nodes", i]`                                                                   | confirmed                                          |
| Invalid token: HTTP 401                                                                                                               | confirmed                                          |
| Actions: ETag on workflows and runs, `304` to `If-None-Match`                                                                         | confirmed (also with the session token)            |
| Unknown repository on the Actions endpoints: 404                                                                                      | confirmed                                          |
| Analytics file: shape, ETag and `304`                                                                                                 | confirmed                                          |
| `GET /users/{login}` answers a fine-grained token with an integer `public_gists`                                                      | confirmed (Public gists, REST profile)             |
| Overview date fields (`committedDate`, `publishedAt`, `createdAt`) and `UPDATED_AT` ordering of issues, pull requests and discussions | confirmed (Overview with viewer, no GraphQL error) |

Still open after this run:

- the cap of `nodes(ids:)` above 100 ids, the cost of a full chunk and the run conclusions met (`startup_failure`): these requests only log their answer, the log lines were not reported;
- "Latest run of one workflow": skipped, `workflowId` was empty (the repository used had no workflow);
- the `FORBIDDEN` answer of a repository-level permission removed from the token (optional request).
