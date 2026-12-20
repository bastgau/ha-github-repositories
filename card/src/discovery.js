// ---------------------------------------------------------------------------
// Discovery
// ---------------------------------------------------------------------------
import { ICONS } from "./core.js";
import { safeUrl } from "./helpers.js";

// Counters of a repository: translation key, label key, icon, colour class.
export const REPO_STATS = [
  ["stargazers_count", "stars", ICONS.star, "star"],
  ["forks_count", "forks", ICONS.fork, "fork"],
  ["subscribers_count", "watchers", ICONS.eye, "watch"],
  ["issues_count", "issues", ICONS.issue, "issue"],
  ["pulls_count", "pulls", ICONS.pr, "pr"],
  ["merged_pulls_count", "merged_pulls", ICONS.merge, "merged"],
  ["discussions_count", "discussions", ICONS.forum, "disc"],
  ["latest_release_downloads", "downloads", ICONS.download, "dl"],
];

// Latest activity of a repository: translation key and icon (the label key is the translation key).
export const REPO_LATEST = [
  ["latest_release", ICONS.release],
  ["latest_tag", ICONS.tag],
  ["latest_commit", ICONS.commit],
  ["latest_pull_request", ICONS.pr],
  ["latest_issue", ICONS.issue],
  ["latest_discussion", ICONS.forum],
];

// Counters of the account.
export const USER_STATS = [
  ["followers", "followers", ICONS.group, "user"],
  ["following", "following", ICONS.account, "user"],
  ["public_repos", "public_repos", ICONS.code, "user"],
  ["private_repos", "private_repos", ICONS.lock, "user"],
  ["public_gists", "public_gists", ICONS.code, "user"],
];

export const USER_KEYS = new Set(USER_STATS.map(([k]) => k));

// The translation keys of the sensors of the GitHub Repositories integration, by the key the card uses for them.
export const ENTITY_KEYS = {
  stars: "stargazers_count",
  forks: "forks_count",
  watchers: "subscribers_count",
  open_issues: "issues_count",
  open_pull_requests: "pulls_count",
  merged_pull_requests: "merged_pulls_count",
  discussions: "discussions_count",
  latest_release_downloads: "latest_release_downloads",
  latest_release: "latest_release",
  latest_tag: "latest_tag",
  latest_commit: "latest_commit",
  latest_issue: "latest_issue",
  latest_pull_request: "latest_pull_request",
  latest_discussion: "latest_discussion",
  followers: "followers",
  following: "following",
  public_repositories: "public_repos",
  private_repositories: "private_repos",
  public_gists: "public_gists",
  installations: "installations",
  visibility: "visibility",
  latest_activity: "latest_activity",
  // binary sensors: the latest run of a followed workflow failed; the repository needs attention
  actions_status: "actions_problem",
  needs_attention: "needs_attention",
};

export const PLATFORM = "github_repositories";

/** The key the card uses for a sensor of the integration, from its translation key (null for any other sensor). */
export const keyOf = (e) => ENTITY_KEYS[e.translation_key] ?? null;

export let discoveryCache = null;

/**
 * The repositories and accounts of the GitHub Repositories integration, from the entity registry: one group per device (a
 * repository's device is named after its full name, owner/repo; an account's after its login), each with its
 * sensors by translation key. Cached until the entity or device registry changes.
 */
export const discover = (hass) => {
  if (
    discoveryCache &&
    discoveryCache.entities === hass.entities &&
    discoveryCache.devices === hass.devices
  )
    return discoveryCache.result;
  const groups = { repos: new Map(), users: new Map() };
  for (const e of Object.values(hass.entities || {})) {
    if (
      e.platform !== PLATFORM ||
      !/^(binary_)?sensor\./.test(String(e.entity_id)) ||
      e.hidden
    )
      continue;
    const key = keyOf(e);
    // The only binary sensors the card reads: the GitHub Actions problem and the need for attention.
    if (
      !key ||
      (e.entity_id.startsWith("binary_") &&
        key !== "actions_problem" &&
        key !== "needs_attention")
    )
      continue;
    const map = USER_KEYS.has(key) ? groups.users : groups.repos;
    const id = e.device_id || PLATFORM;
    if (!map.has(id)) {
      const dev = hass.devices?.[e.device_id];
      const name = dev?.name || "";
      map.set(id, {
        id,
        name,
        label: dev?.name_by_user || name || "GitHub",
        url:
          safeUrl(dev?.configuration_url) ||
          (name ? `https://github.com/${name}` : ""),
        s: {},
        installs: [],
      });
    }
    if (key === "installations") map.get(id).installs.push(e.entity_id);
    else map.get(id).s[key] = e.entity_id;
  }
  const result = {
    repos: [...groups.repos.values()],
    users: [...groups.users.values()],
  };
  discoveryCache = { entities: hass.entities, devices: hass.devices, result };
  return result;
};

export const trackedIds = (gh) =>
  [...gh.repos, ...gh.users].flatMap((g) => [
    ...Object.values(g.s),
    ...(g.installs || []),
  ]);

/** What a render depends on: the registries, the language, and the states of the GitHub sensors. */
export const renderSignature = (hass, config = {}) => {
  const gh = discover(hass);
  // Only the sensors the card can show: the repositories of `repositories` when set, the account unless hidden
  const want = new Set(
    (config?.repositories || [])
      .map((x) => String(x).trim().toLowerCase())
      .filter(Boolean),
  );
  const repos = want.size
    ? gh.repos.filter(
        (r) =>
          want.has(r.name.toLowerCase()) || want.has(r.label.toLowerCase()),
      )
    : gh.repos;
  const users = config?.show_account === false ? [] : gh.users;
  return [
    hass.entities,
    hass.devices,
    hass.language,
    hass.locale,
    hass.themes?.darkMode,
    config,
    ...trackedIds({ repos, users }).map((id) => hass.states[id]),
  ];
};

export const sameSignature = (a, b) =>
  !!a && a.length === b.length && a.every((v, i) => v === b[i]);

/** Selector finding the same focused element after a re-render, from its data-* attributes. */
export const focusSelector = (el) => {
  const d = el?.dataset;
  if (!d?.action && !d?.entity) return null;
  return ["action", "target", "entity"]
    .filter((k) => d[k] !== undefined)
    .map((k) => `[data-${k}="${String(d[k]).replace(/["\\]/g, "\\$&")}"]`)
    .join("");
};
