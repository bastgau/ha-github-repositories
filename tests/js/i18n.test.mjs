import assert from "node:assert/strict";
import { test } from "node:test";
import "./setup.mjs";
import { KEYS } from "../../card/src/core.js";
import { lang } from "../../card/src/helpers.js";
import { LANGUAGES, STRINGS } from "../../card/src/strings.js";
import { TRANSLATIONS } from "../../card/src/i18n/translations.js";

const placeholders = (s) => (String(s).match(/\{\w+\}/g) || []).sort();
const LANGS = [
  "en",
  "fr",
  "de",
  "es",
  "sr",
  "sr-Latn",
  "it",
  "nl",
  "pt",
  "pl",
  "ro",
  "da",
  "sv",
  "bg",
  "ru",
  "uk",
  "hu",
  "sk",
  "cs",
  "sl",
  "lv",
  "el",
];

test("every language is there, and offered in the editor", () => {
  assert.deepEqual(Object.keys(TRANSLATIONS).sort(), [...LANGS].sort());
  assert.deepEqual(LANGUAGES.map(([l]) => l).sort(), [...LANGS].sort());
});

test("every language has one non-empty string per key, with the English placeholders", () => {
  for (const l of LANGS) {
    assert.equal(
      TRANSLATIONS[l].length,
      KEYS.length,
      `number of strings of ${l}`,
    );
    for (const k of KEYS) {
      assert.ok(String(STRINGS[l][k]).trim(), `empty ${l}.${k}`);
      assert.deepEqual(
        placeholders(STRINGS[l][k]),
        placeholders(STRINGS.en[k]),
        `placeholders of ${l}.${k}`,
      );
    }
  }
});

test("each key gets its own English string (the lists follow the order of KEYS)", () => {
  // A string list out of order shifts every label after it: the sort menu once read
  // "By stars" for "Sort repositories".
  assert.equal(STRINGS.en.stars, "Stars");
  assert.equal(STRINGS.en.show_account, "Show account");
  assert.equal(STRINGS.en.sort, "Sort repositories");
  assert.equal(STRINGS.en.sort_name, "By name");
  assert.equal(STRINGS.en.sort_stars, "By stars");
  assert.equal(STRINGS.en.sort_open, "By open issues and pull requests");
  assert.equal(STRINGS.en.show_title, "Show title");
  assert.equal(STRINGS.en.show_subtitle, "Show subtitle");
  assert.equal(STRINGS.en.max_repos, "Repositories in the compact view");
  assert.equal(STRINGS.en.installations, "Installations");
  assert.equal(STRINGS.fr.sort, "Tri des dépôts");
  assert.equal(STRINGS.fr.show_title, "Afficher le titre");
});

test("the language resolves to the full code, then its base, then English", () => {
  assert.equal(lang({ language: "fr-FR" }, {}), "fr");
  assert.equal(lang({ locale: { language: "sr-Latn" } }, {}), "sr-Latn");
  assert.equal(lang({ language: "ja" }, {}), "en");
  assert.equal(lang({ language: "en" }, { language: "uk" }), "uk");
});
