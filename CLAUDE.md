# GitHub Repositories

@.claude/ha-integration.md

The line above imports the context shared by every integration of the `ha-dev-environment` template, kept in step by `copier update`. This file belongs to the repository: the template generates it once and never touches it again. What the sections below state overrides the shared defaults.

## What it does

Monitors the repositories of the GitHub account that owns a personal access token, public **and private**, without configuring each repository by hand (the two limits of the core `github` integration).

- **Configuration, step 1**: the API key (fine-grained personal access token). No username: the owner is the account of the token (`viewer`). Organisations are out of scope for v1.
- **Configuration, step 2** (also the **reconfigure** flow): the list of the account's repositories to tick, and a checkbox "Follow new repositories automatically".
- **Reauthentication**: a new API key, started when GitHub answers 401.
- **Option**: the update interval of the main coordinator.
- **Account device**: followers, following, public gists, public repositories (as the core `github` integration).
- **One device per followed repository** with:
  - the sensors of the core `github` integration (<https://www.home-assistant.io/integrations/github/>): latest commit, discussion, issue, pull request, release and tag (title as state; number, sha, tag and url as attributes), and the diagnostic counters stars, forks, watchers, open issues, open pull requests, merged pull requests, discussions, latest release downloads, downloads total (every release);
  - **GitHub Actions**: one entity per followed workflow (status of its latest run on the default branch) and one global status of the followed workflows of the repository. Workflows are followed through a **blocklist** per repository (option "workflows to hide"): a new workflow is followed by default;
  - **installations** (as `hekmon/ha-custstats`): one sensor per integration domain found in the repository, total installations as state and the count per version as attributes.

## Data source

- **GitHub API** with the user's token: GraphQL for the repositories, counters and latest items (one query for every followed repository), REST for the GitHub Actions workflows and runs, and for the `manifest.json` files.
- **Home Assistant analytics**: `https://analytics.home-assistant.io/custom_integrations.json` (integration domain → `total`, `versions`).

## Pitfalls of the data source

- GitHub rate limits apply per token (to check: 5000 REST requests per hour, GraphQL counted in points). The REST calls for the workflows grow with the number of followed repositories and the update interval.
- A fine-grained token can expire: a 401 starts the reauth flow.
- `custom_integrations.json` only lists integrations declared in `home-assistant/brands`, and only counts installations whose owners opted in to analytics.
- A repository can be renamed or transferred: entities are keyed by the repository's GitHub node id, not its name.

## Fixed decisions

- **Token permissions** (all read-only): Metadata, Contents (for `manifest.json`), Issues, Pull requests, Discussions, Actions.
- **Two coordinators**: the main one (repositories, counters, latest items, Actions) at the interval set in the options; a **daily** one for `custom_integrations.json` (cached on disk) and the `manifest.json` files of the followed repositories, also run at startup and when a repository is added.
- **Installations**: no guessing from the repository name. Read the `domain` field of every `custom_components/*/manifest.json` of the repository; a sensor is created only if that domain is a key of `custom_integrations.json`. One sensor per domain.
- **User choices are stored**: ticked and unticked repositories, repositories already seen, hidden workflows. With "follow new repositories" on, only a repository never seen before is added; an unticked one never comes back on its own.
- **Lifecycle**:

  | Event                                    | Action                                                 |
  | ---------------------------------------- | ------------------------------------------------------ |
  | Repository unticked                      | its device and entities are removed                    |
  | Workflow hidden                          | its entity is removed                                  |
  | Repository no longer reachable on GitHub | entities unavailable and a Home Assistant repair issue |
  | Workflow deleted on GitHub               | entity unavailable, never removed: the user deletes it |
  | Domain or `manifest.json` gone           | entity unavailable, never removed: the user deletes it |

- **Removal rule**: only a choice of the user removes something (repository unticked, workflow hidden). Nothing gone or failing on GitHub removes anything (errors, rate limits, deleted workflows, vanished domains, unreachable repositories): the entities become unavailable and the user deletes them if they want to.
- **Answers to the architecture open questions** (details in `docs/architecture.md` §14): update interval 120 min by default, 15 min minimum, 24 h maximum; the whole analytics file is cached in its own Store, so a newly followed repository is resolved without a download; cached data shown up to 6 h (repositories, Actions) and 7 days (installations); `cancelled` and `action_required` are not failures in the global Actions status; nothing ticked and "follow new" off at creation; archived and forked repositories listed with a label, plus three sensors `repository_type` (source / fork / template / mirror), `archive_status` (active / archived) and `visibility` (public / private); repository device named `owner/name`; account sensors enabled by default; repair fix flow "stop following" for an unreachable repository.
- **Latest items and disabled features**: a latest-item sensor shows `-` when there is no item; when Issues or Discussions are turned off in the repository settings, their sensors are not created.
- **GitHub Actions global status**: a `binary_sensor` of device class `problem` (on when a followed workflow failed), not an enum sensor.
- **Translations**: English only in v1, but no user-facing string in Python: everything goes through `translations/en.json`, so a new language is a new file.
- Domain `github_repositories`, repository `ha-github-repositories`. API client in `custom_components/github_repositories/github_client/`.

## Lovelace card

- **Source and build**: the card `custom:github-repositories-card` is extracted from [juju35/ha-github](https://github.com/juju35/ha-github) (MIT, version 2.29.0), without its mini card and panel. The ES modules are in `card/src/`; `node card/build.mjs` concatenates them into the single classic script `custom_components/github_repositories/frontend/github-repositories-card.js` that `card.py` serves (the tests of the template load it as one script). **Edit `card/src/`, then build**: `tests/js/bundle.test.mjs` fails when the served file is not what the sources give. Prettier formats the built file (`scripts/lint`), not `card/`.
- **Entities**: the card finds the sensors of the integration in the entity registry (platform `github_repositories`, translation key, device), through the table `ENTITY_KEYS` of `card/src/discovery.js`. A new sensor shown by the card is added to that table; `tests/test_card_entities.py` checks the table against the sensors.
- **Shown today**: counters, latest items, account, installations (one line per integration domain, "Installations • domain: <domain>" and its total, versions under it), a globe or padlock for the visibility, and two groups: the repositories whose `needs_attention` binary sensor is on, then the others, each with its own sort menu (name, stars, issues, pulls, open, activity, list order) kept in `localStorage`. Not yet: downloads total, repository type, archive status.
- **Sort menu and presses**: a press holds back redraws until its release; the native `<select>` of a sort menu is released in the browser's own list, outside the page, so it is left out of that hold and redraws from its `change` event.
- **Attention is decided by the integration**, not the card: the `needs_attention` binary sensor (failed workflow, open pull request, unreachable repository).
- **Translations**: the card has its own 22 languages (`card/src/i18n/`, one list of strings per language, in the order of `KEYS` in `core.js`), apart from `translations/en.json`.

## Commit identity

Every commit of this repository, on every branch, is authored and committed as **Bastien Gautier <contact@bastiengautier.com>**, including commits made by Claude or its agents. Check `git config user.name` and `git config user.email` before committing, and set them in the repository if they differ.

## What does not apply from the shared defaults

Nothing so far.

## README

Written once the integration works: token creation with the permissions above, configuration steps, entities.

## Brand

Design "Pulse" (orange to raspberry tile, stacked repository cards with a pulse line), chosen in December 2026. Colours, sources and how to change it: `docs/brand/README.md`; SVG sources in `docs/brand/source/`, PNGs in `custom_components/github_repositories/brand/`.

## Review points

- No removal for anything that happens on GitHub (removal rule above).
- Rate-limit cost of a refresh with many repositories.
- Entities keyed by node id, not repository name.
