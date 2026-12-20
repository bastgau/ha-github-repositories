// ---------------------------------------------------------------------------
// Cards
// ---------------------------------------------------------------------------
import { ICONS, textWidth } from "./core.js";
import {
  esc,
  fireMoreInfo,
  fmtCount,
  fmtFull,
  fmtLang,
  inDialog,
  isUnknown,
  safeUrl,
  svgIcon,
  t,
  watchOutside,
} from "./helpers.js";
import {
  REPO_LATEST,
  REPO_STATS,
  USER_STATS,
  discover,
  focusSelector,
  renderSignature,
  sameSignature,
} from "./discovery.js";
import {
  BANNER_STYLE,
  BASE_STYLE,
  FULL_STYLE,
  GH_MERGE_MS,
  GH_STATE_COLOR,
  INTEGRATION_PATH,
  ghIsNight,
  ghSceneSvg,
  navigate,
} from "./styles.js";
import { rcMorph } from "./in-place-redraw.js";

export let ghUid = 0;

// Versions listed under the installations of an integration (the most installed first).
const MAX_VERSIONS = 5;

// Sorts of a group of repositories; `config` (the order of the `repositories` option) only when that option is set.
export const SORTS = ["name", "stars", "issues", "pulls", "open", "activity", "config"];
// Where the sort chosen in a group is kept, per browser.
const SORT_STORAGE = "github-repositories-card:sort";

