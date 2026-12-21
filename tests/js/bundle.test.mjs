// The card Home Assistant serves is the one card/build.mjs makes from card/src, and it loads in a bare browser.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { OUTPUT, build } from "../../card/build.mjs";
import { CARD_TYPE, browser } from "./browser.mjs";

// Prettier formats the built file: only whitespace, trailing commas and parentheses may differ from the build.
const tokens = (code) =>
  code.replace(/,(?=\s*[)\]}])/g, "").replace(/[\s()]+/g, "");

test("the card served is up to date with its sources (run: node card/build.mjs)", () => {
  assert.equal(tokens(readFileSync(OUTPUT, "utf8")), tokens(build()));
});

test("the card is a classic script: no import or export is left", () => {
  assert.doesNotMatch(readFileSync(OUTPUT, "utf8"), /^(?:import|export) /m);
});

test("loading the card defines the card and its editor, and lists it in the card picker", () => {
  const { load, calls, window } = browser();
  load();
  assert.deepEqual(calls, [CARD_TYPE, `${CARD_TYPE}-editor`]);
  assert.equal(window.customCards.length, 1);
  assert.equal(window.customCards[0].type, CARD_TYPE);
});
