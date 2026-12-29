// What a real screen reader says on our pages: NVDA on Windows, VoiceOver on macOS.
//
// Not part of the normal tests: it takes over the computer (its speech, its keyboard focus). The workflow
// "Screen readers" runs it on machines of GitHub, and shows everything that was said in the summary of the run.
import { spawn } from "node:child_process";
import fs from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { nvdaTest, voiceOverTest } from "@guidepup/playwright";

const MAC = process.platform === "darwin";
const NAME = MAC ? "VoiceOver" : "NVDA";
const NEXT = MAC ? "Control+Option+ArrowRight" : "ArrowDown"; // the reader's own key: on to the next thing

// VoiceOver only tells what it said last, and guidepup stops asking soon after the key. So what is said a moment later (a
// toast, after the hint about the button) got lost. This asks without a pause, for as long as we listen: some phrases
// are replaced within a tenth of a second.
const LISTEN = `repeat
  try
    tell application "VoiceOver" to set phrase to content of last phrase
    log phrase
  end try
end repeat`;

async function voiceOverSays(press) {
  const asking = spawn("osascript", ["-e", LISTEN], { stdio: ["ignore", "ignore", "pipe"] });
  let text = "";
  asking.stderr.setEncoding("utf8").on("data", (more) => { text += more; });
  while (!text.includes("\n")) await sleep(50);
  const before = text.split("\n").length - 2; // the last whole line: what was said before the key, often nothing
  await press();
  await sleep(5000);
  asking.kill();
  const phrases = text.split("\n").slice(before).filter((phrase, i, all) => phrase !== all[i - 1]);
  return phrases.slice(1).filter(Boolean).join(". ");
}

async function nvdaSays(reader, press) {
  const before = (await reader.spokenPhraseLog()).length;
  await press({ capture: true });
  await sleep(1200); // for what the server's answer changes
  return (await reader.spokenPhraseLog()).slice(before).join(". ");
}

const test = (MAC ? voiceOverTest : nvdaTest).extend({
  // VoiceOver often fails to start right after it was stopped.
  pause: [async ({}, use) => { if (MAC) await sleep(8000); await use(); }, { auto: true }],
  reader: MAC ? ({ voiceOver }, use) => use(voiceOver) : ({ nvda }, use) => use(nvda),

  // open(url) goes to a page. hear(key, /what/, /else/) presses a key, and each of these must then be said.
  // from(element) moves the focus without listening, so that the next Tab starts there.
  open: async ({ page, browserName, reader }, use, info) => {
    const said = [];
    const missing = [];
    const hear = async (key, ...expected) => {
      const press = (options) => reader.press(key, { capture: false, ...options });
      const heard = MAC ? await voiceOverSays(press) : await nvdaSays(reader, press);
      const wrong = expected.filter((what) => !what.test(heard));
      said.push([key, heard, wrong.length ? `**not heard: ${wrong.join(", ")}**` : ""]);
      missing.push(...wrong.map((what) => `${key}: ${what} in "${heard}"`));
      return heard;
    };
    const from = async (element) => {
      await element.focus();
      await page.waitForTimeout(700);
      said.push(["(focus moved)", "", ""]);
    };
    const ready = () => page.waitForFunction(() => window.rational !== undefined);
    await use(async (url, start = "#start") => {
      await page.goto(url);
      await ready();
      await reader.navigateToWebContent();
      await page.goto(url); // that clicked on the page, and may have changed something in it
      await ready();
      await page.waitForTimeout(1500);
      await from(page.locator(start)); // NVDA goes back to where it was on a page, so say where to begin
      return { hear, from };
    });
    const cells = (row) => row.map((cell) => String(cell).replaceAll("|", "\\|")).join(" | ");
    const table = said.map((row) => `| ${cells(row)} |`).join("\n");
    const text = `\n### ${NAME}, ${browserName}: ${info.title}\n\n| Key | Said | |\n|---|---|---|\n${table}\n`;
    console.log(text);
    if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, text);
    if (missing.length) throw new Error(`Not heard:\n${missing.join("\n")}`);
  },
});

test("a refused form and a toast", async ({ open, page }) => {
  const { hear } = await open("/order");
  await hear("Tab", /Email/, /We never share it/);
  await page.keyboard.type("ada@example.com");
  await hear("Tab", /Copies/, /At least one/);
  await page.keyboard.type("0");
  await hear("Tab", /Send/, /button/);
  await hear("Enter", /Copies/, /invalid/, /greater than or equal to 1/);
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type("2");
  await hear("Tab", /Send/);
  await hear("Enter", /Thank you/);
  await hear("Tab", /Cancel/);
  await hear("Enter", /Too late/);
});

test("a page change", async ({ open, page }) => {
  const { hear, from } = await open("/order");
  await from(page.getByRole("link", { name: "Terms" })); // Tab passes over links in Safari
  await hear("Enter", /Terms/);
  await hear(NEXT, /Terms|Be kind/);
});

