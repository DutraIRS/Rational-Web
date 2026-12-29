// What a screen reader says after a key, and the table of it that ends up in the summary of the run.
import { spawn } from "node:child_process";
import fs from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

// VoiceOver only tells what it said last, and guidepup stops asking soon after the key. So what is said a moment later (a
// toast, after the hint about the button) got lost. This asks without a pause, for as long as we listen: some phrases
// are replaced within a tenth of a second.
const LISTEN = `repeat
  try
    tell application "VoiceOver" to set phrase to content of last phrase
    log phrase
  end try
end repeat`;

export async function voiceOverSays(press) {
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

// guidepup hears NVDA only until a second passes without a word. The first word gets more time: it may wait for the server.
export async function nvdaSays(reader, press) {
  const before = (await reader.spokenPhraseLog()).length;
  await press({ capture: true, captureOptions: { initialTimeout: 5000 } });
  return (await reader.spokenPhraseLog()).slice(before).join(". ");
}

export function protocol(title) {
  const said = [];
  const missing = [];
  return {
    note: (text) => said.push([`(${text})`, "", ""]),
    check(key, heard, expected) {
      const wrong = expected.filter((what) => !what.test(heard));
      said.push([key, heard, wrong.length ? `**not heard: ${wrong.join(", ")}**` : ""]);
      missing.push(...wrong.map((what) => `${key}: ${what} in "${heard}"`));
    },
    finish() {
      const cells = (row) => row.map((cell) => String(cell).replaceAll("|", "\\|")).join(" | ");
      const table = said.map((row) => `| ${cells(row)} |`).join("\n");
      const text = `\n### ${title}\n\n| Key | Said | |\n|---|---|---|\n${table}\n`;
      console.log(text);
      if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, text);
      if (missing.length) throw new Error(`Not heard:\n${missing.join("\n")}`);
    },
  };
}
