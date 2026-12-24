# GitHub Repositories

[![Maintainer: bastgau](https://img.shields.io/badge/maintainer-bastgau-orange?logo=github&logoColor=%23959da5&labelColor=%232d333a)](https://github.com/bastgau)
[![Made with Python](https://img.shields.io/badge/Made_with-Python-blue?style=flat&logo=python&logoColor=%23959da5&labelColor=%232d333a)](https://www.python.org/)
[![Made for Home Assistant](https://img.shields.io/badge/Made_for-Homeassistant-blue?style=flat&logo=homeassistant&logoColor=%23959da5&labelColor=%232d333a)](https://www.home-assistant.io/)
[![GitHub Release](https://img.shields.io/github/v/release/bastgau/ha-github-repositories?logo=github&logoColor=%23959da5&labelColor=%232d333a&color=%230e80c0)](https://github.com/bastgau/ha-github-repositories/releases)
[![HACS validation](https://github.com/bastgau/ha-github-repositories/actions/workflows/validate-for-hacs.yml/badge.svg)](https://github.com/bastgau/ha-github-repositories/actions/workflows/validate-for-hacs.yml)
[![HASSFEST validation](https://github.com/bastgau/ha-github-repositories/actions/workflows/validate-with-hassfest.yml/badge.svg)](https://github.com/bastgau/ha-github-repositories/actions/workflows/validate-with-hassfest.yml)

Monitor the repositories of your GitHub account in Home Assistant, **public and private**, without configuring them one by one: statistics, latest commits, issues, pull requests and releases, GitHub Actions status, and the installations of your Home Assistant custom integrations.

Original component: [GitHub](https://www.home-assistant.io/integrations/github/)

## Description

The native GitHub integration of Home Assistant monitors public repositories only, and each repository has to be added by hand. This integration reads every repository the token can see, private ones included: you tick the ones to follow, and it can follow new repositories automatically.

## Features

- One device per followed repository, with the sensors of the native integration: latest commit, discussion, issue, pull request, release and tag, and counters (stars, forks, watchers, open issues, open and merged pull requests, discussions, downloads of the latest release and of every release).
- Repository type (source, fork, template, mirror), archive status and visibility.
- GitHub Actions: one problem binary sensor per workflow, "Action <workflow>", on when its latest run on the default branch failed (the detailed status is an attribute), and one per repository, on when a followed workflow failed. Workflows can be hidden per repository.
- Latest activity: a timestamp sensor per repository, the most recent of the latest commit, release, tag, and created or updated (commented, closed, merged) issue, pull request and discussion.
- Needs attention: a binary sensor per repository, on when a followed workflow failed, an issue or a pull request is open (except those carrying an ignored label, `no-attention` by default), or GitHub no longer returns the repository.
- Installations of your Home Assistant custom integrations, read from the Home Assistant analytics (one sensor per integration domain found in the repository).
- An account device: followers, following, public gists, public and private repositories, a **GitHub Actions** problem binary sensor, on when a followed workflow failed in any followed repository (one entity to follow in an automation), and a **Refresh now** button that refreshes every repository at once.
- A Lovelace card, `custom:github-repositories-card`, shipped with the integration (see [Dashboard card](#dashboard-card)).
- Follow new repositories automatically (optional).
- Nothing is removed when GitHub fails or something disappears on GitHub: the entities become unavailable, and only your own choices remove entities.
- Restart friendly: the last data is cached, a restart does not call GitHub again when the cache is fresh.

A complete list of the entities with explanations is available on this [page](docs/guide-explained-entities.md).

## Translation

The integration is currently available in English. Every text goes through Home Assistant translations, so other languages can be added without code changes: contributions are welcome.

## Installation

### Installation via the Marketplace

1. Add this repository as a custom repository to the Marketplace:

[![Add Repository](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=bastgau&repository=ha-github-repositories&category=Integration)

2. Use the Marketplace to install the integration.
3. Restart Home Assistant.
4. Set up the integration using the UI:

[![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=github_repositories)

### Manual Installation

1. Download the integration files from the GitHub repository.
2. Place the `github_repositories` folder in the `custom_components` directory of Home Assistant.
3. Restart Home Assistant.
4. Set up the integration using the UI:

[![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=github_repositories)

### Supported Home Assistant versions

The integration needs Home Assistant 2026.11.0 or later.

## Configuration

### 1. Create a GitHub token

Create a **fine-grained personal access token** on GitHub: **Settings** > **Developer settings** > **Personal access tokens** > **Fine-grained tokens** > **Generate new token**.

- **Resource owner**: your account.
- **Repository access**: **All repositories** (or only the repositories you want to monitor).
- **Repository permissions**, all **Read-only**:

| Permission    | Used for                                               |
| ------------- | ------------------------------------------------------ |
| Metadata      | repositories and their counters (mandatory)            |
| Contents      | commits, tags, releases, and the `manifest.json` files |
| Issues        | issues                                                 |
| Pull requests | pull requests                                          |
| Discussions   | discussions                                            |
| Actions       | GitHub Actions workflows and runs                      |

Give the token an expiry date if you want: when it expires, Home Assistant asks for a new one (reauthentication) and keeps your entities.

### 2. Add the integration

1. Enter the token. The integration checks it and identifies the account.
2. Tick the repositories to follow, and choose whether new repositories are followed automatically. Nothing is ticked by default.

One account per integration entry: add the integration again for another account. Organisation repositories are not supported yet.

### Change the followed repositories

Use **Reconfigure** from the menu (⋮) of the integration entry. Unticking a repository removes its device and its entities; a repository you untick never comes back on its own, even with "Follow new repositories automatically".

### Options

Open **Configure** on the integration entry: each item of the menu brings you back to the menu, and **Save and close** stores every change at once (the integration reloads once).

- **Update interval**: minutes between two refreshes of the repositories and GitHub Actions, from 15 to 1440 (24 h). Default: 120.
- **Workflows to hide in every repository**: the workflow files found in several repositories (`.github/workflows/<file>`); a ticked file is hidden everywhere, including in the repositories followed later.
- **Workflows to hide for one repository**: choose a repository, then the workflows that get no entity and do not count in its GitHub Actions problem sensor; a workflow hidden everywhere is ticked, untick it to show it again for this repository only.
- **Labels to ignore**: an open issue or pull request carrying one of these labels (case ignored) never makes its repository need attention. Default: `no-attention`.
- **Branches to watch**: the branches and tags whose GitHub Actions runs are watched, as exact names (`main`) or patterns (`release/*`, `v*` for version tags, `*` for everything); each workflow shows its latest run among them. Empty: the default branch of each repository.
- **Branches to watch for one repository**: the same list for one repository, which replaces the previous one; empty to use it.

The installations are refreshed once a day, whatever the update interval.

### Repairs

- **Repository unreachable**: GitHub no longer returns a followed repository (deleted, or the token lost access to it). Its entities are unavailable; the repair offers to stop following it.
- **The GitHub token lacks a permission**: grant the listed permission to the token on GitHub.

## Dashboard card

The integration serves its own Lovelace card and loads it on every dashboard: there is nothing to add to the resources. It appears in the card picker as **GitHub Repositories**, or in YAML:

```yaml
type: custom:github-repositories-card
title: My GitHub
repositories: # optional, every followed repository by default
  - octocat/hello-world
sort: stars # name, stars, issues, pulls, open, activity or config (default: config with repositories, else name)
show_latest: true
show_account: true
```

The repositories needing attention (a failed workflow, an open pull request, or a repository GitHub no longer returns) come first under their own title, then the others; each group has its own sort menu, and the choice is kept in the browser. Unfolding a repository that needs attention says what to check, with links: each failed workflow opens its failed run, in "Open issues: 3 issues" and "Open pull requests: 5 pull requests", the counts open their list, and an unreachable repository's name opens its page. A globe or a padlock before the name tells a public repository from a private one, and opens the repository on GitHub. The header shows the number of open issues and open pull requests of the repositories shown. For each repository the card shows an Actions tile ("4/5": the followed workflows that are OK (their latest run did not fail: success, skipped, cancelled, running, or no run yet on the watched branches), out of the followed ones, with "(1 ignored)" for the hidden ones), the stars, forks, watchers, open issues, open and merged pull requests, discussions and release downloads, and the latest release, tag, commit, pull request, issue and discussion, each opening its page on GitHub. It also shows the installations of your integrations, one line per integration domain ("Installations • domain: <domain>" and its total, the most installed versions under it, from the Home Assistant analytics) and the counters of the account. The pill of the header counts the repositories needing attention ("To watch: 2", or "All good"), and so does the bubble of the header illustration, which also shows a pull request merged in the last minutes. A click on a counter or a line opens the more-info dialog of its sensor.

The options are `title`, `repositories`, `name_strip` (texts removed from the names shown, for example `bastgau/` and `ha-`), `sort`, `show_title`, `show_subtitle`, `show_latest`, `show_account`, `illustration` (`false` for a classic header), `illustration_theme` (`auto`, `day` or `night`) and `language`; the visual editor offers them all.

The card is extracted from [ha-github](https://github.com/juju35/ha-github) by juju35 (MIT) and reads the sensors of this integration instead of those of the native one.

## Debugging

To show the debug logs of the integration, add this to `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.github_repositories: debug
```

Debug logs can contain the names and URLs of your private repositories: check what you share. The diagnostics file (**Download diagnostics** on the integration entry) redacts the token and the names of the repositories.

## Frequently Asked Questions

### Does it count against the GitHub API rate limit?

Yes, the token's limits apply. Repository data is read with GraphQL in one query for up to 50 repositories. GitHub Actions use two REST calls per repository and refresh, sent as conditional requests: when nothing changed, GitHub answers "not modified", which does not count against the rate limit. With the default interval of 120 minutes, the cost stays far below the limit.

### Why is an entity unavailable instead of removed?

On purpose. When a workflow is deleted on GitHub, or an integration domain disappears, the entity becomes unavailable and is kept, so that a temporary problem never deletes entities used in your dashboards and automations. Delete the entity yourself from Home Assistant if you no longer want it.

### Why does a repository have no installations sensor?

The repository must contain `custom_components/<folder>/manifest.json`, and its `domain` must be listed in the Home Assistant analytics file, which requires the integration to be declared in [home-assistant/brands](https://github.com/home-assistant/brands).

## Development

The repository comes with a devcontainer: open it in VS Code and choose "Reopen in Container". Then:

```bash
scripts/lint     # ruff, pylint, pyright, docstring-linter, Prettier
scripts/test     # pytest with the coverage gate
node card/build.mjs   # builds the card from card/src (its JavaScript tests run with scripts/test)
scripts/develop  # Home Assistant on http://localhost:8123, configuration in ./config
```

The scripts are described in [scripts/README.md](scripts/README.md). The development environment is managed by [ha-dev-environment](https://github.com/bastgau/ha-dev-environment): `uvx --from copier copier update` brings in its changes.

## License

MIT, see [LICENSE](LICENSE). The card in `card/src/` comes from [ha-github](https://github.com/juju35/ha-github) by juju35, MIT, see its [LICENSE](custom_components/github_repositories/frontend/LICENSE).
