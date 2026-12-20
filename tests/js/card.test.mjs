import assert from "node:assert/strict";
import { test } from "node:test";
import { render } from "./setup.mjs";
import { accountOnly, hass } from "./mock-states.mjs";

const names = (html) =>
  [...html.matchAll(/class="repo-name" title="([^"]+)"/g)].map((m) => m[1]);
const sensor = (entity_id, state, attributes = {}) => ({
  [entity_id]: { entity_id, state, attributes },
});

test("every repository folded and sorted by name, then the account", () => {
  const { html } = render({}, hass());
  assert.deepEqual(names(html), [
    "home-assistant/core",
    "octocat/ha-parcel",
    "octocat/ha-weather-card",
  ]);
  assert.equal((html.match(/repo-head toggle closed/g) || []).length, 3);
  assert.match(html, /Account · octocat/);
  assert.match(html, /Repositories: 3/);
  // 2614 + 642 + 3 + 1 open issues and pull requests.
  assert.match(html, /Open: 3,260/);
});

test("a click on a repository unfolds it with its counters and latest activity, a second click folds it", () => {
  const { card } = render({}, hass());
  card._action("repo", "dev_parcel");
  let html = card.shadowRoot.innerHTML;
  assert.match(html, /aria-expanded="true"/);
  assert.match(html, /Stars: 184/);
  assert.match(html, /Downloads: 412/);
  assert.match(html, /Latest release/);
  assert.match(html, /v1\.4\.0/);
  assert.match(html, /#97/);
  assert.match(html, /a81d0c9/);
  card._action("repo", "dev_parcel");
  html = card.shadowRoot.innerHTML;
  assert.doesNotMatch(html, /aria-expanded="true"/);
});

test("repositories: only those listed, in their order, and a single one always unfolded", () => {
  let { html } = render(
    { repositories: ["OCTOCAT/ha-weather-card", "home-assistant/core"] },
    hass(),
  );
  assert.deepEqual(names(html), [
    "octocat/ha-weather-card",
    "home-assistant/core",
  ]);
  ({ html } = render({ repositories: ["octocat/ha-parcel"] }, hass()));
  assert.doesNotMatch(html, /repo-head toggle/);
  assert.match(html, /Latest commit/);
  ({ html } = render(
    { repositories: ["octocat/ha-parcel"], show_latest: false },
    hass(),
  ));
  assert.doesNotMatch(html, /Latest commit/);
});

test("sort: by stars and by open issues and pull requests", () => {
  const h = hass(sensor("sensor.octocat_ha_weather_card_open_issues", "9"));
  assert.deepEqual(names(render({ sort: "stars" }, h).html), [
    "home-assistant/core",
    "octocat/ha-parcel",
    "octocat/ha-weather-card",
  ]);
  assert.deepEqual(
    names(
      render(
        {
          sort: "open",
          repositories: ["octocat/ha-parcel", "octocat/ha-weather-card"],
        },
        h,
      ).html,
    ),
    ["octocat/ha-weather-card", "octocat/ha-parcel"],
  );
});

test("nothing open, unknown counters, and no entity of the integration", () => {
  assert.match(
    render({ repositories: ["octocat/ha-weather-card"] }, hass()).html,
    /Nothing open/,
  );
  const off = (id) => sensor(id, "unavailable");
  const h = hass({
    ...off("sensor.octocat_ha_weather_card_open_issues"),
    ...off("sensor.octocat_ha_weather_card_open_pull_requests"),
  });
  assert.match(
    render({ repositories: ["octocat/ha-weather-card"] }, h).html,
    /class="chip muted"/,
  );
  assert.match(
    render({}, { states: {}, entities: {}, devices: {} }).html,
    /No GitHub entities found/,
  );
});

test("latest activity: only web links, values escaped", () => {
  const h = hass(
    sensor("sensor.octocat_ha_parcel_latest_issue", "<b>x</b>", {
      number: 5,
      url: "javascript:alert(1)",
    }),
  );
  const { html } = render({ repositories: ["octocat/ha-parcel"] }, h);
  assert.match(html, /&lt;b&gt;x&lt;\/b&gt;/);
  assert.doesNotMatch(html, /javascript:/);
});

test("the French card uses French labels", () => {
  const { html } = render(
    {},
    { ...hass(), language: "fr", locale: { language: "fr" } },
  );
  assert.match(html, /Dépôts : 3/);
});

test("no repository followed: a message and a button to the integration, the account still shown", () => {
  const { html } = render({}, { ...hass(), entities: accountOnly });
  assert.match(html, /No repository followed/);
  assert.match(
    html,
    /Add your repositories to the GitHub Repositories integration/,
  );
  assert.match(html, /data-action="integration"/);
  assert.match(html, /Account · octocat/);
  assert.match(html, /Followers/);
});

test("repositories that the integration does not follow: the message says so", () => {
  const { html } = render({ repositories: ["octocat/nope"] }, hass());
  assert.match(
    html,
    /None of the repositories of the card is followed by the GitHub Repositories integration/,
  );
});

test("the button opens the page of the integration", () => {
  const { card } = render({}, { ...hass(), entities: accountOnly });
  const pushed = [];
  globalThis.history = { pushState: (_state, _title, url) => pushed.push(url) };
  globalThis.dispatchEvent = (event) => pushed.push(event.type);
  card._action("integration");
  assert.deepEqual(pushed, [
    "/config/integrations/integration/github_repositories",
    "location-changed",
  ]);
});

test("a card limited to some repositories does not redraw when another repository's sensor changes", () => {
  const h = hass();
  const { card } = render(
    { repositories: ["octocat/ha-parcel"], show_account: false },
    h,
  );
  let draws = 0;
  const update = card._update.bind(card);
  card._update = () => {
    draws += 1;
    update();
  };
  const core = "sensor.home_assistant_core_stars";
  const parcel = "sensor.octocat_ha_parcel_stars";
  card.hass = {
    ...h,
    states: { ...h.states, [core]: { ...h.states[core], state: "1" } },
  };
  assert.equal(draws, 0);
  card.hass = {
    ...card.hass,
    states: {
      ...card.hass.states,
      [parcel]: { ...h.states[parcel], state: "2" },
    },
  };
  assert.equal(draws, 1);
});

test("installations: one line per integration with its total, and its most installed versions", () => {
  const { card } = render({}, hass());
  card._action("repo", "dev_parcel");
  const html = card.shadowRoot.innerHTML;
  // One line per domain: "Installations • domain: <domain>" and its total, no separate title line.
  assert.match(
    html,
    /<span class="k">Installations • domain: parcel<\/span><span class="v">849<\/span>/,
  );
  assert.match(
    html,
    /<span class="k">Installations • domain: parcel_extra<\/span><span class="v">12<\/span>/,
  );
  assert.doesNotMatch(
    html,
    /section-title[^>]*>[^<]*<[^>]*>[^<]*<span class="label">Installations/,
  );
  assert.match(
    html,
    /data-entity="sensor\.octocat_ha_parcel_installations_parcel"/,
  );
  // Five versions, then the number of the others.
  assert.match(html, /<b>1\.4\.0<\/b>700/);
  assert.match(html, /<b>1\.1\.0<\/b>6/);
  assert.doesNotMatch(html, /<b>1\.0\.0<\/b>/);
  assert.match(html, /<span class="ver">\+1<\/span>/);
});

test("installations: nothing for a repository without them, and an unavailable sensor is left out", () => {
  const { card } = render({}, hass());
  card._action("repo", "dev_weather");
  assert.doesNotMatch(card.shadowRoot.innerHTML, /Installations/);
  const off = sensor(
    "sensor.octocat_ha_parcel_installations_parcel",
    "unavailable",
  );
  const { card: other } = render({}, hass(off));
  other._action("repo", "dev_parcel");
  assert.doesNotMatch(other.shadowRoot.innerHTML, /domain: parcel<\/span>/);
  assert.match(other.shadowRoot.innerHTML, /domain: parcel_extra<\/span>/);
});
