import assert from "node:assert/strict";
import { test } from "node:test";
import "./setup.mjs";
import { devices, entities, states } from "./mock-states.mjs";
import { ENTITY_KEYS, discover, keyOf } from "../../card/src/discovery.js";
import { safeUrl } from "../../card/src/helpers.js";

test("repositories and accounts are grouped by device, sensors by translation key", () => {
  const gh = discover({ states, entities, devices });
  assert.deepEqual(gh.repos.map((r) => r.name).sort(), [
    "home-assistant/core",
    "octocat/ha-parcel",
    "octocat/ha-weather-card",
  ]);
  assert.deepEqual(
    gh.users.map((u) => u.name),
    ["octocat"],
  );
  const core = gh.repos.find((r) => r.name === "home-assistant/core");
  assert.equal(core.s.stargazers_count, "sensor.home_assistant_core_stars");
  assert.equal(
    core.s.pulls_count,
    "sensor.home_assistant_core_open_pull_requests",
  );
  assert.equal(core.url, "https://github.com/home-assistant/core");
  assert.equal(
    gh.users[0].s.public_repos,
    "sensor.octocat_public_repositories",
  );
});

test("every sensor of the integration that the card shows is mapped, the others are not", () => {
  assert.equal(keyOf({ translation_key: "stars" }), "stargazers_count");
  assert.equal(keyOf({ translation_key: "watchers" }), "subscribers_count");
  assert.equal(
    keyOf({ translation_key: "latest_release_downloads" }),
    "latest_release_downloads",
  );
  assert.equal(
    keyOf({ translation_key: "public_repositories" }),
    "public_repos",
  );
  assert.equal(keyOf({ translation_key: "visibility" }), "visibility");
  assert.equal(keyOf({ translation_key: "actions_status" }), "actions_problem");
  assert.equal(
    keyOf({ translation_key: "needs_attention" }),
    "needs_attention",
  );
  assert.equal(keyOf({ translation_key: "repository_type" }), null);
  assert.equal(keyOf({ translation_key: "workflow" }), null);
  assert.equal(keyOf({ entity_id: "sensor.x_stars" }), null);
  assert.equal(Object.keys(ENTITY_KEYS).length, 23);
});

test("the installations sensors of a repository are listed, one per integration domain", () => {
  const { repos } = discover({ states, entities, devices });
  assert.deepEqual(repos.find((r) => r.id === "dev_parcel").installs.sort(), [
    "sensor.octocat_ha_parcel_installations_parcel",
    "sensor.octocat_ha_parcel_installations_parcel_extra",
  ]);
  assert.deepEqual(repos.find((r) => r.id === "dev_weather").installs, []);
});

test("other platforms, hidden entities and other domains are left out", () => {
  const extra = {
    "sensor.other_stars": {
      entity_id: "sensor.other_stars",
      platform: "github",
      translation_key: "stars",
    },
    "sensor.hidden_stars": {
      entity_id: "sensor.hidden_stars",
      platform: "github_repositories",
      translation_key: "stars",
      device_id: "h",
      hidden: true,
    },
    "binary_sensor.x": {
      entity_id: "binary_sensor.x",
      platform: "github_repositories",
      translation_key: "stars",
      device_id: "b",
    },
  };
  const gh = discover({ states, entities: { ...entities, ...extra }, devices });
  assert.equal(gh.repos.length, 3);
});

test("a renamed device keeps its owner/repo name and shows the new name", () => {
  const renamed = {
    ...devices,
    dev_parcel: { ...devices.dev_parcel, name_by_user: "Parcel" },
  };
  const r = discover({ states, entities, devices: renamed }).repos.find(
    (x) => x.id === "dev_parcel",
  );
  assert.equal(r.name, "octocat/ha-parcel");
  assert.equal(r.label, "Parcel");
});

test("only web links are kept", () => {
  assert.equal(safeUrl("https://github.com/a/b"), "https://github.com/a/b");
  assert.equal(safeUrl("javascript:alert(1)"), "");
  assert.equal(safeUrl(undefined), "");
});
