// Browser stubs, just enough to import the card's modules and render it as a string in Node, and a helper to render
// a card on a fake `hass`. Import this file before any module of the card.
class FakeShadowRoot {
  innerHTML = "";
  addEventListener() {}
  querySelector() {
    return null;
  }
}

globalThis.HTMLElement = class {
  attachShadow() {
    this.shadowRoot = new FakeShadowRoot();
    return this.shadowRoot;
  }
  dispatchEvent(event) {
    (this.events ||= []).push(event);
  }
  appendChild() {}
};
globalThis.window = globalThis;
globalThis.document = {
  addEventListener() {},
  removeEventListener() {},
  createElement: () => ({ addEventListener() {} }),
};
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};

const { GitHubCard } = await import(
  "../../custom_components/github_repositories/frontend/cards.js"
);

export { GitHubCard };

/** A card rendered with `config` on `hass`; returns the card and its markup. */
export const render = (config, hass) => {
  const card = new GitHubCard();
  card.setConfig({ type: "custom:github-repositories-card", ...config });
  card.hass = hass;
  return { card, html: card.shadowRoot.innerHTML };
};