export class GitHubBase extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._uid = ++ghUid;
    this._html = "";
    this._openRepo = null;
    // No rewrite of the card between a press and its click: Home Assistant updates the card several times a second,
    // and a rewrite under the pointer replaces the element pressed, so that the click lands on the card itself and
    // does nothing. The update held back is drawn once released: by the click (registered before the card's own
    // handler, which renders at once), else right after the release.
    this._onPress = (ev) => {
      // A native menu (the sort of a group) is released in the browser's own list, outside the page: the release
      // would never come back here and the card would stay held. It is redrawn by its change event instead.
      if (ev?.composedPath?.()[0]?.localName === "select") return;
      this._byPointer = true;
      this._pressing = true;
      window.addEventListener("pointerup", this._onPressEnd, true);
      window.addEventListener("pointercancel", this._onPressEnd, true);
    };
    this._onPressEnd = () => {
      window.removeEventListener("pointerup", this._onPressEnd, true);
      window.removeEventListener("pointercancel", this._onPressEnd, true);
      setTimeout(() => {
        this._pressing = false;
        if (this._dirty) this._update();
      }, 0);
    };
    this._onPressClick = (ev) => {
      if (ev.detail === 0) this._byPointer = false;
      this._pressing = false;
    };
    this.shadowRoot.addEventListener("pointerdown", this._onPress);
    this.shadowRoot.addEventListener("click", this._onPressClick);
    // From the keyboard, the focus is kept across rewrites (with the pointer it would draw the focus ring).
    this.shadowRoot.addEventListener("keydown", () => {
      this._byPointer = false;
    });
    this.shadowRoot.addEventListener("click", (ev) => {
      const path = ev.composedPath();
      // A link to GitHub opens in a new tab: no other action.
      if (path.some((n) => n.localName === "a")) return;
      const action = path.find((n) => n.dataset?.action);
      if (action)
        return this._action(action.dataset.action, action.dataset.target, ev);
      const el = path.find((n) => n.dataset?.entity);
      if (el) fireMoreInfo(this, el.dataset.entity);
    });
    this.shadowRoot.addEventListener("keydown", (ev) => {
      if (
        (ev.key === "Enter" || ev.key === " ") &&
        ev.target?.getAttribute?.("role") === "button"
      ) {
        ev.preventDefault();
        ev.target.click();
      }
    });
    // The sort menu of a group: kept in the browser, then redrawn.
    this.shadowRoot.addEventListener("change", (ev) => {
      const group = ev.target?.dataset?.sortGroup;
      if (group) this._onSortChange(group, ev.target.value);
    });
    // A tap elsewhere folds the unfolded repository (as in ha-carburants-france).
    this._outside = watchOutside(
      (ev) => !ev.composedPath().includes(this) && !inDialog(ev),
      () => {
        if (this._openRepo === null) return;
        this._openRepo = null;
        this._update();
      },
    );
  }

  connectedCallback() {
    this._outside.on();
    if (!this._fitObserver && typeof ResizeObserver === "function")
      this._fitObserver = new ResizeObserver(() => this._fitPill());
    this._fitObserver?.observe(this);
    document.fonts?.ready?.then(() => this._fitPill());
    // Back on the page after leaving it: rendered again in its default state.
    if (this._hass && this._config) this._update();
  }

  // The banner's status pill, measured after each render and on a new width (in every language): it sits on the
  // title's row, right after the title, only when the whole title and the pill's whole label fit there; otherwise it
  // takes a line of its own under the subtitle (.below), the title whole on its row (cut only when it does not fit
  // alone) and the subtitle on one line. When the three lines do not fit in the banner above the ground strip, or
  // the label does not fit its line, the pill shows its dot alone (.dot-only): beside the title when the whole title
  // leaves it room, else under the subtitle.
  _fitPill() {
    for (const t of this.shadowRoot?.querySelectorAll?.(".htext .titles") ||
      []) {
      const row = t.querySelector(".title-row");
      const chips = row ? [...row.querySelectorAll(":scope > .chip")] : [];
      if (!chips[0]?.getBoundingClientRect) continue;
      t.classList.remove("below", "dot-only");
      const name = row.querySelector(".name");
      const gap = parseFloat(getComputedStyle(row).columnGap) || 0;
      const room = row.getBoundingClientRect().width;
      const title =
        name && getComputedStyle(name).display !== "none"
          ? textWidth(name) + gap
          : 0;
      const pills = () =>
        chips.reduce(
          (w, c) => w + c.getBoundingClientRect().width,
          gap * (chips.length - 1),
        );
      if (title + pills() <= room) continue;
      t.classList.add("below");
      const banner = t.closest(".banner") || t;
      const ground = banner.querySelector(".gh-ground");
      const floor = ground
        ? ground.getBoundingClientRect().top
        : banner.getBoundingClientRect().bottom;
      const box = t.getBoundingClientRect();
      const whole = chips.every((c) => {
        const tx = c.querySelector(".chip-text");
        return !tx || tx.scrollWidth <= tx.clientWidth + 0.5;
      });
      if (
        whole &&
        box.bottom <= floor + 0.5 &&
        box.top >= banner.getBoundingClientRect().top - 0.5
      )
        continue;
      t.classList.add("dot-only");
      if (title + pills() <= room) t.classList.remove("below");
    }
  }

  disconnectedCallback() {
    this._fitObserver?.disconnect();
    this._pressing = this._dirty = false;
    window.removeEventListener("pointerup", this._onPressEnd, true);
    window.removeEventListener("pointercancel", this._onPressEnd, true);
    this._outside.off();
    clearTimeout(this._mergeTimer);
    // Left (another dashboard view, a conditional card hidden): the repository folds back.
    this._openRepo = null;
  }

  set hass(hass) {
    this._hass = hass;
    const sig = renderSignature(hass, this._config);
    if (sameSignature(this._sig, sig)) return;
    this._sig = sig;
    this._update();
  }

  get hass() {
    return this._hass;
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    if (
      config.repositories !== undefined &&
      !Array.isArray(config.repositories)
    )
      throw new Error("repositories must be a list of owner/repo names");
    this._config = { ...config };
    this._mergedKey = this._mergedAt = null;
    // show_title / show_subtitle: the header's title / subtitle, hidden by the stylesheet
    this.toggleAttribute?.("hide-title", config.show_title === false);
    this.toggleAttribute?.("hide-subtitle", config.show_subtitle === false);
    this._html = "";
    this._update();
  }

  _action(action, target) {
    if (action === "integration") return navigate(INTEGRATION_PATH);
    if (action === "repo") {
      this._openRepo = this._openRepo === target ? null : target;
      this._update();
    }
  }

  _t(key) {
    return t(this._hass, this._config, key);
  }

  _loc() {
    return fmtLang(this._hass, this._config);
  }

  _s(id) {
    return id ? this._hass.states[id] : undefined;
  }

  /** A counter sensor as a number, or null when missing, unavailable or not a number. */
  _num(id) {
    const s = this._s(id);
    if (isUnknown(s)) return null;
    const v = Number.parseFloat(s.state);
    return Number.isFinite(v) ? v : null;
  }

  _update() {
    if (!this._hass || !this._config) return;
    // Held back under a press (see the constructor): drawn once released.
    if (this._pressing) {
      this._dirty = true;
      return;
    }
    this._dirty = false;
    const html = this._render();
    if (html !== this._html) {
      // Kept across the rewrite for the keyboard only (with the pointer it would draw the focus ring).
      const focused = this._byPointer
        ? null
        : focusSelector(this.shadowRoot.activeElement);
      this._html = html;
      // In place (see rcMorph): the nodes stay, so the card keeps its height, its animations and its focus.
      rcMorph(this.shadowRoot, html);
      this._fitPill();
      if (focused)
        this.shadowRoot.querySelector(focused)?.focus({ preventScroll: true });
    }
  }

  /** Open issues and pull requests of a repository (null when neither is known). */
  _openCount(r) {
    const a = this._num(r.s.issues_count);
    const b = this._num(r.s.pulls_count);
    return a === null && b === null ? null : (a || 0) + (b || 0);
  }

  /** The repositories shown: those with a state, restricted to `repositories` (owner/repo, any case) when set. */
  _repos() {
    const gh = discover(this._hass);
    let list = gh.repos.filter((r) =>
      Object.values(r.s).some((id) => this._hass.states[id]),
    );
    const want = this._wanted();
    if (want.length) list = list.filter((r) => this._rank(r) !== Infinity);
    return list;
  }

  /** The `repositories` option, lower-cased. */
  _wanted() {
    return (this._config.repositories || [])
      .map((x) => String(x).trim().toLowerCase())
      .filter(Boolean);
  }

  /** Position of a repository in the `repositories` option (Infinity when absent). */
  _rank(r) {
    const i = this._wanted().findIndex(
      (w) => w === r.name.toLowerCase() || w === r.label.toLowerCase(),
    );
    return i < 0 ? Infinity : i;
  }

  /** The sorts offered: `config` only with the `repositories` option. */
  _sorts() {
    return this._wanted().length ? SORTS : SORTS.filter((s) => s !== "config");
  }

  /** A sort chosen in the menu of a group: kept in the browser, then drawn at once. */
  _onSortChange(group, value) {
    try {
      globalThis.localStorage.setItem(this._sortStorageKey(group), value);
    } catch {
      // Storage refused (private mode): the choice lasts while the card is shown.
    }
    this._sortChoice = { ...(this._sortChoice || {}), [group]: value };
    // Not held by a press: the menu's own release happens outside the page.
    this._pressing = false;
    this._update();
  }

  _sortStorageKey(group) {
    const c = this._config;
    return `${SORT_STORAGE}:${group}:${c.title || ""}:${this._wanted().join(",")}`;
  }

  /**
   * The sort of a group: the one chosen in its menu (kept in the browser), else the `sort` option, else the order of
   * `repositories` when set, else by name.
   */
  _groupSort(group) {
    const sorts = this._sorts();
    let chosen = this._sortChoice?.[group];
    if (chosen === undefined) {
      try {
        chosen = globalThis.localStorage.getItem(this._sortStorageKey(group));
      } catch {
        chosen = null;
      }
    }
    if (sorts.includes(chosen)) return chosen;
    if (sorts.includes(this._config.sort)) return this._config.sort;
    return this._wanted().length ? "config" : "name";
  }

  /** Date of the latest activity of a repository, in milliseconds (null when unknown). */
  _activity(r) {
    const s = this._s(r.s.latest_activity);
    if (isUnknown(s)) return null;
    const t = Date.parse(s.state);
    return Number.isNaN(t) ? null : t;
  }

  /** The repositories sorted: by name, the `repositories` order, or the most first (unknown last, ties by name). */
  _sorted(list, sort) {
    const byName = (a, b) =>
      this._displayName(a).localeCompare(this._displayName(b));
    const out = [...list];
    if (sort === "config") return out.sort((a, b) => this._rank(a) - this._rank(b));
    if (sort === "name") return out.sort(byName);
    const value = (r) => {
      if (sort === "stars") return this._num(r.s.stargazers_count);
      if (sort === "issues") return this._num(r.s.issues_count);
      if (sort === "pulls") return this._num(r.s.pulls_count);
      if (sort === "activity") return this._activity(r);
      return this._openCount(r);
    };
    return out.sort((a, b) => (value(b) ?? -1) - (value(a) ?? -1) || byName(a, b));
  }

  /**
   * A repository needs attention when its "Needs attention" sensor of the integration is on (a followed workflow
   * failed, a pull request is open, or GitHub no longer returns it).
   */
  _needsAttention(r) {
    return this._s(r.s.needs_attention)?.state === "on";
  }


  /** Title of a group (none for the only group) and its sort menu, on the right. */
  _groupHead(group, title) {
    const sort = this._groupSort(group);
    const options = this._sorts()
      .map(
        (v) =>
          `<option value="${v}"${v === sort ? " selected" : ""}>${esc(this._t(`sort_${v}`))}</option>`,
      )
      .join("");
    const label = esc(this._t("sort"));
    const icon = group === "attention" ? svgIcon(ICONS.alert) : "";
    return `<div class="group-head ${group}">${icon}<span class="label">${title ? esc(title) : ""}</span>
        <select class="sort" data-sort-group="${group}" title="${label}" aria-label="${label}">${options}</select></div>`;
  }

  _users() {
    if (this._config.show_account === false) return [];
    return discover(this._hass).users.filter((u) =>
      Object.values(u.s).some((id) => this._hass.states[id]),
    );
  }

  _sum(repos, key) {
    const values = repos
      .map((r) => this._num(r.s[key]))
      .filter((v) => v !== null);
    return values.length ? values.reduce((a, b) => a + b, 0) : null;
  }

  /** Overall status: the open issues and pull requests of the repositories shown. */
  _status(repos) {
    if (!repos.length) return { cls: "muted", text: this._t("no_repos") };
    const n = this._attentionCount(repos);
    if (n === null) return { cls: "muted", text: this._t("unknown") };
    return n
      ? {
          cls: "open",
          text: this._t("attention_n").replace("{n}", fmtFull(n, this._loc())),
        }
      : { cls: "good", text: this._t("attention_none") };
  }

  /**
   * How many of the repositories shown need attention (their "Needs attention" sensor is on); null when none of
   * them has a known state.
   */
  _attentionCount(repos) {
    const states = repos
      .map((r) => this._s(r.s.needs_attention))
      .filter((st) => st && !isUnknown(st));
    if (!states.length) return null;
    return states.filter((st) => st.state === "on").length;
  }

  _header(repos) {
    const st = this._status(repos);
    // Without a repository, the message under the header says so: no pill.
    const chip = repos.length
      ? `<span class="chip ${st.cls}" title="${esc(st.text)}" aria-label="${esc(st.text)}"><span class="dot"></span><span class="chip-text">${esc(st.text)}</span></span>`
      : "";
    const stars = this._sum(repos, "stargazers_count");
    const issues = this._sum(repos, "issues_count");
    const pulls = this._sum(repos, "pulls_count");
    const sub = [
      repos.length ? this._t("repos_n").replace("{n}", repos.length) : "",
      stars !== null ? `★ ${fmtCount(stars, this._loc())}` : "",
      issues !== null
        ? `${this._t("issues")}: ${fmtCount(issues, this._loc())}`
        : "",
      pulls !== null
        ? `${this._t("pulls")}: ${fmtCount(pulls, this._loc())}`
        : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const titles = `<div class="titles">
          <div class="title-row"><div class="name">${esc(this._config.title || "GitHub")}</div>${chip}</div>
          <div class="sub" title="${esc(sub)}">${esc(sub)}</div>
        </div>`;
    // Classic header (illustration: false): the round tinted GitHub icon, the title and the subtitle.
    if (this._config.illustration === false)
      return `
      <div class="header">
        <span class="logo" aria-hidden="true">${svgIcon(ICONS.github)}</span>
        ${titles}
      </div>`;
    const il = this._illus(repos);
    const cls = `banner gh-${il.state}${ghIsNight(this._hass, this._config) ? " night" : ""}`;
    return `
      <div class="${cls}" style="--ic:${GH_STATE_COLOR[il.state]}">${ghSceneSvg(this._uid, il.state, il.label)}<div class="gh-ground"></div>
        <div class="htext">
          <span class="logo" aria-hidden="true">${svgIcon(ICONS.trend)}<span class="badge">${svgIcon(ICONS.github)}</span></span>
          ${titles}
        </div>
      </div>`;
  }

  /**
   * State of the illustration: `ok` (nothing open), `issues` (open issues and pull requests, `label` their count),
   * `merge` (a pull request merged in the last minutes), `unknown` (no repository or no count), `error` (unavailable).
   */
  _illus(repos) {
    if (!repos.length) return { state: "unknown" };
    const counts = repos
      .map((r) => this._openCount(r))
      .filter((v) => v !== null);
    if (!counts.length) {
      const unavailable = repos.some((r) =>
        Object.values(r.s).some((id) => this._s(id)?.state === "unavailable"),
      );
      return { state: unavailable ? "error" : "unknown" };
    }
    if (this._merging(repos)) return { state: "merge" };
    // The bubble shows the repositories needing attention, as the header pill; the open count without that sensor.
    const attention = this._attentionCount(repos);
    const n = attention ?? counts.reduce((a, b) => a + b, 0);
    return n
      ? { state: "issues", label: n > 99 ? "99+" : String(n) }
      : { state: "ok" };
  }

  /** True for GH_MERGE_MS after the merged pull requests of the same repositories went up; redraws when it ends. */
  _merging(repos) {
    const total = this._sum(repos, "merged_pulls_count");
    const key = repos.map((r) => r.id).join("|");
    if (total !== null) {
      if (this._mergedKey === key && total > this._mergedTotal)
        this._mergedAt = Date.now();
      this._mergedKey = key;
      this._mergedTotal = total;
    }
    const left = this._mergedAt ? this._mergedAt + GH_MERGE_MS - Date.now() : 0;
    clearTimeout(this._mergeTimer);
    if (left <= 0) return false;
    this._mergeTimer = setTimeout(() => this._update(), left + 50);
    return true;
  }

  _tile(id, label, icon, cls) {
    const v = this._num(id);
    const title = `${label}: ${fmtFull(v, this._loc())}`;
    return `<div class="tile clickable ${cls}" data-entity="${esc(id)}" role="button" tabindex="0" title="${esc(title)}" aria-label="${esc(title)}">${svgIcon(icon)}<div>
        <div class="k">${esc(label)}</div><div class="v">${fmtCount(v, this._loc())}</div></div></div>`;
  }

  /** The counters of a repository, then its GitHub Actions tile. */
  _repoTiles(r) {
    const tiles = this._tiles(REPO_STATS, r);
    const actions = this._actionsTile(r);
    if (!actions) return tiles;
    return tiles
      ? tiles.replace(/<\/div>$/, `${actions}</div>`)
      : `<div class="tiles">${actions}</div>`;
  }

  /**
   * "Actions 4/5 (1 ignored)": the followed workflows whose latest run succeeded, out of the followed ones, and the
   * hidden ones in a lighter weight; from the GitHub Actions problem sensor.
   */
  _actionsTile(r) {
    const id = r.s.actions_problem;
    const st = this._s(id);
    const a = st?.attributes || {};
    if (!st || isUnknown(st) || a.workflows_followed === undefined) return "";
    const ok = Number(a.workflows_succeeded) || 0;
    const total = Number(a.workflows_followed) || 0;
    const ignored = Number(a.workflows_ignored) || 0;
    const label = this._t("actions");
    const extra = ignored
      ? ` <span class="ignored">${esc(this._t("ignored_n").replace("{n}", fmtFull(ignored, this._loc())))}</span>`
      : "";
    const title = `${label}: ${ok}/${total}${ignored ? ` ${this._t("ignored_n").replace("{n}", ignored)}` : ""}`;
    const cls = st.state === "on" ? "actions-bad" : "actions-ok";
    return `<div class="tile clickable ${cls}" data-entity="${esc(id)}" role="button" tabindex="0" title="${esc(title)}" aria-label="${esc(title)}">${svgIcon(ICONS.play)}<div>
        <div class="k">${esc(label)}</div><div class="v">${ok}/${total}${extra}</div></div></div>`;
  }

  _tiles(stats, group) {
    const tiles = stats
      .filter(([k]) => group.s[k])
      .map(([k, label, icon, cls]) =>
        this._tile(group.s[k], this._t(label), icon, cls),
      );
    return tiles.length ? `<div class="tiles">${tiles.join("")}</div>` : "";
  }

  _link(url) {
    const u = safeUrl(url);
    const title = esc(this._t("open_github"));
    return u
      ? `<a class="link" href="${esc(u)}" target="_blank" rel="noopener noreferrer" title="${title}" aria-label="${title}">${svgIcon(ICONS.open)}</a>`
      : "";
  }

  /**
   * No repository to show: the GitHub integration follows none (only the account), or none of those of the
   * `repositories` option. Says which, with a button that opens the integration's page to add some.
   */
  _empty() {
    const filtered = discover(this._hass).repos.length > 0;
    return `<div class="empty">${svgIcon(ICONS.github)}<div>
        <div class="t">${esc(this._t("no_repos"))}</div>
        <div class="h">${esc(this._t(filtered ? "no_match" : "no_repos_hint"))}</div>
        <button class="action" data-action="integration">${svgIcon(ICONS.open)}${esc(this._t("open_integration"))}</button>
      </div></div>`;
  }

  /** The illustration's styles, only when it is shown. */
  _bannerStyle() {
    return this._config.illustration === false ? "" : BANNER_STYLE;
  }

  _noGh() {
    return `<style>${BASE_STYLE}</style><ha-card><div class="warning">${esc(this._t("no_github"))}</div></ha-card>`;
  }
}

