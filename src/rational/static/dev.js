/* Rational Web development helper: live reload, the event error overlay and the devtools panel.
 * Served only in debug mode. */
(() => {
  "use strict";
  // Live reload: the server's boot id changes whenever uvicorn restarts after a code change.
  const BOOT_URL = new URL("dev/boot", document.currentScript.src).href;  // works under any root path
  const INSPECT_URL = new URL("dev/inspect", document.currentScript.src).href;
  let boot = null;
  async function poll() {
    try {
      const r = await fetch(BOOT_URL, { cache: "no-store" });
      if (r.ok) {
        const id = await r.text();
        if (boot && id !== boot) { keepState(); location.reload(); return; }
        boot = id;
      }
    } catch { /* restarting */ }
    setTimeout(poll, 600);
  }
  poll();

  // ---- hot reload that keeps the page's state --------------------------------------------------------
  // The server keeps each page view's state across the restart (rational.devstate): the cookie says which
  // one this tab showed, and the new process renders the page again with it. Client components keep
  // their state in the browser, so it waits in sessionStorage (this tab's own) until they are back.
  const CARRY_COOKIE = "rw_dev_page";
  const ISLANDS_KEY = "rw-dev-islands";
  const here = () => location.pathname + location.search;

  function keepState() {
    const R = window.rational;
    if (!R) return;  // the error page: the state of the page before it is still waiting
    if (R._page) document.cookie = `${CARRY_COOKIE}=${encodeURIComponent(R._page)}; path=/; max-age=600; samesite=strict`;
    const islands = {};
    for (const n of document.querySelectorAll("rw-island")) {
      if (!n.__rw) continue;
      islands[n.getAttribute("data-rw-uid")] = { key: n.getAttribute("data-rw-island"), state: { ...n.__rw.s } };
    }
    try { sessionStorage.setItem(ISLANDS_KEY, JSON.stringify({ path: here(), islands })); } catch { /* storage off */ }
  }

  function sameShape(a, b) {
    return typeof a === typeof b && Array.isArray(a) === Array.isArray(b) && (a === null) === (b === null);
  }

  // Put the kept state back into the client components that are still there, with the same names and shapes.
  function restoreIslands() {
    let kept = null;
    try { kept = JSON.parse(sessionStorage.getItem(ISLANDS_KEY) || "null"); sessionStorage.removeItem(ISLANDS_KEY); } catch { /* none */ }
    if (!kept || kept.path !== here()) return;
    const pending = new Map(Object.entries(kept.islands || {}));
    const started = Date.now();
    const tick = () => {
      for (const [uid, saved] of pending) {
        const n = document.querySelector(`rw-island[data-rw-uid="${CSS.escape(uid)}"]`);
        if (!n || n.getAttribute("data-rw-island") !== saved.key) { pending.delete(uid); continue; }
        if (!n.__rw) continue;  // its module is still loading
        for (const [name, value] of Object.entries(saved.state)) {
          if (name in n.__rw.s && sameShape(n.__rw.s[name], value)) n.__rw.s[name] = value;
        }
        pending.delete(uid);
      }
      if (pending.size && Date.now() - started < 5000) setTimeout(tick, 50);
    };
    tick();
  }

  let carried = false;
  function carriedOver() {
    if (carried || !window.rational) return;  // not yet loaded, or the error page: keep the cookie for later
    carried = true;
    document.cookie = `${CARRY_COOKIE}=; path=/; max-age=0; samesite=strict`;
    restoreIslands();
  }

  // Event-handler errors: show what happened and where, without leaving the page.
  document.addEventListener("rw:error", (e) => { if (e.detail && e.detail.debug) show(e.detail.debug); });
  function el(tag, css, text) {
    const n = document.createElement(tag);
    n.style.cssText = css;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function show(d) {
    document.getElementById("rw-dev-overlay")?.remove();
    const box = el("div", "position:fixed;inset:auto 16px 16px 16px;max-height:70vh;overflow:auto;z-index:2147483647;" +
      "background:#1b1020;color:#f5e9f2;border:1px solid #e0457b;border-radius:12px;padding:16px 18px;" +
      "font:13px/1.5 ui-monospace,Menlo,Consolas,monospace;box-shadow:0 20px 50px rgb(0 0 0/.45)");
    box.id = "rw-dev-overlay";
    box.setAttribute("role", "alert");
    const close = el("button", "float:right;background:none;border:1px solid #e0457b;color:inherit;border-radius:6px;" +
      "cursor:pointer;padding:2px 8px", "Close");
    close.onclick = () => box.remove();
    box.append(close, el("div", "color:#ff8fb3;font-weight:700;font-size:15px", d.type + ": " + d.message));
    if (d.file) {
      box.append(el("div", "opacity:.8;margin:4px 0 8px", `in ${d.function}() · ${d.file}:${d.line}`));
    }
    for (const note of d.notes || []) box.append(el("div", "opacity:.8", note));
    for (const [n, code, current] of d.snippet || []) {
      box.append(el("div", "white-space:pre;" + (current ? "background:#e0457b33;" : "opacity:.75"),
        String(n).padStart(4) + "  " + code));
    }
    if (d.hint) box.append(el("div", "margin-top:10px;color:#ffd479", "Hint: " + d.hint));
    const details = el("details", "margin-top:10px");
    details.append(el("summary", "cursor:pointer", "Full traceback"), el("pre", "white-space:pre-wrap", d.traceback));
    box.append(details);
    document.body.append(box);
  }

  // ---- devtools: the page's components with their props and state, and what each update changed ----------
  const MAX_LOG = 100;
  const PANEL = "position:fixed;top:0;bottom:0;width:min(460px,100vw);z-index:2147483646;display:flex;" +
    "flex-direction:column;background:#160e1a;color:#f2e9f0;border:solid #4a2d52;border-width:0 1px;" +
    "font:12px/1.5 ui-monospace,Menlo,Consolas,monospace;box-shadow:0 0 40px rgb(0 0 0/.35);";
  const BUTTON = "background:none;border:1px solid #6b4775;color:inherit;border-radius:6px;cursor:pointer;" +
    "padding:2px 8px;font:inherit";
  const tools = {
    log: [], snap: null, open: false, tab: "components", closed: new Set(), fetching: null, timer: 0,
    outlined: null, islands: "", side: "right",
  };
  const extra = {};  // tabs of other scripts, by name: {label, draw(body), leave()}

  function json(value) {
    if (value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 1 && "repr" in value) {
      return value.repr;  // a value that is not JSON data, as Python's repr
    }
    return JSON.stringify(value, null, 1).replace(/\n\s*/g, " ");
  }

  function setupTools() {
    const R = window.rational;
    const live = Boolean(R && R._page);  // without events, nothing runs on the server: only the other tabs have work
    if ((!live && !Object.keys(extra).length) || document.getElementById("rw-devtools-toggle")) return;
    if (live) R._trace = record; else tools.tab = Object.keys(extra)[0];
    const toggle = el("button", "position:fixed;left:12px;bottom:12px;z-index:2147483646;background:#160e1a;" +
      "color:#f2e9f0;border:1px solid #6b4775;border-radius:8px;padding:4px 10px;cursor:pointer;" +
      "font:12px ui-monospace,Menlo,Consolas,monospace;opacity:.85", "Rational");
    toggle.id = "rw-devtools-toggle";
    toggle.type = "button";
    toggle.title = "Devtools: components, state and updates";
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", "rw-devtools");
    toggle.onclick = () => (tools.open ? closeTools() : openTools());
    document.body.append(toggle);
    inspect();
  }

  // The server's view of the page. Kept fresh, so an update can name the method it ran.
  function inspect() {
    const R = window.rational;
    if (!R || !R._page) return Promise.resolve(null);
    if (tools.fetching) return tools.fetching;
    tools.fetching = fetch(`${INSPECT_URL}?page=${encodeURIComponent(R._page)}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null)
      .then((snap) => {
        tools.fetching = null;
        if (snap) tools.snap = snap;
        if (tools.open && !extra[tools.tab]) draw();
        return snap;
      });
    return tools.fetching;
  }

  function record(data, cause) {
    const snap = tools.snap;  // from before this update: the handler ids it names are the ones that ran
    const names = (snap && snap.handlers) || {};
    tools.log.unshift({
      at: new Date(),
      cause: cause && { ...cause, method: names[cause.handler] || cause.handler },
      error: data.error || null,
      patches: (data.patches || []).map((p) => ({
        id: p.id,
        op: p.op,
        name: componentName(p.id),
        text: p.op === "morph" ? p.html : JSON.stringify(p.edits || []),
      })),
    });
    if (tools.log.length > MAX_LOG) tools.log.pop();
    if (tools.open) for (const p of tools.log[0].patches) flash(p.id);
    inspect();
  }

  function componentName(cid) {
    const found = tools.snap && tools.snap.components.find((c) => c.id === cid);
    return found ? found.name : cid;
  }

  function target(cid) {
    return document.querySelector(`[data-rw-c="${CSS.escape(cid)}"], rw-island[data-rw-uid="${CSS.escape(cid)}"]`);
  }

  function flash(cid) {
    const node = target(cid);
    if (!node || !node.animate) return;
    node.animate([{ outline: "2px solid #e0457b", outlineOffset: "1px" }, { outline: "2px solid transparent" }], 900);
  }

  function outline(cid, on) {
    if (tools.outlined) tools.outlined.style.outline = "";
    tools.outlined = on ? target(cid) : null;
    if (tools.outlined) tools.outlined.style.outline = "2px dashed #e0457b";
  }

  // What client components hold in the browser: it changes without any request, so the panel looks.
  function islandStates() {
    return JSON.stringify(Array.from(document.querySelectorAll("rw-island"), (n) => (n.__rw ? n.__rw.s : null)));
  }

  function openTools() {
    tools.open = true;
    document.getElementById("rw-devtools-toggle")?.setAttribute("aria-expanded", "true");
    draw();
    inspect();
    tools.timer = setInterval(() => { if (tools.tab === "components" && islandStates() !== tools.islands) draw(); }, 500);
  }

  function closeTools() {
    tools.open = false;
    extra[tools.tab]?.leave();
    outline(null, false);
    clearInterval(tools.timer);
    document.getElementById("rw-devtools")?.remove();
    const toggle = document.getElementById("rw-devtools-toggle");
    if (toggle) { toggle.setAttribute("aria-expanded", "false"); toggle.focus(); }
  }

  function draw() {
    outline(null, false);  // the element under the pointer is redrawn: its mouseleave never comes
    tools.islands = islandStates();
    const old = document.getElementById("rw-devtools");
    const scroll = old ? old.querySelector("[data-scroll]").scrollTop : 0;
    const focusedTab = old && old.contains(document.activeElement) ? document.activeElement.dataset.tab : null;
    const panel = el("aside", PANEL + tools.side + ":0");
    panel.id = "rw-devtools";
    panel.setAttribute("aria-label", "Rational devtools");
    panel.addEventListener("keydown", (e) => { if (e.key === "Escape") closeTools(); });
    const head = el("div", "display:flex;gap:6px;align-items:center;padding:8px 10px;border-bottom:1px solid #4a2d52");
    head.append(el("strong", "color:#ff8fb3;margin-right:auto", "Rational"));
    const own = window.rational?._page ? [["components", "Components"], ["updates", `Updates (${tools.log.length})`]] : [];
    for (const [tab, label] of [...own, ...Object.entries(extra).map(([name, t]) => [name, t.label])]) {
      const b = el("button", BUTTON + (tools.tab === tab ? ";background:#4a2d52" : ""), label);
      b.type = "button";
      b.dataset.tab = tab;
      b.setAttribute("aria-pressed", String(tools.tab === tab));
      b.onclick = () => { if (tools.tab !== tab) extra[tools.tab]?.leave(); tools.tab = tab; draw(); };
      head.append(b);
    }
    const move = el("button", BUTTON, "⇆");
    move.type = "button";
    move.title = `Move the panel to the ${tools.side === "right" ? "left" : "right"}`;
    move.setAttribute("aria-label", move.title);
    move.dataset.tab = "move";
    move.onclick = () => { tools.side = tools.side === "right" ? "left" : "right"; draw(); };
    head.append(move);
    const close = el("button", BUTTON, "Close");
    close.type = "button";
    close.onclick = closeTools;
    head.append(close);
    const body = el("div", "flex:1;overflow:auto;padding:8px 10px");
    body.dataset.scroll = "";
    if (extra[tools.tab]) extra[tools.tab].draw(body); else if (tools.tab === "components") drawComponents(body); else drawUpdates(body);
    panel.append(head, body);
    if (old) old.replaceWith(panel); else document.body.append(panel);
    body.scrollTop = scroll;
    if (focusedTab) panel.querySelector(`[data-tab="${focusedTab}"]`)?.focus();
  }

  function table(title, values) {
    const keys = Object.keys(values || {});
    const box = el("div", "margin:2px 0 4px 14px");
    if (!keys.length) return box;
    box.append(el("div", "color:#b98aa8", title));
    for (const k of keys) {
      const row = el("div", "padding-left:10px;white-space:pre-wrap;word-break:break-word");
      row.append(el("span", "color:#ffd479", k), el("span", "", " = " + json(values[k])));
      box.append(row);
    }
    return box;
  }

  function drawComponents(body) {
    const snap = tools.snap;
    if (!snap) { body.append(el("div", "opacity:.7", "Loading the page's components...")); return; }
    body.append(el("div", "opacity:.7;margin-bottom:6px", `${snap.path || ""} · revision ${snap.revision}`));
    const kids = new Map();
    for (const c of snap.components) {
      if (!kids.has(c.parent)) kids.set(c.parent, []);
      kids.get(c.parent).push(c);
    }
    const add = (parent, c) => {
      const node = el("details", "margin:2px 0 2px 8px;border-left:1px solid #3a2640;padding-left:6px");
      node.open = !tools.closed.has(c.id);
      node.addEventListener("toggle", () => { if (node.open) tools.closed.delete(c.id); else tools.closed.add(c.id); });
      const summary = el("summary", "cursor:pointer");
      summary.append(el("span", "color:#ff8fb3", c.name));
      if (c.key !== null) summary.append(el("span", "color:#b98aa8", ` key=${c.key}`));
      if (c.client) summary.append(el("span", "color:#7fd1b9", " client"));
      summary.append(el("span", "opacity:.6", ` ${c.id}${c.where ? " · " + c.where : ""}`));
      summary.addEventListener("mouseenter", () => outline(c.id, true));
      summary.addEventListener("mouseleave", () => outline(c.id, false));
      node.append(summary, table("props", c.props), table(c.client ? "state (first render)" : "state", c.state));
      const island = c.client && document.querySelector(`rw-island[data-rw-uid="${CSS.escape(c.id)}"]`);
      if (island && island.__rw) node.append(table("state (in the browser now)", { ...island.__rw.s }));
      if (c.handlers.length) {
        const box = el("div", "margin:2px 0 4px 14px");
        box.append(el("div", "color:#b98aa8", "handlers"));
        for (const h of c.handlers) box.append(el("div", "padding-left:10px", h));
        node.append(box);
      }
      for (const child of kids.get(c.id) || []) add(node, child);
      parent.append(node);
    };
    for (const c of kids.get(null) || []) add(body, c);
  }

  function drawUpdates(body) {
    if (!tools.log.length) { body.append(el("div", "opacity:.7", "No updates yet: use the page.")); return; }
    for (const entry of tools.log) {
      const item = el("details", "margin:0 0 6px;border-bottom:1px solid #3a2640;padding-bottom:4px");
      const summary = el("summary", "cursor:pointer");
      const time = entry.at.toTimeString().slice(0, 8) + "." + String(entry.at.getMilliseconds()).padStart(3, "0");
      summary.append(el("span", "opacity:.6", time + " "));
      if (entry.cause) {
        summary.append(el("span", "color:#ff8fb3", `${entry.cause.event} → ${entry.cause.method}`));
        summary.append(el("span", "opacity:.7", ` ${Math.round(entry.cause.ms)} ms`));
      } else {
        summary.append(el("span", "color:#7fd1b9", "pushed by the server"));
      }
      const n = entry.patches.length;
      summary.append(el("span", "opacity:.7", ` · ${n} patch${n === 1 ? "" : "es"}`));
      if (entry.error) summary.append(el("span", "color:#ffd479", ` · ${entry.error.code}: ${entry.error.message}`));
      item.append(summary);
      if (entry.cause && entry.cause.payload !== undefined && entry.cause.payload !== null) {
        item.append(table("payload", { value: entry.cause.payload }));
      }
      for (const p of entry.patches) {
        const row = el("details", "margin:2px 0 0 14px");
        const head = el("summary", "cursor:pointer", `${p.name} ${p.id} · ${p.op} · ${p.text.length} characters`);
        head.addEventListener("mouseenter", () => outline(p.id, true));
        head.addEventListener("mouseleave", () => outline(p.id, false));
        const text = p.text.length > 4000 ? p.text.slice(0, 4000) + " ..." : p.text;
        row.append(head, el("pre", "white-space:pre-wrap;word-break:break-all;opacity:.85;margin:2px 0", text));
        item.append(row);
      }
      body.append(item);
    }
  }

  // For the style builder: a tab of its own, and what the panel knows about the page.
  window.rationalDev = {
    addTab(name, tab) { extra[name] = tab; },  // before the page's load event, which makes the button
    component: (cid) => tools.snap?.components.find((c) => c.id === cid),
  };

  // Navigation without a load puts another page in the place of this one, and takes the button and the panel with it.
  document.addEventListener("rw:navigated", () => {
    tools.snap = null;
    setupTools();
    if (tools.open) { extra[tools.tab]?.leave(); draw(); }
    inspect();
  });

  const ready = () => { carriedOver(); setupTools(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
  window.addEventListener("load", ready);  // a runtime that loaded later than this script
})();
