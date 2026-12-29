import { withGuidepup } from "@guidepup/playwright";

const PORT = 8350;
const ACCOUNTS = 8351; // examples/user-platform, for the sign-in pages
const FULL = 8352; // the same pages as at PORT, but each loads in full

export default withGuidepup({
  testDir: ".",
  timeout: 4 * 60 * 1000,
  retries: 3, // a runner sometimes cannot start its screen reader, and VoiceOver sometimes cuts itself off
  reporter: "list",
  use: { baseURL: `http://127.0.0.1:${PORT}`, locale: "en-US" },
  webServer: [
    { command: `python app.py ${PORT}`, url: `http://127.0.0.1:${PORT}/_rational/live` },
    { command: `python ../../examples/user-platform/app.py --port ${ACCOUNTS}`, url: `http://127.0.0.1:${ACCOUNTS}/login` },
    { command: `python app.py ${FULL} --full-loads`, url: `http://127.0.0.1:${FULL}/_rational/live` },
  ],
  projects: [
    ...["chromium", "firefox", "webkit"].map((name) => ({ name, testMatch: "screenreader.spec.mjs", use: { browserName: name } })),
    { name: "safari", testMatch: "safari.spec.mjs" },
  ],
});