test("fields", async ({ open, browserName }) => {
  const { hear } = await open("/fields");
  await hear("Tab", /Plan/, /Free/, /Billed monthly/);
  await hear("Tab", /Subscribe/, /check ?box/, /unchecked|not checked/);
  await hear("Tab", /Size/, /Small/, /radio button/, /1 of 2/);
  // In Safari the name is said, but often replaced by "selected radio button, 2 of 2" before we can ask for it.
  await hear("ArrowDown", /2 of 2/, ...(MAC && browserName === "webkit" ? [] : [/Large/]));
  await hear("Tab", /Toppings/, /Cheese/, /check ?box/);
  await hear("Tab", /Olives/);
  await hear("Tab", /City/, /combo box/, /Type to filter/);
  await hear("ArrowDown", /Berlin|2 results available/);
  await hear("ArrowDown", /Paris/);
  await hear("Enter", /Paris/);
  await hear("Tab", /month/i);
});

test("tabs and a menu", async ({ open }) => {
  const { hear } = await open("/widgets");
  await hear("Tab", /First/, /tab/, /selected/, /1 of 2/);
  await hear("ArrowRight", /Second/, /selected/, /2 of 2/);
  await hear("Tab", /Actions/, /menu|sub Menu/);
  await hear("Enter", /Rename/);
  await hear("ArrowDown", /Remove/);
  await hear("Escape", /Actions/);
});

test("a dialog and a disclosure", async ({ open, page, browserName }) => {
  const { hear, from } = await open("/widgets");
  await from(page.getByRole("button", { name: "Actions" }));
  await hear("Tab", /Open dialog/, /button/);
  await hear("Enter", /Are you sure\?/, /dialog/);
  await hear("Tab", /Delete it/, /button/);
  await hear("Escape", /Open dialog/);
  await hear("Tab", /More/, /collapsed/);
  await hear("Enter", ...(browserName === "webkit" ? [] : [/expanded/])); // in Safari only when asked
});

test("putting a list in order", async ({ open, page, browserName }) => {
  const { hear, from } = await open("/widgets");
  await from(page.locator("summary"));
  await hear("Tab", /Priorities/, /Alpha/);
  if (MAC) {
    await hear("Space", /Picked up Alpha/);
    await hear("ArrowDown", /Beta/, /1 of 2/);
    await hear("Space", /Dropped Alpha on Beta/);
  } // NVDA keeps these keys for itself while it reads a page. There, and on a phone, the buttons do the same:
  await from(page.locator("li").nth(2));
  await hear("Tab", /Move item 3 up/, /Gamma/);
  const silent = MAC && browserName === "chromium"; // VoiceOver in Chrome does not say that a button got another name
  await hear("Enter", ...(silent ? [] : [/Move item 2 up/]));
  await hear("Enter", ...(silent ? [] : [/Move item 1 up/, /unavailable|dimmed/]));
  await hear("Tab", /Move item 1 down/); // the focus was not lost
});

test("a data grid", async ({ open, page }) => {
  const { hear, from } = await open("/grid");
  await from(page.getByRole("region", { name: "People" }));
  await hear("Tab", /Name/, /button/);
  await hear("Enter");
  await hear("Tab", /Previous/, /unavailable|dimmed/);
  await hear("Tab", /Next/);
  await hear("Enter", /Rows 11/);
});

test("signing up, from the example", async ({ open, page }) => {
  const { hear } = await open("http://127.0.0.1:8351/signup", "a >> nth=-2");
  const field = (label) => page.getByLabel(label, { exact: true });
  await field("Name").fill("Ada");
  await field("Email").fill(`ada${Date.now()}@example.com`); // the test may run again after it signed up
  await field("Password").fill("correct horse");
  await field("Confirm password").fill("another one");
  await hear("Tab", /Create account/);
  await hear("Enter", /Confirm password/, /do not match/);
  await field("Confirm password").fill("correct horse");
  await hear("Tab", /Create account/);
  await hear("Enter", /Welcome, Ada|User platform/);
});

test("the admin panel", async ({ open, page }) => {
  await page.goto("/login");
  const { hear, from } = await open("/admin/books", "a >> nth=0");
  await from(page.getByRole("searchbox").or(page.getByRole("textbox")).first());
  for (let i = 0; i < 8; i++) await hear("Tab");
  await page.getByRole("link", { name: /add|new/i }).first().focus();
  await hear("Enter", /book/i);
  await hear("Tab", /Title/);
  await page.keyboard.type("Persuasion");
  await hear("Tab", /Lent/);
  await hear("Tab", /Save/);
  await hear("Enter", /book 3/i); // the row that was added, on its own page
  await from(page.getByRole("button", { name: "Save" }));
  await hear("Enter", /Saved/);
});
