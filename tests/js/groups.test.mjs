import assert from "node:assert/strict";
import { test } from "node:test";
import { render } from "./setup.mjs";
import { entities, hass } from "./mock-states.mjs";

// The browser storage where the card keeps the sort chosen in each group.
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
};

const names = (html) =>
  [...html.matchAll(/class="repo-name" title="([^"]+)"/g)].map((m) => m[1]);

/** A fake Home Assistant with extra entities (entity id → device and translation key) and their states. */
const withEntities = (extra) => {
  const ents = { ...entities };
  const states = {};
  for (const [id, [device, key, state, attributes = {}]] of Object.entries(
    extra,
  )) {
    ents[id] = {
      entity_id: id,
      platform: "github_repositories",
      device_id: device,
      translation_key: key,
    };
    states[id] = { entity_id: id, state, attributes };
  }
  return { ...hass(states), entities: ents };
};

test("a repository whose needs-attention sensor is on comes first, under its own title", () => {
  store.clear();
  const h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": [
      "dev_parcel",
      "needs_attention",
      "on",
    ],
    "binary_sensor.home_assistant_core_needs_attention": [
      "dev_core",
      "needs_attention",
      "off",
    ],
    "binary_sensor.octocat_ha_weather_card_needs_attention": [
      "dev_weather",
      "needs_attention",
      "on",
    ],
  });
  const { html } = render({}, h);
  assert.match(html, /Repositories needing attention/);
  assert.match(html, /Other repositories/);
  assert.deepEqual(names(html), [
    "octocat/ha-parcel",
    "octocat/ha-weather-card",
    "home-assistant/core",
  ]);
  assert.equal((html.match(/data-sort-group=/g) || []).length, 2);
});

test("without any repository needing attention, a single group without title, with its sort menu", () => {
  store.clear();
  const { html } = render({}, hass());
  assert.doesNotMatch(html, /Repositories needing attention/);
  assert.doesNotMatch(html, /Other repositories/);
  assert.match(html, /data-sort-group="other"/);
  assert.match(html, /<option value="name" selected>By name<\/option>/);
  // `config` is only offered with the `repositories` option.
  assert.doesNotMatch(html, /value="config"/);
});

test("a globe for a public repository, a padlock for a private one", () => {
  store.clear();
  const h = withEntities({
    "sensor.home_assistant_core_visibility": [
      "dev_core",
      "visibility",
      "public",
    ],
    "sensor.octocat_ha_parcel_visibility": [
      "dev_parcel",
      "visibility",
      "private",
    ],
  });
  const { html } = render({}, h);
  assert.match(html, /class="visibility public" title="Public"/);
  assert.match(html, /class="visibility private" title="Private"/);
});

test("sorts by latest activity, open issues and open pull requests", () => {
  store.clear();
  const h = withEntities({
    "sensor.home_assistant_core_latest_activity": [
      "dev_core",
      "latest_activity",
      "2026-12-01T10:00:00+00:00",
    ],
    "sensor.octocat_ha_parcel_latest_activity": [
      "dev_parcel",
      "latest_activity",
      "2026-12-03T10:00:00+00:00",
    ],
  });
  assert.deepEqual(names(render({ sort: "activity" }, h).html), [
    "octocat/ha-parcel",
    "home-assistant/core",
    "octocat/ha-weather-card",
  ]);
  assert.deepEqual(
    names(render({ sort: "pulls" }, hass()).html)[0],
    "home-assistant/core",
  );
  assert.deepEqual(
    names(render({ sort: "issues" }, hass()).html)[0],
    "home-assistant/core",
  );
});

test("the sort chosen in a group is kept in the browser and wins over the option", () => {
  store.clear();
  const { card } = render({}, hass());
  store.set(card._sortStorageKey("other"), "stars");
  const { html } = render({}, hass());
  assert.match(html, /<option value="stars" selected>By stars<\/option>/);
  assert.deepEqual(names(html)[0], "home-assistant/core");
  // An unknown value stored is ignored.
  store.set(card._sortStorageKey("other"), "bogus");
  assert.match(render({}, hass()).html, /<option value="name" selected>/);
});

test("with the repositories option, the list order is offered and applied by default", () => {
  store.clear();
  const { html } = render(
    { repositories: ["octocat/ha-weather-card", "octocat/ha-parcel"] },
    hass(),
  );
  assert.match(
    html,
    /<option value="config" selected>In the list order<\/option>/,
  );
  assert.deepEqual(names(html), [
    "octocat/ha-weather-card",
    "octocat/ha-parcel",
  ]);
});
