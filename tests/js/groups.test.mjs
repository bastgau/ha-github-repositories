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

test("a sort chosen in a menu is drawn at once, also when a press seemed to be held", () => {
  store.clear();
  const { card } = render({}, hass());
  // The native menu's release happens outside the page: the card may believe a press is still held.
  card._pressing = true;
  card._onSortChange("other", "stars");
  const html = card.shadowRoot.innerHTML;
  assert.match(html, /<option value="stars" selected>By stars<\/option>/);
  assert.deepEqual(names(html)[0], "home-assistant/core");
  assert.equal(store.get(card._sortStorageKey("other")), "stars");
});

test("an unfolded repository needing attention says what to check, with links", () => {
  store.clear();
  const h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": [
      "dev_parcel",
      "needs_attention",
      "on",
      { reasons: ["ci_failure", "open_pull_requests"] },
    ],
    "binary_sensor.octocat_ha_parcel_github_actions": [
      "dev_parcel",
      "actions_status",
      "on",
      {
        failing_workflows: ["Test", "Release"],
        failing_runs: [
          {
            name: "Test",
            url: "https://github.com/octocat/ha-parcel/actions/runs/11",
          },
          {
            name: "Release",
            url: "https://github.com/octocat/ha-parcel/actions/runs/12",
          },
        ],
      },
    ],
  });
  const { card } = render({}, h);
  assert.doesNotMatch(card.shadowRoot.innerHTML, /class="attention-note"/);
  card._action("repo", "dev_parcel");
  const html = card.shadowRoot.innerHTML;
  // Each failed workflow opens its failed run; the number of pull requests opens their list.
  assert.match(
    html,
    /Failed workflow: <a class="inline" href="https:\/\/github\.com\/octocat\/ha-parcel\/actions\/runs\/11"[^>]*>Test<\/a>, <a class="inline" href="https:\/\/github\.com\/octocat\/ha-parcel\/actions\/runs\/12"[^>]*>Release<\/a>/,
  );
  assert.match(
    html,
    /Open pull requests: <a class="inline" href="https:\/\/github\.com\/octocat\/ha-parcel\/pulls"[^>]*>1 pull request<\/a>/,
  );
  assert.doesNotMatch(html, /no longer returns/);
});

test("an unreachable repository links its name in the note", () => {
  store.clear();
  const h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": [
      "dev_parcel",
      "needs_attention",
      "on",
      { reasons: ["unreachable"] },
    ],
  });
  const { card } = render({}, h);
  card._action("repo", "dev_parcel");
  assert.match(
    card.shadowRoot.innerHTML,
    /GitHub no longer returns the repository <a class="inline" href="https:\/\/github\.com\/octocat\/ha-parcel"[^>]*>octocat\/ha-parcel<\/a> \(deleted/,
  );
});

test("name_strip removes texts from the names shown, and the sort by name follows them", () => {
  store.clear();
  const { html } = render({ name_strip: ["octocat/", "ha-", "/core"] }, hass());
  // home-assistant/core -> "home-assistant" (only "/core" removed); octocat/ha-parcel -> "parcel".
  assert.match(
    html,
    /<span class="repo-name" title="octocat\/ha-parcel">parcel<\/span>/,
  );
  assert.match(
    html,
    /<span class="repo-name" title="home-assistant\/core">home-assistant<\/span>/,
  );
  assert.match(
    html,
    /<span class="repo-name" title="octocat\/ha-weather-card">weather-card<\/span>/,
  );
  // Nothing left: the full name.
  assert.match(
    render({ name_strip: ["octocat/ha-parcel"] }, hass()).html,
    /title="octocat\/ha-parcel">octocat\/ha-parcel<\/span>/,
  );
});

test("the logo opens the repository, without a link on the right; the header counts issues and pull requests", () => {
  store.clear();
  const { html } = render({}, hass());
  assert.match(
    html,
    /<a class="repo-logo" href="https:\/\/github\.com\/octocat\/ha-parcel"/,
  );
  assert.doesNotMatch(
    html,
    /<a class="link" href="https:\/\/github\.com\/octocat\/ha-parcel"/,
  );
  // 2614 + 3 + 0 open issues, 642 + 1 + 0 open pull requests.
  assert.match(html, /Issues: 2\.6K/);
  assert.match(html, /Pull requests: 643/);
});

test("open issues needing attention are listed and link to the issues", () => {
  store.clear();
  const h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": [
      "dev_parcel",
      "needs_attention",
      "on",
      { reasons: ["open_issues"], open_issues: 2, open_pull_requests: 0 },
    ],
  });
  const { card } = render({}, h);
  card._action("repo", "dev_parcel");
  const html = card.shadowRoot.innerHTML;
  assert.match(
    html,
    /Open issues: <a class="inline" href="https:\/\/github\.com\/octocat\/ha-parcel\/issues"[^>]*>2 issues<\/a>/,
  );
  assert.doesNotMatch(html, /Open pull requests:/);
});

test("the header pill counts the repositories needing attention", () => {
  store.clear();
  const on = (device, state) => [
    device,
    "needs_attention",
    state,
    { reasons: [] },
  ];
  let h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": on("dev_parcel", "on"),
    "binary_sensor.home_assistant_core_needs_attention": on("dev_core", "on"),
    "binary_sensor.octocat_ha_weather_card_needs_attention": on(
      "dev_weather",
      "off",
    ),
  });
  assert.match(render({}, h).html, /class="chip open"[^>]*>.*To watch: 2/s);
  h = withEntities({
    "binary_sensor.octocat_ha_parcel_needs_attention": on("dev_parcel", "off"),
  });
  assert.match(render({}, h).html, /class="chip good"[^>]*>.*All good/s);
});

test("an Actions tile shows the succeeded workflows out of the followed ones, and the ignored ones", () => {
  store.clear();
  const h = withEntities({
    "binary_sensor.octocat_ha_parcel_github_actions": [
      "dev_parcel",
      "actions_status",
      "on",
      { workflows_followed: 5, workflows_succeeded: 4, workflows_ignored: 1 },
    ],
  });
  const { card } = render({}, h);
  card._action("repo", "dev_parcel");
  const html = card.shadowRoot.innerHTML;
  assert.match(
    html,
    /class="tile clickable actions-bad" data-entity="binary_sensor\.octocat_ha_parcel_github_actions"/,
  );
  assert.match(
    html,
    /<div class="k">Actions<\/div><div class="v">4\/5 <span class="ignored">\(1 ignored\)<\/span><\/div>/,
  );

  const none = withEntities({
    "binary_sensor.octocat_ha_parcel_github_actions": [
      "dev_parcel",
      "actions_status",
      "off",
      { workflows_followed: 6, workflows_succeeded: 6, workflows_ignored: 0 },
    ],
  });
  const { card: other } = render({}, none);
  other._action("repo", "dev_parcel");
  assert.match(
    other.shadowRoot.innerHTML,
    /actions-ok[^>]*>.*<div class="v">6\/6<\/div>/s,
  );
});
