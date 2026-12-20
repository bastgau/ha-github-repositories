// Entry point of the card: defines the custom elements and lists the card in the card picker of Home Assistant.
// The integration serves this folder and loads this file on every dashboard (see __init__.py).
import { pickerDefine } from "./card-picker.js";
import { GitHubCard } from "./cards.js";
import { GitHubCardEditor } from "./visual-editors.js";

const CARD = "github-repositories-card";

const define = (name, cls) => {
  if (!customElements.get(name)) pickerDefine(name, cls);
};
define(CARD, GitHubCard);
define(`${CARD}-editor`, GitHubCardEditor);

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === CARD)) {
  window.customCards.push({
    type: CARD,
    name: "GitHub Repositories",
    description:
      "Your GitHub repositories: stars, forks, open issues and pull requests, latest release, commit and activity.",
    preview: true,
    documentationURL: "https://github.com/bastgau/ha-github-repositories",
  });
}

console.info(
  "%c GITHUB-REPOSITORIES-CARD ",
  "color: white; background: #8957e5; font-weight: 700;",
);
