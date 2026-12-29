/* Rational Web style builder: the "Style" tab of the devtools panel. Pick an element, change its options and see them on
 * the page, and press Save for the Python code of its Style. Served only in debug mode, after dev.js. */
(() => {
  "use strict";
  const STYLE_URL = new URL("dev/style", document.currentScript.src).href;
  const SAVED_KEY = "rw-dev-styles";  // the code waits here, in this tab, while the app reloads with the first of it
  const GENERATED = /^rw-[0-9a-f]{8}$/;
  const STATES = {
    hover: "Pointer over it", focus: "Focus", focus_visible: "Focus from the keyboard", active: "Pressed",
    disabled: "Disabled", placeholder: "Placeholder text",
  };
  const FIRST_OPEN = ["Space", "Colour"];

  const CSS_TEXT = `
    :host { display: block; }
    * { box-sizing: border-box; }
    button, input, select, textarea { font: inherit; color: inherit; background: #221728; border: 1px solid #6b4775; border-radius: 6px; }
    button { cursor: pointer; padding: 2px 8px; }
    button:hover { background: #38243f; }
    button[aria-pressed=true] { background: #e0457b; border-color: #e0457b; color: #fff; }
    button:disabled { opacity: .45; cursor: default; }
    input, select, textarea { padding: 3px 6px; min-width: 0; }
    :focus-visible { outline: 2px solid #ffd479; outline-offset: 1px; }
    .bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 8px; }
    .main { background: #e0457b; border-color: #e0457b; color: #fff; font-weight: 700; padding: 4px 12px; }
    .main:hover { background: #c93268; }
    .dim { opacity: .7; }
    .what { padding: 6px 8px; border: 1px solid #4a2d52; border-radius: 6px; margin-bottom: 8px; overflow-wrap: anywhere; }
    .grow { flex: 1; }
    details { border-top: 1px solid #3a2640; padding: 4px 0; }
    details details { border-top: 0; margin-top: 2px; }
    summary { cursor: pointer; color: #ff8fb3; padding: 2px 0; }
    details details summary { color: #b98aa8; }
    summary .count { color: #ffd479; }
    .row { display: grid; grid-template-columns: 108px 1fr 22px; gap: 6px; align-items: start; padding: 3px 0; }
    .row > span { padding-top: 3px; overflow-wrap: anywhere; }
    .row.changed > span { color: #ffd479; }
    .row[data-kind=raw] { grid-template-columns: 1fr 24px; }
    .row[data-kind=raw] > span { display: none; }
    .choices { display: flex; flex-wrap: wrap; gap: 3px; }
    .choices button { padding: 1px 4px; }
    .choices input { width: 58px; flex: 1 0 58px; padding: 1px 5px; }
    .choices input[type=color] { flex: 0 0 30px; height: 24px; padding: 1px; }
    .choices input[type=range] { flex: 1 0 110px; padding: 0; accent-color: #e0457b; }
    .choices .swatch { width: 22px; height: 22px; padding: 0; border-radius: 50%; border: 2px solid #6b4775; }
    .choices .swatch[aria-pressed=true] { outline: 2px solid #ffd479; outline-offset: 1px; }
    .reset { padding: 1px 5px; }
    textarea { width: 100%; resize: vertical; }
    .problem { grid-column: 1 / -1; color: #ffb4a2; }
    .foot { position: sticky; bottom: -8px; background: #160e1a; border-top: 1px solid #6b4775; padding: 8px 0; }
    .foot .bar { margin: 0; }
    .list { max-height: 45vh; overflow: auto; margin-bottom: 8px; }
    .list:empty { display: none; }
    label { display: inline-flex; gap: 4px; align-items: center; }
    label input { accent-color: #e0457b; }
    .saved { border: 1px solid #4a2d52; border-radius: 6px; padding: 6px 8px; margin-bottom: 6px; }
    pre { margin: 4px 0; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 30vh; overflow: auto; color: #b8e6d5; user-select: all; }
    [hidden] { display: none !important; }`;

  const state = {
    form: null,       // the options, from the server
    node: null,       // the picked element
    base: "",         // its class before any change
    shown: "",        // the class it wears now
    changes: {},      // nested as a Style is: {padding: 4, hover: {color: "red"}, viewport: {md: {padding: 8}}}
    when: [],         // the part of the style that the form shows: [], ["hover"] or ["viewport", "md"]
    answer: null,     // the server's last answer for these changes
    asked: 0,
    whole: false,     // Save gives the whole style, not only the changes
    saved: [],        // {what, code, id}: the list under the form
  };
  const done = new WeakMap();  // saved element -> {base, changes, class, id}: it stays as it is, and can be changed further
  const kept = new Map();  // class -> its rules, for the saved elements
  const rows = new Map();  // option name -> {show(value, own), problem(text), row, group}
  const pageSheet = new CSSStyleSheet();
  let ui = null;

  function make(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props || {})) {
      if (name in node) node[name] = value; else node.setAttribute(name, value);
    }
    node.append(...children.filter((c) => c !== null));
    return node;
  }
  const button = (label, onclick, props) => make("button", { type: "button", onclick, ...props }, label);

  // ---- the changes ---------------------------------------------------------------------------------------
  const part = (data, path) => path.reduce((at, step) => (at ? at[step] : undefined), data);

  function change(name, value) {
    let at = state.changes;
    for (const step of state.when) at = at[step] ??= {};
    if (value === undefined) delete at[name]; else at[name] = value;
    prune(state.changes);
    ask();
  }

  function prune(data) {
    for (const [name, value] of Object.entries(data)) {
      if (value && typeof value === "object" && name !== "raw") { prune(value); if (!Object.keys(value).length) delete data[name]; }
    }
  }

  async function ask() {
    const turn = ++state.asked;
    const query = new URLSearchParams({ class: state.base, changes: JSON.stringify(state.changes), when: state.when.join(".") });
    let answer;
    try { answer = await (await fetch(`${STYLE_URL}?${query}`, { cache: "no-store" })).json(); }
    catch { answer = { error: { path: [], message: "The server does not answer." } }; }
    if (turn !== state.asked) return;
    if (!answer.error) { state.answer = answer; wear(); }
    refresh(answer.error);
  }

  // ---- the page ------------------------------------------------------------------------------------------
  // The rules go into a sheet of the script's own: one that a strict Content-Security-Policy allows, after the page's.
  function wear() {
    const edited = Object.keys(state.changes).length || state.when.length;
    pageSheet.replaceSync([...kept.values(), ...(edited ? state.answer.rules : [])].flat().join("\n"));
    dress(edited ? state.answer.class : state.base);
  }

  function dress(name) {
    if (state.shown && state.shown !== name) state.node.classList.remove(state.shown);
    if (name) state.node.classList.add(name);
    state.shown = name;
  }

  // An update from the server gives the element its own class back.
  const watcher = new MutationObserver(() => {
    if (state.node.classList.contains(state.shown) || !state.shown) return;
    if (state.base) state.node.classList.remove(state.base);
    state.node.classList.add(state.shown);
  });

  function select(node) {
    leaveNode();
    const before = done.get(node);
    state.node = node;
    state.shown = Array.from(node.classList).find((name) => GENERATED.test(name)) || "";
    state.base = before ? before.base : state.shown;
    state.changes = before ? structuredClone(before.changes) : {};
    state.answer = null;
    state.when = [];
    watcher.observe(node, { attributes: true, attributeFilter: ["class"] });
    frame(node, true);
    setTimeout(() => frame(null), 700);
    ask();
  }

  // What was not saved goes when another element is picked or the tab is left.
  function leaveNode() {
    watcher.disconnect();
    if (!state.node) return;
    dress(done.get(state.node)?.class ?? state.base);
    pageSheet.replaceSync([...kept.values()].flat().join("\n"));
    state.node = null;
  }

  // ---- picking an element --------------------------------------------------------------------------------
  const ours = (node) => Boolean(node.closest("#rw-devtools, #rw-devtools-toggle, #rw-dev-overlay, #rw-dev-frame"));
  let picking = false;

  function frame(node) {
    let box = document.getElementById("rw-dev-frame");
    if (!node) { box?.remove(); return; }
    if (!box) {
      box = make("div", { id: "rw-dev-frame" });
      box.append(make("div"));
      document.body.append(box);
    }
    const r = node.getBoundingClientRect();
    box.style.cssText = "position:fixed;pointer-events:none;z-index:2147483645;border:2px solid #e0457b;background:#e0457b22;" +
      `left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;box-sizing:border-box`;
    box.firstChild.textContent = describe(node);
    box.firstChild.style.cssText = "position:absolute;left:-2px;background:#e0457b;color:#fff;white-space:nowrap;padding:1px 6px;" +
      `font:12px/1.5 ui-monospace,Menlo,Consolas,monospace;${r.top > 24 ? "bottom:100%" : "top:0"}`;
  }

  function describe(node) {
    const text = (node.getAttribute("aria-label") || node.value || node.textContent || "").replace(/\s+/g, " ").trim();
    return node.localName + (text ? ` “${text.length > 24 ? text.slice(0, 24) + "…" : text}”` : "");
  }

  const listeners = {
    pointermove: (e) => { if (!ours(e.target)) frame(e.target); },
    pointerdown: halt, mousedown: halt, mouseup: halt, click: halt,
    pointerup: (e) => {  // not at the click: a disabled button gets none
      if (ours(e.target)) return;
      halt(e);
      setTimeout(() => { pick(false); select(e.target); });  // after the click, which is not for the page
    },
    keydown: (e) => { if (e.key === "Escape") { halt(e); pick(false); } },
  };

  function halt(e) {
    if (e.type !== "keydown" && ours(e.target)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
  }

  function pick(on) {
    if (on === picking) return;
    picking = on;
    for (const [type, listener] of Object.entries(listeners)) {
      if (on) window.addEventListener(type, listener, true); else window.removeEventListener(type, listener, true);
    }
    document.documentElement.style.cursor = on ? "crosshair" : "";
    frame(null);
    if (ui) refresh();
  }

  // For the keyboard, and for what is under something else.
  function step(way) {
    const from = state.node;
    const next = !from ? document.querySelector("main") || document.body.firstElementChild
      : { up: from.parentElement, in: from.firstElementChild, back: from.previousElementSibling, on: from.nextElementSibling }[way];
    if (next && next !== document.body && next !== document.documentElement && !ours(next)) select(next);
  }

  // ---- the form ------------------------------------------------------------------------------------------
  // A number stays one (12 is 12px), and everything else is text, as in Python.
  const typed = (text, option) => (option.number && /^-?(\d+\.?\d*|\.\d+)$/.test(text) ? Number(text) : text);
  const asText = (value) => (value === undefined || typeof value === "boolean" ? "" : String(value));

  function optionRow(option, group) {
    const { name } = option;
    const controls = option.kind === "raw" ? rawControls() : choiceControls(option);
    const reset = button("×", () => change(name, undefined), { className: "reset", title: "Take my change back" });
    reset.setAttribute("aria-label", `Take the change of ${name} back`);
    const problem = make("div", { className: "problem", hidden: true });
    const row = make("div", { className: "row", role: "group" }, make("span", {}, name), controls.node, reset, problem);
    row.setAttribute("aria-label", name);
    row.dataset.kind = option.kind;
    rows.set(name, {
      row, group,
      show(value, own) {
        controls.show(value);
        row.classList.toggle("changed", own);
        reset.hidden = !own;
      },
      problem(text) { problem.textContent = text || ""; problem.hidden = !text; },
    });
    return row;
  }

  function choiceControls(option) {
    const { name, kind } = option;
    const node = make("div", { className: "choices" });
    const buttons = option.choices.map((choice) => {
      const label = choice.label || String(choice.value);
      const b = button(kind === "color" ? "" : label, () => change(name, b.ariaPressed === "true" ? undefined : choice.value), { title: choice.title || label });
      if (kind === "color") {
        b.className = "swatch";
        b.style.background = `var(--rw-color-${label.replaceAll("_", "-")})`;
        b.setAttribute("aria-label", label);
      }
      node.append(b);
      return [choice.value, b];
    });
    const field = make("input", { type: "text", spellcheck: false, hidden: option.free === false });
    field.setAttribute("aria-label", `${name}: a value of your own`);
    field.oninput = () => change(name, field.value.trim() === "" ? undefined : typed(field.value.trim(), option));
    field.onkeydown = (e) => {
      const by = { ArrowUp: 1, ArrowDown: -1 }[e.key];
      const now = field.value.trim() || field.placeholder;
      const found = option.number && by && /^(-?\d+(?:\.\d+)?)(px|rem|em|%)?$/.exec(now);
      if (!found) return;
      e.preventDefault();
      const small = found[2] === "rem" || found[2] === "em" ? 0.1 : 1;
      const next = Number((Number(found[1]) + by * small * (e.shiftKey ? 10 : 1)).toFixed(3));
      field.value = `${next}${found[2] && found[2] !== "px" ? found[2] : ""}`;
      field.oninput();
    };
    const picker = kind === "color" ? make("input", { type: "color", oninput: () => change(name, picker.value) }) : null;
    picker?.setAttribute("aria-label", `${name}: any colour`);
    const slider = kind === "slider" ? make("input", { type: "range", min: 0, max: 1, step: 0.05, oninput: () => change(name, Number(slider.value)) }) : null;
    slider?.setAttribute("aria-label", `${name}: slider`);
    node.append(...[slider, picker, field].filter(Boolean));
    return {
      node,
      show(value) {
        for (const [choice, b] of buttons) b.ariaPressed = String(choice === value);
        const chosen = option.choices.some((choice) => choice.value === value);
        const computed = option.css && state.node ? getComputedStyle(state.node).getPropertyValue(option.css) : "";
        field.placeholder = kind === "color" && chosen ? String(value) : state.when.length ? "" : computed;
        if (field.getRootNode().activeElement !== field) field.value = chosen ? "" : asText(value);
        if (slider) slider.value = value ?? (computed || 1);
        if (picker && /^#[0-9a-f]{6}$/i.test(value)) picker.value = value;
      },
    };
  }

  // "any CSS": one declaration per line
  function rawControls() {
    const node = make("textarea", { rows: 3, spellcheck: false, placeholder: "text-underline-offset: 3px\none property on each line" });
    node.setAttribute("aria-label", "raw: any other CSS");
    node.oninput = () => {
      const lines = node.value.split("\n").map((line) => /^\s*([\w-]+)\s*:\s*(.+?);?\s*$/.exec(line)).filter(Boolean);
      change("raw", lines.length ? Object.fromEntries(lines.map(([, name, value]) => [name, value])) : undefined);
    };
    return {
      node,
      show(value) {
        if (node.getRootNode().activeElement !== node) node.value = Object.entries(value || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
      },
    };
  }

  function build(form) {
    const groups = form.groups.map(({ title, main, more }) => {
      const count = make("span", { className: "count" });
      const box = make("details", { open: FIRST_OPEN.includes(title) }, make("summary", {}, title + " ", count));
      const group = { box, count, more: null };
      box.append(...main.map((option) => optionRow(option, group)));
      if (more.length) {
        group.more = make("details", {}, make("summary", {}, "More"), ...more.map((option) => optionRow({ ...option, more: true }, group)));
        box.append(group.more);
      }
      return group;
    });
    const sizes = (kind, label) => make("optgroup", { label }, ...Object.entries(form[kind]).map(
      ([name, widths]) => make("option", { value: `${kind}.${name}` }, `${name}: ${widths}`)));
    const when = make("select", { onchange: () => { state.when = when.value ? when.value.split(".") : []; ask(); } },
      make("option", { value: "" }, "Always"),
      make("optgroup", { label: "State" }, ...form.states.map((name) => make("option", { value: name }, STATES[name] || name))),
      sizes("viewport", "Width of the window"), sizes("container", "Width of the container"));
    when.setAttribute("aria-label", "When the options apply");
    const search = make("input", { type: "search", className: "grow", placeholder: "Find an option" });
    search.setAttribute("aria-label", "Find an option");
    search.oninput = () => filter(search.value.trim().toLowerCase().replaceAll(" ", "_"), groups);
    ui.form.append(make("div", { className: "bar" }, when, search), ...groups.map((g) => g.box));
    ui.when = when;
    ui.groups = groups;
  }

  function filter(text, groups) {
    for (const [name, { row }] of rows) row.hidden = !name.includes(text);
    for (const group of groups) {
      const found = (root) => Array.from(root.querySelectorAll(".row")).some((row) => !row.hidden);
      group.box.hidden = !found(group.box);
      if (group.more) group.more.hidden = !found(group.more);
      if (text) { group.box.open = true; if (group.more && found(group.more)) group.more.open = true; }
    }
  }

  function refresh(error) {
    const { node, answer } = state;
    ui.pick.ariaPressed = String(picking);
    ui.pick.textContent = picking ? "Click an element, or press Escape" : "Pick an element";
    ui.form.hidden = ui.actions.hidden = !node || !answer;
    ui.foot.hidden = ui.actions.hidden && !state.saved.length;
    ui.what.hidden = !node;
    ui.hint.hidden = Boolean(node);
    ui.problem.textContent = error && !error.path.length ? error.message : "";
    if (!node) return;
    const owner = node.closest("[data-rw-c]");
    const component = owner && window.rationalDev.component(owner.getAttribute("data-rw-c"));
    ui.what.replaceChildren(make("strong", {}, describe(node)), make("span", { className: "dim" },
      (component ? ` in ${component.name}${component.where ? ", " + component.where : ""}` : "") + (state.base ? "" : " · has no style yet")));
    if (!answer) return;
    ui.when.value = state.when.join(".");
    const values = part(answer.style, state.when) || {};
    const own = part(state.changes, state.when) || {};
    const problems = new Map();
    for (const [path, prop, value] of answer.css) {
      if (!CSS.supports(prop, value)) problems.set(path.join("."), `The browser does not understand ${prop}: ${value}`);
    }
    if (error) problems.set(error.path.join("."), error.message);
    for (const group of ui.groups) group.set = 0;
    for (const [name, control] of rows) {
      control.show(name in own ? own[name] : values[name], name in own);
      control.problem(problems.get([...state.when, name].join(".")));
      if (values[name] !== undefined) control.group.set++;
    }
    for (const { count, set } of ui.groups) count.textContent = set ? `(${set})` : "";
    ui.save.disabled = Boolean(error) || !(state.whole ? Object.keys(answer.style) : Object.keys(state.changes)).length;
    ui.discard.disabled = !Object.keys(state.changes).length;
    ui.note.textContent = state.when.length ? "The page shows it as if this were the case now." : "";
  }

  // ---- saving --------------------------------------------------------------------------------------------
  async function save() {
    if (state.when.length) {  // the page shows a state: back to the style as it is
      state.when = [];
      await ask();
    }
    const { node, base, changes, answer } = state;
    const id = done.get(node)?.id ?? `${Date.now()}`;
    if (Object.keys(changes).length) {
      done.set(node, { base, changes: structuredClone(changes), class: answer.class, id });
      kept.set(answer.class, answer.rules);
    }
    state.saved = state.saved.filter((item) => item.id !== id);
    state.saved.unshift({ id, what: describe(node), code: state.whole ? answer.code.whole : answer.code.changes });
    store();
    drawSaved();
  }

  function discard() {
    done.delete(state.node);
    state.changes = {};
    ask();
  }

  function store() {
    try { sessionStorage.setItem(SAVED_KEY, JSON.stringify(state.saved)); } catch { /* storage off */ }
  }

  function drawSaved() {
    ui.saved.replaceChildren(...state.saved.map((item, i) => {
      const code = make("pre", { tabIndex: 0 }, item.code);
      const copy = button("Copy", async () => {
        try { await navigator.clipboard.writeText(item.code); copy.textContent = "Copied"; }
        catch { getSelection().selectAllChildren(code); copy.textContent = "Press Ctrl+C"; }  // no clipboard without https
      });
      const drop = button("×", () => { state.saved.splice(i, 1); store(); drawSaved(); refresh(); }, { title: "Remove from this list" });
      drop.setAttribute("aria-label", `Remove the code of ${item.what}`);
      return make("div", { className: "saved" },
        make("div", { className: "bar" }, make("span", { className: "grow dim" }, item.what), copy, drop), code);
    }));
  }

  // ---- the tab -------------------------------------------------------------------------------------------
  function start() {
    try { state.saved = JSON.parse(sessionStorage.getItem(SAVED_KEY) || "[]"); } catch { /* storage off */ }
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, pageSheet];
    const host = make("div");
    const root = host.attachShadow({ mode: "open" });  // the app's own CSS stays out
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS_TEXT);
    root.adoptedStyleSheets = [sheet];
    host.addEventListener("keydown", (e) => { if (e.key === "Escape") e.stopPropagation(); });  // would close the panel
    const ways = [["up", "↑", "The element around it"], ["in", "↓", "The first element in it"], ["back", "←", "The element before it"], ["on", "→", "The element after it"]];
    const whole = make("input", { type: "checkbox", onchange: () => { state.whole = whole.checked; refresh(); } });
    ui = {
      host,
      pick: button("", () => pick(!picking), { className: "main" }),
      what: make("div", { className: "what" }),
      problem: make("div", { className: "problem", role: "status" }),
      form: make("div"),
      note: make("span", { className: "dim" }),
      save: button("Save", save, { className: "main" }),
      discard: button("Discard", discard),
      saved: make("div", { className: "list", role: "region", ariaLabel: "Saved styles" }),
      hint: make("p", { className: "dim" }, "Pick an element of the page, or go from one to the next with the arrows. Change it here and see " +
        "it on the page. Save gives the code of its Style: put it in your file as style=... of the element."),
    };
    ui.what.onmouseenter = () => { if (state.node) frame(state.node); };
    ui.what.onmouseleave = () => { if (!picking) frame(null); };
    ui.actions = make("div", { className: "bar" }, ui.save, ui.discard,
      make("label", { title: "Not only what you changed" }, whole, "the whole style"), ui.note);
    ui.foot = make("div", { className: "foot" }, ui.saved, ui.actions);
    root.append(
      make("div", { className: "bar" }, ui.pick, ...ways.map(([way, sign, title]) => {
        const b = button(sign, () => step(way), { title });
        b.setAttribute("aria-label", title);
        return b;
      })),
      ui.hint, ui.what, ui.problem, ui.form, ui.foot);
    fetch(`${STYLE_URL}/form`, { cache: "no-store" }).then((r) => r.json()).then((form) => { state.form = form; build(form); refresh(); });
    drawSaved();
  }

  window.rationalDev.addTab("style", {
    label: "Style",
    draw(body) {
      if (!ui) start();
      body.append(ui.host);
      if (state.node && !state.node.isConnected) leaveNode();  // the page put another element in its place
      refresh();
    },
    leave() { pick(false); leaveNode(); refresh(); },
  });
})();
