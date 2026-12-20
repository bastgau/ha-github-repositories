import assert from "node:assert/strict";
import { test } from "node:test";
import "./setup.mjs";
import { KEYS } from "../../custom_components/github_repositories/frontend/core.js";
import { lang } from "../../custom_components/github_repositories/frontend/helpers.js";
import {
  LANGUAGES,
  STRINGS,
} from "../../custom_components/github_repositories/frontend/strings.js";
import { TRANSLATIONS } from "../../custom_components/github_repositories/frontend/i18n/translations.js";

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

test("the language resolves to the full code, then its base, then English", () => {
  assert.equal(lang({ language: "fr-FR" }, {}), "fr");
  assert.equal(lang({ locale: { language: "sr-Latn" } }, {}), "sr-Latn");
  assert.equal(lang({ language: "ja" }, {}), "en");
  assert.equal(lang({ language: "en" }, { language: "uk" }), "uk");
});
