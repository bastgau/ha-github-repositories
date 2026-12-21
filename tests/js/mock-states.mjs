// A fake Home Assistant, shaped like the entities of the GitHub Repositories integration: the entity registry
// (platform and translation key, as `hass.entities` gives them), the device registry and the states. Three
// repositories (one device each, named owner/repo) and the account of the token.
const REPOS = {
  dev_core: {
    name: "home-assistant/core",
    stats: {
      stars: 78412,
      forks: 33187,
      watchers: 1384,
      open_issues: 2614,
      open_pull_requests: 642,
      merged_pull_requests: 61208,
      discussions: 0,
    },
    latest: {
      latest_release: [
        "2026.11.1",
        {
          tag: "2026.11.1",
          url: "https://github.com/home-assistant/core/releases/tag/2026.11.1",
        },
      ],
      latest_tag: [
        "2026.11.1",
        { url: "https://github.com/home-assistant/core/commit/4f9c2e1a7b3d" },
      ],
      latest_commit: [
        "Bump the recorder schema to version 52",
        {
          sha: "4f9c2e1a7b3d",
          url: "https://github.com/home-assistant/core/commit/4f9c2e1a7b3d",
        },
      ],
      latest_pull_request: [
        "Add diagnostics to the GitHub integration",
        {
          number: 155412,
          url: "https://github.com/home-assistant/core/pull/155412",
        },
      ],
      latest_issue: [
        "Energy dashboard shows the wrong unit after an update",
        {
          number: 155398,
          url: "https://github.com/home-assistant/core/issues/155398",
        },
      ],
    },
  },
  dev_parcel: {
    name: "octocat/ha-parcel",
    stats: {
      stars: 184,
      forks: 12,
      watchers: 6,
      open_issues: 3,
      open_pull_requests: 1,
      merged_pull_requests: 96,
      latest_release_downloads: 412,
    },
    latest: {
      latest_release: [
        "v1.4.0",
        {
          tag: "v1.4.0",
          url: "https://github.com/octocat/ha-parcel/releases/tag/v1.4.0",
        },
      ],
      latest_commit: [
        "feat: delivery window on the card",
        {
          sha: "a81d0c93e2f4",
          url: "https://github.com/octocat/ha-parcel/commit/a81d0c93e2f4",
        },
      ],
      latest_pull_request: [
        "Translations: Greek and Latvian",
        { number: 97, url: "https://github.com/octocat/ha-parcel/pull/97" },
      ],
      latest_issue: [
        "Carrier logo missing for a new carrier",
        { number: 94, url: "https://github.com/octocat/ha-parcel/issues/94" },
      ],
    },
  },
  dev_weather: {
    name: "octocat/ha-weather-card",
    stats: {
      stars: 57,
      forks: 4,
      watchers: 3,
      open_issues: 0,
      open_pull_requests: 0,
      merged_pull_requests: 41,
      latest_release_downloads: 128,
    },
    latest: {
      latest_release: [
        "v2.1.0",
        {
          tag: "v2.1.0",
          url: "https://github.com/octocat/ha-weather-card/releases/tag/v2.1.0",
        },
      ],
      latest_commit: [
        "fix: pollen levels in the forecast",
        {
          sha: "c0ffee42d1b7",
          url: "https://github.com/octocat/ha-weather-card/commit/c0ffee42d1b7",
        },
      ],
    },
  },
};

// Installations of the integrations found in a repository: one sensor per domain, named after it.
const INSTALLS = {
  dev_parcel: {
    parcel: [
      849,
      {
        domain: "parcel",
        versions: {
          "1.4.0": 700,
          "1.3.0": 90,
          "1.2.1": 37,
          "1.2.0": 12,
          "1.1.0": 6,
          "1.0.0": 4,
        },
      },
    ],
    parcel_extra: [12, { domain: "parcel_extra", versions: { "0.1.0": 12 } }],
  },
};

const USER = {
  id: "dev_user",
  name: "octocat",
  stats: {
    followers: 1240,
    following: 38,
    public_repositories: 42,
    public_gists: 7,
  },
};

export const states = {};
export const entities = {};
export const devices = {};

const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_");
const add = (deviceId, deviceName, key, state, attributes = {}) => {
  const id = `sensor.${slug(deviceName)}_${key}`;
  states[id] = { entity_id: id, state: String(state), attributes };
  entities[id] = {
    entity_id: id,
    platform: "github_repositories",
    device_id: deviceId,
    translation_key: key,
  };
  return id;
};

for (const [deviceId, r] of Object.entries(REPOS)) {
  devices[deviceId] = {
    id: deviceId,
    name: r.name,
    configuration_url: `https://github.com/${r.name}`,
  };
  for (const [key, v] of Object.entries(r.stats))
    add(deviceId, r.name, key, v, { state_class: "measurement" });
  for (const [key, [state, attributes]] of Object.entries(r.latest))
    add(deviceId, r.name, key, state, attributes);
}
for (const [deviceId, list] of Object.entries(INSTALLS)) {
  for (const [domain, [total, attributes]] of Object.entries(list)) {
    const id = `sensor.${slug(REPOS[deviceId].name)}_installations_${domain}`;
    states[id] = { entity_id: id, state: String(total), attributes };
    entities[id] = {
      entity_id: id,
      platform: "github_repositories",
      device_id: deviceId,
      translation_key: "installations",
    };
  }
}
devices[USER.id] = {
  id: USER.id,
  name: USER.name,
  configuration_url: `https://github.com/${USER.name}`,
};
for (const [key, v] of Object.entries(USER.stats))
  add(USER.id, USER.name, key, v, { state_class: "measurement" });

export const hass = (extra = {}) => ({
  states: { ...states, ...extra },
  entities,
  devices,
  language: "en",
  locale: { language: "en" },
});

/** The account alone: the integration set up without any repository. */
export const accountOnly = Object.fromEntries(
  Object.entries(entities).filter(([, e]) => e.device_id === USER.id),
);