/** Full card: every repository as a foldable section (counters and latest activity), then the account. */
export class GitHubCard extends GitHubBase {
  static getConfigElement() {
    return document.createElement("github-repositories-card-editor");
  }

  static getStubConfig() {
    return {};
  }

  getCardSize() {
    return 2 + this._repoCount() * 1;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  _repoCount() {
    return this._hass && this._config ? this._repos().length : 3;
  }

  _render() {
    const repos = this._repos();
    // `embed` (to place the blocks inside another card or a stack): only the counters and the latest activity of the repositories,
    // and the account section, without the card's frame, header or foldable sections.
    if (this._config.embed) {
      // The repositories listed in `repositories` (none without it), then the account unless `show_account: false`.
      const shown = this._wanted().length ? this._sorted(repos, "config") : [];
      const body = shown.map(
        (r) =>
          `${this._repoTiles(r)}${this._config.show_latest === false ? "" : this._latest(r)}`,
      );
      body.push(...this._users().map((u) => this._accountSection(u)));
      return body.some(Boolean)
        ? `<style>${BASE_STYLE}${FULL_STYLE}</style><div class="content embed">${body.join("")}</div>`
        : "";
    }
    const users = this._users();
    if (!repos.length && !users.length) return this._noGh();
    // A single repository is always unfolded; otherwise one at a time, folded on a click elsewhere.
    const single = repos.length === 1;
    const sections = [];
    if (!repos.length) sections.push(this._empty());
    else {
      // Repositories needing attention first, then the others; each group with its own sort menu. Without any
      // repository needing attention, a single group without title.
      const attention = repos.filter((r) => this._needsAttention(r));
      const others = repos.filter((r) => !this._needsAttention(r));
      if (attention.length) {
        sections.push(this._groupHead("attention", this._t("group_attention")));
        for (const r of this._sorted(attention, this._groupSort("attention")))
          sections.push(this._repoSection(r, single));
      }
      if (others.length) {
        sections.push(
          this._groupHead("other", attention.length ? this._t("group_other") : ""),
        );
        for (const r of this._sorted(others, this._groupSort("other")))
          sections.push(this._repoSection(r, single));
      }
    }
    for (const u of users) sections.push(this._accountSection(u));
    return `<style>${BASE_STYLE}${FULL_STYLE}${this._bannerStyle()}</style>
      <ha-card>
        ${this._header(repos)}
        <div class="content">${sections.join("")}</div>
      </ha-card>`;
  }

  _repoSection(r, single) {
    const open = single || this._openRepo === r.id;
    const count = (key, icon, cls) => {
      if (!r.s[key]) return "";
      const v = this._num(r.s[key]);
      return `<span class="c-${cls} ${cls}" title="${esc(`${this._t(REPO_STATS.find(([k]) => k === key)[1])}: ${fmtFull(v, this._loc())}`)}">${svgIcon(icon)}${fmtCount(v, this._loc())}</span>`;
    };
    const toggle = single
      ? ""
      : ` toggle${open ? "" : " closed"}" data-action="repo" data-target="${esc(r.id)}" role="button" tabindex="0" aria-expanded="${open}`;
    const head = `<div class="repo-head${toggle}">
        ${this._repoLogo(r)}<span class="repo-name" title="${esc(r.label)}">${esc(this._displayName(r))}</span>
        <span class="counts">${count("stargazers_count", ICONS.star, "star")}${count("issues_count", ICONS.issue, "issue")}${count("pulls_count", ICONS.pr, "pr")}</span>
        ${single ? "" : svgIcon(ICONS.chevron, "chevron")}
      </div>`;
    if (!open) return `<div class="repo">${head}</div>`;
    const latest = this._config.show_latest === false ? "" : this._latest(r);
    return `<div class="repo">${head}<div class="repo-body">${this._attentionNote(r)}${this._repoTiles(r)}${latest}${this._installs(r)}</div></div>`;
  }

  /**
   * What to check on a repository needing attention, from the `reasons` of its "Needs attention" sensor: the failed
   * workflows (from the GitHub Actions problem sensor), the open pull requests, or a repository GitHub no longer
   * returns; each line opens the page to look at on GitHub.
   */
  _attentionNote(r) {
    const s = this._s(r.s.needs_attention);
    if (s?.state !== "on") return "";
    const reasons = s.attributes?.reasons || [];
    const base = safeUrl(r.url);
    const lines = [];
    if (reasons.includes("unreachable"))
      lines.push(
        this._withLinks("attention_unreachable", {
          repository: this._anchor(r.label, base),
        }),
      );
    if (reasons.includes("ci_failure")) {
      const attrs = this._s(r.s.actions_problem)?.attributes || {};
      const runs = attrs.failing_runs?.length
        ? attrs.failing_runs
        : (attrs.failing_workflows || []).map((name) => ({ name, url: "" }));
      const names = runs
        .map((run) => this._anchor(run.name, safeUrl(run.url) || (base ? `${base}/actions` : "")))
        .join(", ");
      lines.push(this._withLinks("attention_ci", { names: names || "?" }));
    }
    if (reasons.includes("open_issues")) {
      // Those needing attention (an ignored label leaves an issue out), else every open issue.
      const n = s.attributes?.open_issues ?? this._num(r.s.issues_count);
      lines.push(
        this._withLinks("attention_issues", {
          n: this._anchor(
            this._countPhrase(n, "attention_issue_one", "attention_issue_other"),
            base ? `${base}/issues` : "",
          ),
        }),
      );
    }
    if (reasons.includes("open_pull_requests")) {
      const n =
        s.attributes?.open_pull_requests ?? this._num(r.s.pulls_count);
      lines.push(
        this._withLinks("attention_prs", {
          n: this._anchor(
            this._countPhrase(n, "attention_pr_one", "attention_pr_other"),
            base ? `${base}/pulls` : "",
          ),
        }),
      );
    }
    if (!lines.length) return "";
    return `<div class="attention-note" role="note">${lines
      .map(
        (html) =>
          `<div class="row">${svgIcon(ICONS.alert)}<span class="t">${html}</span></div>`,
      )
      .join("")}</div>`;
  }

  /** "3 issues" / "1 issue": the count in the singular or plural phrase of the language. */
  _countPhrase(n, one, other) {
    const value = n === null || n === undefined ? null : Number(n);
    let key = other;
    try {
      if (value !== null && new Intl.PluralRules(this._loc()).select(value) === "one") key = one;
    } catch {
      if (value === 1) key = one;
    }
    return this._t(key).replace("{n}", value === null ? "?" : fmtFull(value, this._loc()));
  }

  /** A link to GitHub (new tab) around an escaped text; the text alone without a safe URL. */
  _anchor(text, url) {
    const u = safeUrl(url);
    return u
      ? `<a class="inline" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`
      : esc(text);
  }

  /** A translated sentence, escaped, with its `{placeholders}` replaced by markup (links). */
  _withLinks(key, parts) {
    return this._t(key)
      .split(/(\{\w+\})/)
      .map((piece) => {
        const name = piece.match(/^\{(\w+)\}$/)?.[1];
        return name && name in parts ? parts[name] : esc(piece);
      })
      .join("");
  }


  /** The visibility icon of a repository, opening the repository on GitHub (new tab). */
  _repoLogo(r) {
    const icon = this._visibilityIcon(r);
    const u = safeUrl(r.url);
    if (!u) return icon;
    const title = esc(this._t("open_github"));
    return `<a class="repo-logo" href="${esc(u)}" target="_blank" rel="noopener noreferrer" title="${title}" aria-label="${title}">${icon}</a>`;
  }

  /**
   * The name shown for a repository: its name with every text of the `name_strip` option removed (for example
   * `bastgau/` and `ha-`), back to the full name when nothing is left.
   */
  _displayName(r) {
    let name = r.label;
    for (const part of this._config.name_strip || []) {
      const text = String(part);
      if (text) name = name.split(text).join("");
    }
    name = name.trim();
    return name || r.label;
  }

  /** A globe for a public repository, a padlock for a private one, the code icon while the visibility is unknown. */
  _visibilityIcon(r) {
    const state = this._s(r.s.visibility)?.state;
    if (state !== "public" && state !== "private") return svgIcon(ICONS.code);
    const label = esc(this._t(`visibility_${state}`));
    return `<span class="visibility ${state}" title="${label}" aria-label="${label}" role="img">${svgIcon(state === "public" ? ICONS.earth : ICONS.lock)}</span>`;
  }

  /** Latest release, tag, commit, pull request, issue and discussion, each opening its page on GitHub. */
  _latest(r) {
    const rows = REPO_LATEST.filter(([k]) => r.s[k]).map(([k, icon]) => {
      const s = this._s(r.s[k]);
      const a = s?.attributes || {};
      const unknown = isUnknown(s);
      let value = unknown ? "—" : esc(String(s.state).split("\n")[0]);
      if (!unknown && k === "latest_commit" && a.sha)
        value += `<small>${esc(String(a.sha).slice(0, 7))}</small>`;
      if (!unknown && a.number !== undefined)
        value += `<small>#${esc(a.number)}</small>`;
      if (!unknown && k === "latest_release" && a.tag && a.tag !== s.state)
        value += `<small>${esc(a.tag)}</small>`;
      const label = esc(this._t(k));
      return `<div class="row clickable" data-entity="${esc(r.s[k])}" role="button" tabindex="0" title="${label}">
          ${svgIcon(icon)}<span class="k">${label}</span><span class="v">${value}</span>${unknown ? "" : this._link(a.url)}
        </div>`;
    });
    return rows.length ? `<div class="latest">${rows.join("")}</div>` : "";
  }

  /**
   * Installations of the integrations found in the repository (Home Assistant analytics): one line per integration
   * domain ("Installations • domain: <domain>" and its total), and under it the most installed versions.
   */
  _installs(r) {
    const loc = this._loc();
    const rows = r.installs
      .filter((id) => !isUnknown(this._s(id)))
      .map((id) => {
        const a = this._s(id).attributes || {};
        const name = a.domain || id;
        const versions = Object.entries(a.versions || {});
        const shown = versions
          .slice(0, MAX_VERSIONS)
          .map(
            ([v, n]) =>
              `<span class="ver"><b>${esc(v)}</b>${fmtCount(Number(n), loc)}</span>`,
          );
        if (versions.length > MAX_VERSIONS)
          shown.push(
            `<span class="ver">+${versions.length - MAX_VERSIONS}</span>`,
          );
        const title = `${name}: ${fmtFull(this._num(id), loc)}`;
        return `<div class="install clickable" data-entity="${esc(id)}" role="button" tabindex="0" title="${esc(title)}">
          <div class="row">${svgIcon(ICONS.group)}<span class="k">${esc(this._t("installations"))} • ${esc(this._t("install_domain").replace("{name}", name))}</span><span class="v">${fmtCount(this._num(id), loc)}</span></div>
          ${shown.length ? `<div class="vers">${shown.join("")}</div>` : ""}
        </div>`;
      });
    if (!rows.length) return "";
    // One line per integration domain, "Installations • domain: <domain>  <total>", its versions under it.
    return `<div class="installs">${rows.join("")}</div>`;
  }

  _accountSection(u) {
    const tiles = this._tiles(USER_STATS, u);
    if (!tiles) return "";
    return `<div>
        <div class="section-title">${svgIcon(ICONS.account)}<span class="label" title="${esc(u.label)}">${esc(this._t("account"))} · ${esc(u.label)}</span>${this._link(u.url)}</div>
        ${tiles}
      </div>`;
  }
}
