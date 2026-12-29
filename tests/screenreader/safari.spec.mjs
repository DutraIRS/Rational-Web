// What VoiceOver says in Safari itself, when a page has loaded and in a menu. Playwright's WebKit is another program:
// VoiceOver spoke there where it was silent in Safari. Nothing can look into Safari's page, so this uses keys only.
import { execFileSync } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";
import { macOSActivate, voiceOver } from "@guidepup/guidepup";
import { expect, test as base } from "@playwright/test";
import { protocol, voiceOverSays } from "./listen.mjs";

const PAGES = "http://127.0.0.1:8352"; // each loads in full
const NEXT = "Option+Tab"; // Safari's Tab passes over links and buttons

const safari = (order) => execFileSync("osascript", ["-e", `tell application "Safari" to ${order}`], { encoding: "utf8" }).trim();
const press = (key) => voiceOver.press(key, { capture: false, application: "Safari" });
const loaded = (title) => expect(() => expect(safari("return name of front document")).toBe(title)).toPass({ timeout: 30_000 });

const test = base.extend({
  // open(path, title) goes to a page. hear(key, /what/, /else/) presses a key, and each of these must then be said.
  // skip(count) goes past so many links and buttons without listening.
  open: async ({}, use, info) => {
    const { note, check, finish } = protocol(`VoiceOver, Safari: ${info.title}`);
    await sleep(8000); // VoiceOver often fails to start right after it was stopped
    execFileSync("open", ["-a", "Safari", `${PAGES}/terms`]);
    await loaded("Terms");
    await voiceOver.start({ capture: false });
    try {
      await macOSActivate("Safari");
      await use(async (path, title) => {
        safari(`set URL of front document to "${PAGES}${path}"`);
        await loaded(title);
        await sleep(6000); // until it has said the title of this page
        return {
          hear: async (key, ...expected) => check(key, await voiceOverSays(() => press(key)), expected),
          skip: async (count) => {
            for (let i = 0; i < count; i++) { await press(NEXT); await sleep(700); }
            note(`${count} skipped`);
          },
        };
      });
    } finally {
      await voiceOver.stop();
    }
    finish();
  },
});

test("a page that loads after a link", async ({ open }) => {
  const { hear } = await open("/basket", "Basket");
  await hear(NEXT, /Start/, /link/);
  await hear(NEXT, /Read on/, /link/);
  await hear("Enter", /Order/);
  await hear(NEXT, /Start/); // the first link of the new page
});

test("a page that loads after a button", async ({ open }) => {
  const { hear, skip } = await open("/basket", "Basket");
  await skip(2);
  await hear(NEXT, /Pay/, /button/);
  await hear("Enter", /Order/);
  await hear(NEXT, /Start/);
});

test("a menu", async ({ open }) => {
  const { hear, skip } = await open("/widgets", "Widgets");
  await skip(2);
  await hear(NEXT, /Actions/, /pop ?up/);
  await hear("Enter", /Rename[^.]*(\. You are currently[^.]*\.?)?$/); // the last thing: nothing cuts it off
  await hear("ArrowDown", /Remove/);
  await hear("Escape", /Actions/);
});
