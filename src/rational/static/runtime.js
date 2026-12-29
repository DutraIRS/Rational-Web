/* Rational Web browser runtime (protocol v1).
 * Event delegation -> POST /_rational/event -> morph patched components.
 * No framework, no build step. Python never runs here. */
(() => {
  "use strict";
  const MANIFEST = "script#rw-manifest";  // by tag: markup a page inserts (unsafe_html) may carry any id
  const STYLES = "style#rw-styles";
  const RELOADED_KEY = "rw:reloaded";  // in sessionStorage: the component scripts this tab reloaded a page for
  const manifestEl = document.querySelector(MANIFEST);
  if (!manifestEl || window.rational) return;
  let M = JSON.parse(manifestEl.textContent);
  const PROTOCOL = 1;
  const INPUT_DEBOUNCE_MS = 150;
  let rev = M.rev;
  let lastSeq = M.seq || 0;
  let busy = false;
  let inFlight = null;  // the event being answered
  let source = null;
  let retryMs = 0;  // how long the last try to open the stream again waited; 0 once it is open
  let answered = null;  // the event that the batch being applied answers (see takesServerValue)
  let shifted = false;  // the element being morphed is in a list without keys whose length changed (as above)
  let epoch = 0;  // bumped on every client-side navigation so late responses from the old page are ignored
  let navAbort = null;
  let pendingSnapshot = null;  // set by js.optimistic, claimed by the event it precedes
  let here = location.pathname + location.search;
  const held = [];  // pushed batches that arrived while an event was in flight
  const queue = [];
  const timers = new Map();

  // The runtime's own notices: English here, the visitor's language when the page's manifest carries it
  // (the app translated rw.browser.<name>). fill() puts values into a text's {placeholders}; an unknown one stays.
  const say = (name, english) => (M.msg && M.msg[name]) || english;
  const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (whole, key) => (hasOwn(values, key) ? String(values[key]) : whole));

  // A text with a {count}: the form for exactly this number, or the one its language has for it, as in rational.i18n.
  function sayCount(name, count, english, one = english) {
    let form = "other";
    try { form = new Intl.PluralRules(document.documentElement.lang).select(count); } catch { /* no known language */ }
    const forms = [["zero", "one", "two"][count], form, "other"].map((f) => M.msg && M.msg[`${name}.${f}`]);
    return fill(forms.find(Boolean) || say(name, count === 1 ? one : english), { count });
  }

  // ---- event delegation ------------------------------------------------------------
  // Events that bubble are caught once, on the document. Focus is caught as focusin/focusout, which bubble.
  const DOM_EVENTS = {
    click: "click", input: "input", change: "change", submit: "submit", keydown: "keydown", focusout: "blur",
    focusin: "focus", keyup: "keyup", pointerdown: "pointerdown", pointerup: "pointerup", pointermove: "pointermove",
    pointercancel: "pointercancel", touchstart: "touchstart", touchmove: "touchmove", touchend: "touchend",
    touchcancel: "touchcancel", dragstart: "dragstart", dragover: "dragover", drop: "drop", dragend: "dragend",
  };
  // These do not bubble. They are caught on their way down to the target (capture), and an element only
  // hears about itself, so a handler on a list does not fire for each of its rows.
  const EXACT_EVENTS = { pointerenter: "pointerenter", pointerleave: "pointerleave", scroll: "scroll" };
  // Events that arrive in streams: sent at most this often (ms), newest last, unless the element says
  // data-rw-throttle-<event>. Together they stay well inside the server's rate limit for events.
  const STREAM_MS = { pointermove: 100, scroll: 100, touchmove: 100, dragover: 100 };
  const STREAM_GAP_MS = 60;  // between any two streamed sends that use the default
  const streams = new Set();  // streamed events waiting for their turn
  let lastStreamed = 0;

  for (const [domType, name] of Object.entries(DOM_EVENTS)) {
    document.addEventListener(domType, (e) => {
      if (domType === "dragstart" || domType === "dragover" || domType === "drop") dragPhase(domType, e);
      handle(e, name);
      if (domType === "dragend") { dragging = null; clearDragMarks(); }  // after its handler has heard the item
      if (domType === "keydown" && e.key === "Enter" && !e.isComposing) handle(e, "enter");
    }, { passive: domType.startsWith("touch") });
  }

  for (const [domType, name] of Object.entries(EXACT_EVENTS)) {
    document.addEventListener(domType, (e) => {
      handle(e, name, true);
      // Hover is for a mouse or a pen: a finger leaves nothing to hover over.
      if (name !== "scroll" && e.pointerType !== "touch") handle(e, "hover", true);
    }, true);
  }

  function handle(e, name, exact) {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    const selector = `[data-rw-on-${name}],[data-rw-js-${name}],[data-rw-x-${name}]`;
    const el = exact ? (target.matches(selector) ? target : null) : target.closest(selector);
    if (!el) return;
    const ops = el.getAttribute(`data-rw-js-${name}`);
    const handler = el.getAttribute(`data-rw-on-${name}`);
    const local = el.getAttribute(`data-rw-x-${name}`);  // a client component's handler: runs right here
    if ((handler || local) && (name === "submit" || name === "enter" || (name === "click" && el.closest("a[href]")))) {
      e.preventDefault();
    }
    if (ops && runOps(JSON.parse(ops), el) === false) { e.preventDefault(); return; }
    if (local && window.rational._islandEvent) window.rational._islandEvent(local, name, el, payloadFor(name, el, e));
    if (!handler) { pendingSnapshot = null; return; }
    if (name === "click" && (el.disabled || el.getAttribute("aria-disabled") === "true")) return;
    if (name === "input") {
      clearTimeout(timers.get(el));
      timers.set(el, setTimeout(() => { timers.delete(el); enqueue(handler, name, el, e); }, INPUT_DEBOUNCE_MS));
      return;
    }
    if (STREAM_MS[name]) { stream(el, name, e); return; }
    flushPendingInputs();
    enqueue(handler, name, el, e);
  }

  function flushPendingInputs() {
    // Make sure "type then click" sends the typed value before the click.
    for (const [el, t] of timers) {
      clearTimeout(t);
      timers.delete(el);
      const h = el.getAttribute("data-rw-on-input");
      if (h) enqueue(h, "input", el, null);
    }
    // And that the last place the pointer was reaches the server before the click that ends the move.
    for (const st of Array.from(streams)) release(st);
  }

  // A streamed event goes at once if its time has come, and otherwise once it has: the newest one is sent.
  function stream(el, name, e) {
    const st = (el.__rwStream ||= {})[name] ||= { el, name, last: 0, timer: 0, e: null };
    st.e = e;
    if (!st.timer) settle(st);
  }

  function settle(st) {
    const own = Number(st.el.getAttribute(`data-rw-throttle-${st.name}`));
    const now = Date.now();
    let wait = st.last + (own > 0 ? own : STREAM_MS[st.name]) - now;
    if (!(own > 0)) wait = Math.max(wait, lastStreamed + STREAM_GAP_MS - now);
    if (wait > 0) {
      st.timer = setTimeout(() => settle(st), wait);
      streams.add(st);
    } else {
      release(st);
    }
  }

  function release(st) {
    clearTimeout(st.timer);
    st.timer = 0;
    streams.delete(st);
    const handler = st.el.getAttribute(`data-rw-on-${st.name}`);
    const e = st.e;
    st.e = null;
    if (!handler || !e || !st.el.isConnected) return;
    st.last = lastStreamed = Date.now();
    enqueue(handler, st.name, st.el, e);
  }

  function valueOf(el) {
    if (el.dataset.rwChecks !== undefined) return Array.from(el.querySelectorAll("input:checked"), (o) => o.value);
    if (el.getAttribute("role") === "radiogroup") return el.querySelector("input:checked")?.value ?? null;
    if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) return el.checked;
    if (el instanceof HTMLSelectElement && el.multiple) return Array.from(el.selectedOptions, (o) => o.value);
    return "value" in el ? el.value : null;
  }

  function formData(form) {
    const out = {};
    for (const [k, v] of new FormData(form)) {
      if (typeof v !== "string") continue;
      if (k in out) out[k] = [].concat(out[k], v); else out[k] = v;
    }
    // A checkbox group (two or more boxes of one name) sends a list, even when one or none is ticked.
    // A single checkbox keeps sending its value or nothing, as before.
    const groups = {};
    for (const el of form.elements) {
      if (el instanceof HTMLInputElement && el.type === "checkbox" && el.name && !el.disabled) {
        groups[el.name] = (groups[el.name] || 0) + 1;
      }
    }
    for (const [name, count] of Object.entries(groups)) {
      if (count < 2) continue;
      const value = out[name];
      out[name] = value === undefined ? [] : Array.isArray(value) ? value : [value];
    }
    return out;
  }

  // What the browser reports about an event, in the shapes of rational.eventdata. The server checks every
  // field again; these only keep what the browser can tell it inside sane bounds.
  const num = (v) => (Number.isFinite(v) ? v : 0);
  const int = (v, lo, hi) => Math.min(hi, Math.max(lo, Math.trunc(num(v))));

  function modifiers(e) {
    return { ctrl: Boolean(e.ctrlKey), alt: Boolean(e.altKey), shift: Boolean(e.shiftKey), meta: Boolean(e.metaKey) };
  }

  function pointerData(el, e) {
    const r = el.getBoundingClientRect();
    return {
      x: num(e.clientX), y: num(e.clientY), offset_x: num(e.clientX - r.left), offset_y: num(e.clientY - r.top),
      width: num(r.width), height: num(r.height), button: int(e.button, -1, 31), buttons: int(e.buttons, 0, 31),
      pointer_type: ["mouse", "pen", "touch"].includes(e.pointerType) ? e.pointerType : "mouse",
      pointer_id: int(e.pointerId, 0, 2 ** 31), ...modifiers(e),
    };
  }

  function keyData(_el, e) {
    return { key: String(e.key).slice(0, 64), code: String(e.code || "").slice(0, 64), repeat: Boolean(e.repeat), ...modifiers(e) };
  }

  function scrollData(el) {
    return {
      top: num(el.scrollTop), left: num(el.scrollLeft), content_height: num(el.scrollHeight),
      content_width: num(el.scrollWidth), view_height: num(el.clientHeight), view_width: num(el.clientWidth),
    };
  }

  function touchData(el, e) {
    const r = el.getBoundingClientRect();
    const points = (list) => Array.from(list || [], (t) => ({
      id: int(t.identifier, 0, 2 ** 53), x: num(t.clientX), y: num(t.clientY),
      offset_x: num(t.clientX - r.left), offset_y: num(t.clientY - r.top),
    })).slice(0, 20);
    return { touches: points(e.touches), changed: points(e.changedTouches), width: num(r.width), height: num(r.height), ...modifiers(e) };
  }

  function dragData(el, e) {
    const ended = e.type === "dragend";
    return {
      ...pointerData(el, e), item: dragging ? dragging.item : null, keyboard: Boolean(e.rwKeyboard),
      dropped: ended ? e.rwDropped ?? Boolean(dragging && dragging.dropped) : null,
    };
  }

  const DATA_OF = {
    click: pointerData, pointerdown: pointerData, pointerup: pointerData, pointermove: pointerData,
    pointercancel: pointerData, pointerenter: pointerData, pointerleave: pointerData,
    keydown: keyData, keyup: keyData, enter: keyData, scroll: scrollData,
    touchstart: touchData, touchmove: touchData, touchend: touchData, touchcancel: touchData,
    dragstart: dragData, dragover: dragData, drop: dragData, dragend: dragData,
  };

  function payloadFor(name, el, e) {
    if (name === "submit") return { form: formData(el) };
    if (name === "input" || name === "change" || name === "blur" || name === "focus") return { value: valueOf(el) };
    const build = DATA_OF[name];
    const data = build && e ? { data: build(el, e) } : {};
    if (name === "keydown" || name === "enter" || name === "keyup") return { key: e ? e.key : null, value: valueOf(el), ...data };
    if (name === "hover") return { value: Boolean(e) && e.type === "pointerenter" };
    return data;
  }

  // ---- drag and drop -------------------------------------------------------------------------
  // drag="item" on an element makes it draggable (data-rw-drag); an on_drop handler makes a drop target.
  // The mouse uses the browser's own drag and drop. The keyboard path: Space or Enter on a draggable element
  // picks it up, the arrow keys move between drop targets, Space or Enter drops, Escape cancels. It fires
  // the same events (dragstart, dragover, drop, dragend), flagged keyboard, and announces each step.
  // What is dragged and whether it was dropped are kept here, not read back from the browser's dataTransfer,
  // which engines fill differently (WebKit can hide a custom type until the drop and report no dropEffect).
  const DROP = "[data-rw-on-drop],[data-rw-js-drop],[data-rw-x-drop]";
  const ITEM_TYPE = "application/x-rational-item";
  let dragging = null;  // { item, dropped } from a dragstart on this page to its dragend (item null for text, a link...)
  let grab = null;  // { el, targets, at } during a keyboard drag

  function dragPhase(type, e) {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    if (type === "dragstart") {
      const el = target.closest("[data-rw-drag]");
      const drag = dragging = { item: el ? el.getAttribute("data-rw-drag") : null, dropped: false };
      // Marked once the browser has taken its picture of the element, which follows the pointer undimmed.
      if (el) setTimeout(() => { if (dragging === drag) el.setAttribute("data-rw-dragging", ""); }, 0);
      if (el && e.dataTransfer) {
        e.dataTransfer.setData(ITEM_TYPE, dragging.item);  // Firefox does not start a drag without data
        e.dataTransfer.effectAllowed = "move";
      }
      // dragend goes to the element picked up. One that left the page during the drag (a re-render replaced
      // it) does not pass it on to the document, so it says here that the drag is over.
      target.addEventListener("dragend", () => { if (!target.isConnected) { dragging = null; clearDragMarks(); } }, { once: true });
    } else {
      // A drag that began somewhere else (a file from the desktop) had no dragstart here, so it has no item.
      const zone = target.closest(DROP);
      if (zone) {
        e.preventDefault();  // tells the browser a drop is welcome here
        if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
        if (type === "drop" && dragging) dragging.dropped = true;
      }
      markDrop(type === "dragover" ? zone : null);
    }
  }

  // data-rw-dragging marks the element being dragged; once the drag is over, nothing is marked.
  function clearDragMarks() {
    markDrop(null);
    for (const el of document.querySelectorAll("[data-rw-dragging]")) el.removeAttribute("data-rw-dragging");
  }

  // data-rw-drop-over marks the drop target the drag is over, so CSS can show it.
  function markDrop(zone) {
    for (const t of document.querySelectorAll("[data-rw-drop-over]")) {
      if (t !== zone) t.removeAttribute("data-rw-drop-over");
    }
    if (zone) zone.setAttribute("data-rw-drop-over", "");
  }

  document.addEventListener("dragleave", (e) => {
    const zone = e.target instanceof Element ? e.target.closest("[data-rw-drop-over]") : null;
    if (zone && !(e.relatedTarget instanceof Element && zone.contains(e.relatedTarget))) zone.removeAttribute("data-rw-drop-over");
  });

  // What a screen reader says next. A moment later, because one that is not there yet, or that says the same
  // again, is not read out; of several in that moment, only the last still matters.
  let announcing = 0;
  function announce(text, wait = 100) {
    let region = document.getElementById("rw-announcer");
    if (!region) {
      region = document.createElement("div");
      region.id = "rw-announcer";
      region.setAttribute("aria-live", "assertive");
      region.style.cssText = "position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap";
      document.body.appendChild(region);
    }
    region.textContent = "";
    clearTimeout(announcing);
    announcing = setTimeout(() => { region.textContent = text; }, wait);
  }

  function labelOf(el, unnamed) {
    const named = document.getElementById(el.getAttribute("aria-labelledby")) || el;
    return el.getAttribute("aria-label") || named.textContent.replace(/\s+/g, " ").trim().slice(0, 60) || el.getAttribute("data-rw-drag") || unnamed;
  }
  const itemName = (el) => labelOf(el, say("drag_item", "item"));
  const targetName = (el) => labelOf(el, say("drag_target", "drop target"));

  // An event of our own, shaped like the browser's, for a drag made with the keys.
  function dragEvent(type, el, key, dropped) {
    const r = el.getBoundingClientRect();
    return {
      type, target: el, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0, buttons: 0,
      ctrlKey: key.ctrlKey, altKey: key.altKey, shiftKey: key.shiftKey, metaKey: key.metaKey,
      rwKeyboard: true, rwDropped: dropped, preventDefault() {},
    };
  }

  function pickUp(el, key) {
    const targets = Array.from(document.querySelectorAll(DROP)).filter((t) => t !== el && !el.contains(t) && t.getClientRects().length);
    if (!targets.length) return;
    key.preventDefault();
    grab = { el, targets, at: -1 };
    dragging = { item: el.getAttribute("data-rw-drag"), dropped: false };
    el.setAttribute("data-rw-dragging", "");
    handle(dragEvent("dragstart", el, key), "dragstart");
    announce(fill(say("drag_picked_up", "Picked up {item}. Use the arrow keys to choose where to drop it, Space or Enter to drop, Escape to cancel."), { item: itemName(el) }));
  }

  function moveGrab(step, key) {
    grab.at = Math.min(Math.max(grab.at + step, 0), grab.targets.length - 1);
    const zone = grab.targets[grab.at];
    markDrop(zone);
    zone.scrollIntoView({ block: "nearest" });
    handle(dragEvent("dragover", zone, key), "dragover");
    announce(fill(say("drag_over", "{target}, {position} of {total}"), { target: targetName(zone), position: grab.at + 1, total: grab.targets.length }));
  }

  function letGo(drop, key) {
    const { el, targets, at } = grab;
    grab = null;
    const zone = drop ? targets[at] : null;
    if (zone) handle(dragEvent("drop", zone, key), "drop");
    markDrop(null);
    el.removeAttribute("data-rw-dragging");
    handle(dragEvent("dragend", el, key, Boolean(zone)), "dragend");
    dragging = null;
    announce(zone
      ? fill(say("drag_dropped", "Dropped {item} on {target}"), { item: itemName(el), target: targetName(zone) })
      : say("drag_cancelled", "Cancelled"));
  }

  const GRAB_STEPS = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };

  document.addEventListener("keydown", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!grab) {
      if (target && target.hasAttribute("data-rw-drag") && (e.key === " " || e.key === "Enter") && !e.defaultPrevented && !e.isComposing) pickUp(target, e);
    } else if (e.key in GRAB_STEPS) {
      e.preventDefault();
      moveGrab(GRAB_STEPS[e.key], e);
    } else if (e.key === " " || e.key === "Enter") {
      e.preventDefault();
      if (grab.at < 0) announce(say("drag_choose_first", "Choose a place to drop it first.")); else letGo(true, e);
    } else if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.preventDefault();
      letGo(false, e);
    }
  });

  document.addEventListener("focusout", (e) => {
    if (grab && e.target === grab.el) letGo(false, e);
  });

  // ---- transport ------------------------------------------------------------------------
  function enqueue(handler, name, el, e) {
    const payload = payloadFor(name, el, e);
    const snapshot = pendingSnapshot;
    pendingSnapshot = null;
    if (name === "submit" && [inFlight, ...queue].some((q) => q && q.el === el && sameForm(q, payload))) return;
    if (name === "input" || STREAM_MS[name]) {
      const pending = queue.find((q) => q.handler === handler && q.name === name);
      if (pending) { pending.payload = payload; return; }
    }
    // The second click of a double click, perhaps: if the first one removes the row, this one has nothing to report.
    const again = [inFlight, ...queue].some((q) => q && q.el === el && q.handler === handler);
    queue.push({ handler, name, el, payload, snapshot, again });
    pump();
  }

  // A double click on "Pay" submits the same form, with the same values, again before the answer to the first is here.
  function sameForm(item, payload) {
    return item.name === "submit" && JSON.stringify(item.payload) === JSON.stringify(payload);
  }

  // Put back a component that an optimistic operation changed, unless the server re-rendered it.
  function rollback(item, data) {
    const snap = item.snapshot;
    if (!snap) return;
    if (data && (data.patches || []).some((p) => p.id === snap.id)) return;
    const el = document.querySelector(`[data-rw-c="${CSS.escape(snap.id)}"]`);
    const tpl = document.createElement("template");
    tpl.innerHTML = snap.html;
    const prev = tpl.content.firstElementChild;
    if (!el || !prev) return;
    answered = { el, name: "submit" };  // js.set_value() may have changed a field: back to what the server sent
    morph(el, prev);
    answered = null;
  }

  async function pump() {
    if (busy) return;
    const item = queue.shift();
    if (!item) return;
    if (!M.page) { queue.length = 0; return; }  // a page without events (navigation-only manifest)
    busy = true;
    inFlight = item;
    const mine = epoch;
    const el = item.el;
    // A stream of small events is not something the user waits for: no progress bar, no busy element.
    const quiet = Boolean(STREAM_MS[item.name]);
    if (!quiet) document.documentElement.setAttribute("data-rw-busy", "");
    if (el && item.name !== "input" && !quiet) el.setAttribute("aria-busy", "true");
    try {
      const started = performance.now();
      const res = await send(item);
      if (mine !== epoch) return;  // we navigated away while this was in flight
      if (res.status === 410) { location.reload(); return; }
      const data = res.data || { error: { code: "bad_response", message: say("bad_response", "Unexpected response") } };
      const refused = data.error?.code;  // the event did not run (a handler's own 403 has other codes)
      if (res.status === 403 && (refused === "session" || refused === "csrf")) {
        if (refused === "session" || item.retried) { location.reload(); return; }
        item.retried = true;  // a sign-in in another tab changed the token: fetch it, then send again
        await refreshCsrf();
        if (mine === epoch) queue.unshift(item);
        return;
      }
      // Pushed batches rendered before this response go first, so older HTML never overwrites newer.
      const seq = typeof data.seq === "number" ? data.seq : Infinity;
      held.sort((a, b) => a.seq - b.seq);
      while (held.length && held[0].seq < seq) apply(held.shift());
      apply(data, { handler: item.handler, event: item.name, payload: item.payload, ms: performance.now() - started }, item);
      while (held.length) apply(held.shift());
      if (data.error) {
        rollback(item, data);
        showError(data.error, el, quiet || Boolean(item.row) || Boolean(item.again && refused === "stale"));
      }
      else if (el && item.name === "submit") clearErrors(el);
      else if (el) { const field = el.closest("[data-rw-field]"); if (field) clearErrors(field); }
      if (!data.error && !quiet) dropNotice();
      if (item.file) uploadStatus(item, data.error ? "error" : "done", data.error);
    } catch (err) {
      if (mine !== epoch) return;
      while (held.length) apply(held.shift());
      rollback(item, null);
      const message = say("offline", "Could not reach the server");
      if (item.file) uploadStatus(item, "error", { code: "offline", message });
      const handled = !emit(document, "rw:offline", { error: String(err), message });
      // After a moment: leaving the page also ends its requests, and is nothing to report.
      if (!handled && !quiet && !item.row) setTimeout(() => { if (mine === epoch) notify(message, el); }, 300);
      if (M.debug) console.error("[rational]", err);
    } finally {
      if (el) el.removeAttribute("aria-busy");
      if (mine === epoch) {  // else the page has changed: the queue and what is in flight are the new page's
        busy = false;
        inFlight = null;
        if (!queue.length) document.documentElement.removeAttribute("data-rw-busy");
        pump();
      }
    }
  }

  // An event goes as JSON. A file goes as the raw body of a request of its own, for the handler that its input
  // has now (an earlier event may have rendered it again), and shows its progress as it goes.
  async function send(item) {
    if (item.file) return sendFile(item);
    const res = await fetch(M.endpoint, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-RW-CSRF": M.csrf },
      body: JSON.stringify({ v: PROTOCOL, page: M.page, rev, handler: item.handler, payload: item.payload }),
    });
    return { status: res.status, data: await res.json().catch(() => null) };
  }

  function sendFile(item) {
    const handler = item.el.getAttribute("data-rw-on-upload") || "";
    const query = new URLSearchParams({ page: M.page, rev: String(rev), handler, name: item.file.name });
    uploadStatus(item, "uploading");
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();  // fetch() cannot tell how much of a body has gone
      xhr.open("POST", `${M.upload}?${query}`);
      xhr.setRequestHeader("X-RW-CSRF", M.csrf);
      xhr.upload.onprogress = (e) => uploadStatus(item, "uploading", null, e.loaded);
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { /* not JSON: the pump answers it as a bad response */ }
        resolve({ status: xhr.status, data });
      };
      xhr.onerror = xhr.onabort = () => reject(new Error("the upload did not reach the server"));
      xhr.send(item.file);  // with the file's own type as its Content-Type, when the browser knows it
    });
  }

  async function refreshCsrf() {
    const res = await fetch((M.base || "") + "/_rational/csrf", { credentials: "same-origin" });
    M.csrf = (await res.json()).csrf;
  }

  // ---- passkeys --------------------------------------------------------------------------------
  // A passkey button (rational.passkeys) carries the options the server rendered, so the browser's dialog
  // opens within the click, as Safari requires; the answer goes to the button's on_passkey handler, as JSON
  // with base64url for the binary parts. A cancelled dialog sends {error: "NotAllowedError"}.
  const fromB64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));
  const toB64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

  function credentialJSON(cred) {
    const r = cred.response;
    const response = { clientDataJSON: toB64(r.clientDataJSON) };
    if (r.attestationObject) {
      response.attestationObject = toB64(r.attestationObject);
      response.transports = typeof r.getTransports === "function" ? r.getTransports() : [];
    } else {
      response.authenticatorData = toB64(r.authenticatorData);
      response.signature = toB64(r.signature);
      response.userHandle = r.userHandle ? toB64(r.userHandle) : null;
    }
    return { id: cred.id, type: cred.type, response };
  }

  async function passkey(el) {
    const handler = el.getAttribute("data-rw-on-passkey");
    let value;
    try {
      const { mode, options: o } = JSON.parse(el.getAttribute("data-rw-passkey"));
      if (!window.PublicKeyCredential) throw Object.assign(new Error("no passkeys in this browser"), { name: "NotSupportedError" });
      o.challenge = fromB64(o.challenge);
      if (o.user) o.user.id = fromB64(o.user.id);
      for (const c of [...(o.excludeCredentials || []), ...(o.allowCredentials || [])]) c.id = fromB64(c.id);
      const cred = mode === "create"
        ? await navigator.credentials.create({ publicKey: o })
        : await navigator.credentials.get({ publicKey: o });
      value = credentialJSON(cred);
    } catch (err) {
      value = { error: (err && err.name) || "Error", message: String((err && err.message) || err) };
    }
    if (handler && el.isConnected) {
      queue.push({ handler, name: "passkey", el, payload: { value }, snapshot: null });
      pump();
    }
  }

  // ---- web push --------------------------------------------------------------------------------
  // A subscribe button (Notifier.subscribe_button) asks for permission within the click, subscribes this
  // device with the server's key through the app's service worker (Pwa), and sends the subscription to its
  // on_subscribe handler; a refusal sends {error: "NotAllowedError"}.
  async function subscribePush(el) {
    const handler = el.getAttribute("data-rw-on-subscribe");
    let value;
    try {
      const { key } = JSON.parse(el.getAttribute("data-rw-push"));
      if (!("serviceWorker" in navigator) || !window.PushManager || !window.Notification) {
        throw Object.assign(new Error("no web push in this browser"), { name: "NotSupportedError" });
      }
      const permission = await window.Notification.requestPermission();
      if (permission !== "granted") throw Object.assign(new Error(permission), { name: "NotAllowedError" });
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: fromB64(key) });
      value = subscription.toJSON();
    } catch (err) {
      value = { error: (err && err.name) || "Error", message: String((err && err.message) || err) };
    }
    if (handler && el.isConnected) {
      queue.push({ handler, name: "subscribe", el, payload: { value }, snapshot: null });
      pump();
    }
  }

  document.addEventListener("click", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const key = target ? target.closest("[data-rw-passkey]") : null;
    if (key && !key.disabled) { e.preventDefault(); passkey(key); return; }
    const push = target ? target.closest("[data-rw-push]") : null;
    if (push && !push.disabled) { e.preventDefault(); subscribePush(push); }
  });

  // ---- file uploads --------------------------------------------------------------------------
  // A FileInput's files go one at a time through the event queue, so the page's events stay in order and each
  // file's handler runs on the page as the browser shows it. The checks here only spare a file the server would
  // refuse; the server makes them again. The three tables are rational.filetypes' own (a test compares them).
  const ACTIVE_TYPES = ["text/html", "application/xhtml+xml", "image/svg+xml"];  // never taken by a wildcard
  const TYPE_ALIASES = {
    "image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg", "image/x-icon": "image/vnd.microsoft.icon",
    "audio/x-wav": "audio/wav", "audio/wave": "audio/wav", "audio/vnd.wave": "audio/wav", "audio/mp3": "audio/mpeg",
    "audio/x-flac": "audio/flac", "audio/x-m4a": "audio/mp4", "application/x-gzip": "application/gzip",
    "application/x-zip-compressed": "application/zip", "application/x-zip": "application/zip",
    "application/x-rar-compressed": "application/vnd.rar", "application/csv": "text/csv",
    "application/x-csv": "text/csv", "text/x-csv": "text/csv", "text/comma-separated-values": "text/csv",
    "text/x-markdown": "text/markdown", "text/xml": "application/xml", "text/rtf": "application/rtf",
    "application/javascript": "text/javascript", "application/x-yaml": "application/yaml",
    "text/yaml": "application/yaml",
  };
  // What browsers declare for files of another type: a CSV, on Windows, as an Excel file.
  const MISREPORTED = {
    "text/csv": ["application/vnd.ms-excel", "text/plain"], "text/tab-separated-values": ["text/plain"],
    "text/markdown": ["text/plain"],
  };

  document.addEventListener("change", (e) => {
    const input = e.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "file" || !input.hasAttribute("data-rw-on-upload")) return;
    const list = document.getElementById(`${input.id}-files`);
    for (const row of list ? Array.from(list.children) : []) {
      if (row.dataset.rwStatus === "done" || row.dataset.rwStatus === "error") row.remove();
    }
    flushPendingInputs();  // what was typed before the file was chosen reaches the server first
    for (const file of Array.from(input.files || [])) {
      const item = { name: "upload", el: input, file, row: fileRow(list, file), payload: null, snapshot: null };
      const refusal = refuseFile(input, list, file);
      uploadStatus(item, refusal ? "error" : "queued", refusal);
      if (!refusal) queue.push(item);
    }
    pump();
  });

  // Why the server would refuse this file, as {code, message}; null if it would not.
  function refuseFile(input, list, file) {
    let rule = {};
    try { rule = JSON.parse(input.getAttribute("data-rw-upload")) || {}; } catch { /* the server's rule still applies */ }
    const most = M.upload_max || Infinity;
    const cap = rule.max > 0 ? Math.min(rule.max, most) : most;
    if (file.size > cap) {
      return { code: "too_large", message: fill(list?.getAttribute("data-rw-too-large") || "", { size: sizeText(cap) }) };
    }
    const type = TYPE_ALIASES[file.type.toLowerCase()] || file.type.toLowerCase();
    if (type && !typeAccepted(type, Array.isArray(rule.accept) ? rule.accept : [])) {
      return { code: "unsupported_type", message: fill(list?.getAttribute("data-rw-wrong-type") || "", { type }) };
    }
    return null;  // a file of no known type is the server's to judge, by its first bytes
  }

  function typeAccepted(type, accept) {
    if (!accept.length || accept.includes(type) || type === "application/octet-stream") return true;
    if (!ACTIVE_TYPES.includes(type) && accept.includes(`${type.split("/")[0]}/*`)) return true;
    return accept.some((pattern) => (MISREPORTED[pattern] || []).includes(type));
  }

  function sizeText(count) {
    for (const [unit, step] of [["GiB", 2 ** 30], ["MiB", 2 ** 20], ["KiB", 2 ** 10]]) {
      if (count >= step) return `${(count / step).toFixed(1).replace(/\.0$/, "")} ${unit}`;
    }
    return `${count} bytes`;
  }

  // A line under the input: the file's name, a progress bar, and room for the reason it was refused.
  function fileRow(list, file) {
    if (!list) return null;
    const row = document.createElement("li");
    const name = document.createElement("span");
    const bar = document.createElement("progress");
    const note = document.createElement("span");
    name.textContent = file.name;
    bar.max = 1;
    bar.value = 0;
    bar.setAttribute("aria-label", file.name);
    row.append(name, " ", bar, " ", note);
    list.append(row);
    return row;
  }

  // Where a file is (queued, uploading, done or error), on its line and as an rw:upload event on its input.
  function uploadStatus(item, status, error = null, loaded = status === "done" ? item.file.size : 0) {
    const { file, row } = item;
    if (row) {
      row.dataset.rwStatus = status;
      const bar = row.querySelector("progress");
      if (bar && status === "error") bar.remove();
      else if (bar) bar.value = file.size ? Math.min(1, loaded / file.size) : Number(status === "done");
      // A handler's FieldError says what is wrong with the file in its details; other errors in their message.
      if (error) row.lastElementChild.textContent = error.details?.length ? error.details.map((d) => d.message).join(" ") : error.message;
    }
    emit(item.el, "rw:upload", { name: file.name, size: file.size, type: file.type, status, loaded, error });
  }

  // ---- server push -------------------------------------------------------------------------
  function openStream() {
    if (source || !M.stream || typeof EventSource === "undefined") return;
    if (M.ws && typeof WebSocket !== "undefined" && openSocket()) return;
    openSse();
  }

  function onPush(raw) {
    let data;
    try { data = JSON.parse(raw); } catch { return; }
    // After a reconnect, a seq ahead of ours means batches were missed: resync with a reload.
    if (typeof data.hello === "number") { if (data.hello > lastSeq) location.reload(); return; }
    if (busy) held.push(data); else apply(data);
  }

  function openSocket() {
    let ws;
    try {
      ws = new WebSocket(new URL(`${M.ws}?page=${encodeURIComponent(M.page)}`, location.href).href.replace(/^http/, "ws"));
    } catch { return false; }
    let opened = false;
    source = ws;
    ws.onopen = () => { opened = true; retryMs = 0; };
    ws.onmessage = (m) => onPush(m.data);
    ws.onclose = () => {
      if (source !== ws) return;
      source = null;
      if (opened) reopen(); else { M.ws = null; openStream(); }
    };
    return true;
  }

  function openSse() {
    source = new EventSource(`${M.stream}?page=${encodeURIComponent(M.page)}`);
    source.onopen = () => { retryMs = 0; };
    source.onmessage = (m) => onPush(m.data);
    source.onerror = () => {  // the browser retries a lost connection by itself, but not after an error status
      if (source && source.readyState === EventSource.CLOSED) { source = null; reopen(); }
    };
  }

  // After a deploy, a proxy's 502 or a rate limit: later each time, and not every open page in the same second.
  function reopen() {
    retryMs = Math.min(2 * (retryMs || 500), 30000);
    const mine = epoch;
    setTimeout(() => { if (mine === epoch && !source) openStream(); }, retryMs * (0.5 + Math.random() / 2));
  }

  // Scripts a response or a new page needs (client component modules), in order, each once.
  function load(srcs) {
    const added = [];
    for (const src of srcs || []) {
      if (Array.from(document.scripts).some((s) => s.getAttribute("src") === src)) continue;
      const script = document.createElement("script");
      script.src = src;
      script.async = false;
      script.setAttribute("data-rw-load", "");
      added.push(new Promise((resolve) => { script.onload = script.onerror = () => resolve(script); }));
      document.head.appendChild(script);
    }
    if (added.length) Promise.all(added).then(checkScripts);
  }

  // The name of a component's script is a digest of its content, and a deploy may delete the old ones. A page that a
  // browser or a CDN kept from before asks for them in vain; its new HTML names scripts that exist, so load that.
  async function checkScripts(scripts) {
    const missing = scripts.filter((s) => s.src.includes("/_rational/c/") && !s.__rwRan);  // islands.js marks those that ran
    if (!missing.length) return;
    const answers = await Promise.all(missing.map((s) => fetch(s.src, { cache: "reload" }).then((r) => r.status, () => 0)));
    const reachable = answers.every((status) => status && status < 500);  // else a reload could lose the page too
    if (reachable && firstReload(missing.map((s) => s.src))) { location.reload(); return; }
    const dead = Array.from(document.querySelectorAll("rw-island")).filter((el) => !el.__rw);
    const names = Array.from(new Set(dead.map((el) => el.getAttribute("data-rw-island"))));
    const files = missing.map((s, i) => `${s.src} (${answers[i] || "no answer"})`).join(", ");
    const message = `Client components that do not work: ${names.join(", ") || "none shown yet"}. Their scripts did not run: ${files}`;
    console.error("[rational]", message);
    for (const script of missing) script.remove();  // the next page that needs it asks again
    emit(document, "rw:error", { code: "script_missing", message });
  }

  // Once for each script, and ten times at most: a page whose HTML stays old must not reload forever.
  function firstReload(srcs) {
    try {
      const tried = JSON.parse(sessionStorage.getItem(RELOADED_KEY) || "[]");
      if (tried.length >= 10 || srcs.some((src) => tried.includes(src))) return false;
      sessionStorage.setItem(RELOADED_KEY, JSON.stringify(tried.concat(srcs)));
      return true;
    } catch { return false; }  // storage off: nothing would remember it
  }

  // Moving an element (a reordered row) takes the focus off it: give it back if it is still in the page.
  function keepingFocus(change) {
    const focused = document.activeElement;
    const result = change();
    const lost = !document.activeElement || document.activeElement === document.body;
    if (lost && focused && focused !== document.body && focused.isConnected) focused.focus({ preventScroll: true });
    return result;
  }

  // False if the page is not what the server diffed against: only a reload helps.
  function applyPatches(patches) {
    for (const p of patches) {
      const el = document.querySelector(`[data-rw-c="${CSS.escape(p.id)}"]`);
      if (!el) continue;
      if (p.op === "edit") { if (!applyEdits(el, p.edits)) return false; continue; }
      if (p.op !== "morph") continue;
      const tpl = document.createElement("template");
      tpl.innerHTML = p.html;
      const next = tpl.content.firstElementChild;
      if (next) morph(el, next);
    }
    return true;
  }

  // cause: the event whose response this is (for the devtools), and item its place in the queue; neither for a
  // batch the server pushed.
  function apply(data, cause, item) {
    if (typeof data.seq === "number" && data.seq > lastSeq) lastSeq = data.seq;
    load(data.load);
    if (typeof data.rev === "number") rev = data.rev;
    if (data.csrf) M.csrf = data.csrf;
    if (data.css_reset) dropCss();  // data.css is then every rule the page uses, and its patch is the whole page
    if (data.css && data.css.length) insertCss(data.css);
    if (notice?.closest("dialog")) dropNotice();  // in a component: patches expect only what the server sent
    answered = item || null;
    const fits = keepingFocus(() => applyPatches(data.patches || []));
    answered = null;
    if (!fits) { location.reload(); return; }
    for (const a of data.actions || []) {
      if (a.op === "navigate") {
        if (isSameOrigin(a.url)) go(a.url.startsWith("/") ? (M.base || "") + a.url : a.url);
        else if (/^https?:\/\//i.test(a.url)) location.assign(a.url);  // e.g. a payment provider
      }
      else if (a.op === "reload") location.reload();
      else if (a.op === "query") {  // State(query=...): keep the URL in step, without a history entry
        const url = new URL(location.href);
        if (a.value === null) url.searchParams.delete(a.name);
        else url.searchParams.set(a.name, a.value);
        history.replaceState(history.state, "", url);
        here = location.pathname + location.search;
      }
      else if (a.op === "stream") { M.stream = M.stream || M.endpoint.replace(/event$/, "stream"); openStream(); }
      else if (a.op === "js") runOps(a.ops, document.body);
    }
    emit(document, "rw:updated", { rev });
    if (window.rational._trace) window.rational._trace(data, cause || null);  // the devtools, in --dev
  }

  function dropCss() {
    const sheet = document.querySelector(STYLES).sheet;
    while (sheet.cssRules.length) sheet.deleteRule(sheet.cssRules.length - 1);
  }

  function insertCss(rules) {
    const sheet = document.querySelector(STYLES).sheet;
    for (const rule of rules) {
      try { sheet.insertRule(rule, sheet.cssRules.length); } catch { if (M.debug) console.warn("[rational] bad rule", rule); }
    }
  }

  function isSameOrigin(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch { return false; }
  }

  // ---- errors ------------------------------------------------------------------------------
  // Under the fields it is about; else, unless it is ``shown`` elsewhere or the page has its own way, in a notice.
  function showError(error, el, shown = false) {
    const form = el && el.closest("form, [data-rw-field]");  // a control outside a form has its own wrapper
    if (error.code === "validation_error" && form) {
      clearErrors(form);
      let first = null;
      for (const d of error.details || []) {
        const name = String(d.field).split(".")[0];
        let field = form.querySelector(`[name="${CSS.escape(name)}"]`);
        if (field && field.type === "hidden") field = field.closest("[data-rw-combobox]")?.querySelector("[role=combobox]") ?? null;
        const slot = form.querySelector(`[data-rw-error-for="${CSS.escape(name)}"]`);
        if (field) { field.setAttribute("aria-invalid", "true"); first = first || field; }
        if (slot) { slot.textContent = d.message; slot.hidden = false; shown = true; }
      }
      if (first) first.focus();
    }
    const handled = !emit(el || document, "rw:error", error);
    if (!handled && !shown && !error.debug) notify(error.message, el);  // with debug, dev.js shows the traceback
    if (M.debug && error.code !== "validation_error") console.warn("[rational]", error.code, error.message);
  }

  function clearErrors(form) {
    for (const f of form.querySelectorAll("[aria-invalid=true]")) f.removeAttribute("aria-invalid");
    for (const s of form.querySelectorAll("[data-rw-error-for]")) { s.textContent = ""; s.hidden = true; }
  }

  /** False when a listener called preventDefault(). */
  function emit(target, type, detail) {
    return target.dispatchEvent(new CustomEvent(type, { bubbles: true, cancelable: true, detail }));
  }

  // ---- notices ---------------------------------------------------------------------------
  // One line at the bottom of the window about what the visitor just did, when it failed and nothing else on the
  // page says so. It leaves after a while, on a click, or when the next event succeeds.
  const NOTICE_MS = 10000;
  let notice = null;
  let noticeTimer = 0;

  function notify(message, near) {
    dropNotice();
    notice = document.createElement("div");
    notice.setAttribute("role", "alert");
    notice.setAttribute("data-rw-notice", "");
    notice.style.cssText = "position:fixed;bottom:1rem;left:50%;transform:translateX(-50%);z-index:1000;" +
      "box-sizing:border-box;width:max-content;max-width:min(32rem,calc(100vw - 2rem));padding:.75rem 1rem;cursor:pointer;" +
      "border:1px solid var(--rw-color-border,GrayText);border-left:4px solid var(--rw-color-danger,#c62828);border-radius:8px;" +
      "background:var(--rw-color-surface,Canvas);color:var(--rw-color-on-surface,CanvasText);box-shadow:0 8px 24px rgb(0 0 0/.2)";
    notice.textContent = message;
    notice.addEventListener("click", (e) => { e.stopPropagation(); dropNotice(); });
    // Behind an open dialog it would be covered, and screen readers would not announce it.
    const dialog = near && near.isConnected ? near.closest("dialog[open]") : null;
    (dialog || document.body).append(notice);
    noticeTimer = setTimeout(dropNotice, NOTICE_MS);
  }

  function dropNotice() {
    clearTimeout(noticeTimer);
    notice?.remove();
    notice = null;
  }

  // ---- fine-grained edits ----------------------------------------------------------------
  // Each edit is [kind, path, tag, arg]; a tag mismatch means the DOM drifted from what the server
  // diffed against (an extension, a browser-inserted tbody...), so the caller falls back to a reload.
  function applyEdits(root, edits) {
    for (const [kind, path, tag, arg] of edits) {
      let el = root;
      for (const i of path) el = el && el.children[i];
      if (!el || el.localName !== tag) return false;
      if (el.hasAttribute("data-rw-ignore")) continue;
      if (kind === "a") {
        const before = served(el);
        for (const name of Object.keys(arg)) {
          if (name === "value" && document.activeElement === el) continue;
          if (name === "open") delete el.__rwOpen;
          if (arg[name] === null) el.removeAttribute(name); else el.setAttribute(name, arg[name]);
        }
        if (el instanceof HTMLInputElement) {
          const value = "value" in arg ? arg.value ?? "" : before.value;
          syncInput(el, before, { value, checked: el.hasAttribute("checked") });
        } else if (el instanceof HTMLOptionElement && el.parentElement instanceof HTMLSelectElement) {
          const select = el.parentElement;
          if (select.multiple) {
            if (arg.selected !== undefined) el.selected = el.hasAttribute("selected");
          } else if (arg.selected !== undefined && el.hasAttribute("selected")) {
            select.value = el.value;
          }
        }
      } else if (kind === "t") {
        if (el instanceof HTMLTextAreaElement) { syncInput(el, served(el), { value: arg }); }
        else el.textContent = arg;
      } else if (kind === "h") {
        const tpl = document.createElement("template");
        tpl.innerHTML = arg;
        const next = tpl.content.firstElementChild;
        if (!next) return false;
        morph(el, next);
      }
    }
    return true;
  }

  // ---- morphing --------------------------------------------------------------------------
  function keyOf(n) {
    if (n.nodeType !== 1) return null;
    // An island's server id is unknown to a parent island that re-renders it, so it is not its identity.
    const component = n.localName === "rw-island" ? null : n.getAttribute("data-rw-c");
    return n.getAttribute("data-rw-key") ?? component ?? (n.id || null);
  }

  function same(a, b) {
    if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName || keyOf(a) !== keyOf(b)) return false;
    // A client component of another kind in the same place is a new component, not new props for the old one.
    return a.localName !== "rw-island" || a.getAttribute("data-rw-island") === b.getAttribute("data-rw-island");
  }

  function morph(from, to) {
    if (!same(from, to)) { from.replaceWith(to); return; }
    if (from.nodeType !== 1) {
      if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
      return;
    }
    if (from.hasAttribute("data-rw-ignore")) return;
    if (from.localName === "rw-island") { islandMorph(from, to); return; }  // its DOM belongs to the browser
    if (from.localName === "rw-slot" && to.__rwKeep) return;  // server-rendered children stay as they are
    const before = served(from);
    syncAttributes(from, to);
    if (from instanceof HTMLTextAreaElement) { syncInput(from, before, { value: to.defaultValue }); return; }
    // An element a client component reaches through a Ref, with no children in render(): what its code
    // (or a library it handed the element to) puts inside is the code's.
    if (to.hasAttribute("data-rw-ref") && !to.hasChildNodes()) return;
    morphChildren(from, to);
    if (from instanceof HTMLInputElement) {
      syncInput(from, before, { value: to.getAttribute("value") ?? "", checked: to.hasAttribute("checked") });
    } else if (from instanceof HTMLSelectElement) {
      syncSelect(from, before, chosen(to));
    }
  }

  function islandMorph(from, to) {
    if (window.rational._islandMorph) { window.rational._islandMorph(from, to); return; }
    const props = to.getAttribute("data-rw-props");  // islands.js not loaded yet: keep the newest props
    if (props !== null) from.setAttribute("data-rw-props", props);
  }

  function syncAttributes(from, to) {
    const focused = document.activeElement === from;
    // An element reached through a Ref keeps the attributes its code added: only those render() set are
    // removed when render() stops setting them (all of them, the first time: no code has run yet).
    const ref = to.hasAttribute("data-rw-ref");
    const managed = ref ? from.__rwAttrs : undefined;
    const keepOpen = keepsOpen(from, to);
    for (const { name } of Array.from(from.attributes)) {
      if (name === "open" && keepOpen) continue;
      if (to.hasAttribute(name) || (focused && name === "value") || (managed && !managed.has(name))) continue;
      from.removeAttribute(name);
    }
    for (const { name, value } of Array.from(to.attributes)) {
      if ((focused && name === "value") || (name === "open" && keepOpen)) continue;
      if (from.getAttribute(name) !== value) from.setAttribute(name, value);
    }
    if (ref) from.__rwAttrs = new Set(Array.from(to.attributes, (a) => a.name));
  }

  // Whether an element opened or closed in the browser stays so. A modal does: showModal() set its attribute, and
  // without it the dialog would be invisible and still block the page. A <details> does until the server's own
  // value changes; that value is noted when the visitor first uses it.
  document.addEventListener("click", (e) => {
    const details = e.target instanceof Element ? e.target.closest("summary")?.parentElement : null;
    if (details?.localName === "details" && details.__rwOpen === undefined) details.__rwOpen = details.open;
  }, true);

  function keepsOpen(from, to) {
    if (from.localName === "dialog") return from.matches(":modal");
    if (from.localName !== "details" || from.__rwOpen === undefined) return false;
    if (from.__rwOpen === to.hasAttribute("open")) return true;
    delete from.__rwOpen;
    return false;
  }

  // What a visitor typed, ticked or chose is theirs until the server has another value for the field than the one
  // it sent before, or answers the field's own event: a message pushed to the page must not empty a half-filled
  // form. The value sent before is in the attributes, which typing does not change; a value that was held back
  // while the visitor was in the field is in __rwValue (null once the field shows something else).
  function served(el) {
    if (el instanceof HTMLSelectElement) {
      return { field: fieldOf(el), value: chosen(el), live: Array.from(el.selectedOptions, (o) => o.value) };
    }
    if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) return null;
    const value = el.__rwValue !== undefined ? el.__rwValue : el.defaultValue;
    return { field: fieldOf(el), value, checked: el.defaultChecked };
  }

  const isTick = (el) => el.type === "checkbox" || el.type === "radio";

  // Which field of the form an element is. A box is told from the others of its group by its value.
  function fieldOf(el) {
    return [el.type, el.id, el.name, isTick(el) ? el.defaultValue : ""].join("\n");
  }

  function chosen(select) {
    return Array.from(select.options).filter((o) => o.hasAttribute("selected")).map((o) => o.value);
  }

  function takesServerValue(el, before) {
    if (answered && (answered.el === el || (answered.name === "submit" && answered.el.contains(el)))) return true;
    return before.field !== fieldOf(el) || (shifted && !isOnlyOne(el));
  }

  // With rows added to or removed from a list without keys, the third row's box may now be another record's: only
  // a field that is the only one of its name is surely still the same.
  function isOnlyOne(el) {
    if (el.id) return true;
    const value = isTick(el) ? `[value="${CSS.escape(el.defaultValue)}"]` : "";
    return Boolean(el.name) && document.querySelectorAll(`[name="${CSS.escape(el.name)}"]${value}`).length === 1;
  }

  function syncInput(el, before, now) {
    if (el.type === "file") return;  // the chosen files are the browser's: the server never has them
    const takes = takesServerValue(el, before);
    if (isTick(el)) {
      if (takes || before.checked !== now.checked) el.checked = now.checked;
      return;
    }
    if (!takes && before.value === now.value) return;
    if (document.activeElement === el) {
      el.__rwValue = el.value === now.value ? now.value : null;
      return;
    }
    delete el.__rwValue;
    el.defaultValue = now.value;
    if (el.value !== now.value) el.value = now.value;
  }

  // The options may have changed around the choice, so it is made again either way, by value.
  function syncSelect(select, before, now) {
    const has = (value) => Array.from(select.options).some((o) => o.value === value);
    const kept = !takesServerValue(select, before) && before.value.join("\n") === now.join("\n")
      && (select.multiple || before.live.length > 0) && before.live.every(has);
    const wanted = kept ? before.live : now;
    if (select.multiple) for (const o of select.options) o.selected = wanted.includes(o.value);
    else if (wanted.length && select.value !== wanted[0]) select.value = wanted[0];
  }

  // How many children without a key there are of each tag: another number means that they may have moved up or down.
  function unkeyed(nodes) {
    const counts = {};
    for (const n of nodes) if (n.nodeType === 1 && keyOf(n) === null) counts[n.localName] = (counts[n.localName] || 0) + 1;
    return counts;
  }

  function morphChildren(parent, next) {
    const oldNodes = Array.from(parent.childNodes);
    const keyed = new Map();
    for (const n of oldNodes) { const k = keyOf(n); if (k !== null) keyed.set(k, n); }
    const used = new Set();
    const was = unkeyed(oldNodes), will = unkeyed(next.childNodes);
    let cursor = 0;
    const placed = Array.from(next.childNodes, (n) => {
      const k = keyOf(n);
      let match = null;
      if (k !== null) {
        const c = keyed.get(k);
        if (c && !used.has(c) && same(c, n)) match = c;
      } else {
        while (cursor < oldNodes.length && (used.has(oldNodes[cursor]) || keyOf(oldNodes[cursor]) !== null)) cursor++;
        const c = oldNodes[cursor];
        if (c && same(c, n)) { match = c; cursor++; }
      }
      if (!match) return n;
      used.add(match);
      const outer = shifted;
      shifted = k === null && (outer || was[n.localName] !== will[n.localName]);
      morph(match, n);
      shifted = outer;
      return match;
    });
    // What is gone leaves first, so that the rows after a deleted one stay where they are: moving an element
    // blurs it and resets what is scrolled inside it.
    for (const n of oldNodes) if (!used.has(n) && n.parentNode === parent) parent.removeChild(n);
    let at = parent.firstChild;
    for (const node of placed) {
      if (node === at) at = at.nextSibling; else parent.insertBefore(node, at);
    }
  }

  // ---- declarative client operations -----------------------------------------------------
  function targets(el, sel) {
    if (sel === null || sel === undefined) return [el];
    if (sel.startsWith("closest:")) { const t = el.closest(sel.slice(8)); return t ? [t] : []; }
    return Array.from(document.querySelectorAll(sel));
  }

  // js.set_attr() refuses these on the server. Markup that a page inserts (unsafe_html) can hold an operation too.
  function setAttr(el, name, value) {
    if (/^on|^srcdoc$/i.test(name) || /^\s*(javascript|vbscript|data):/i.test(value)) return;
    el.setAttribute(name, value);
  }

  function setTheme(mode) {
    const root = document.documentElement;
    if (mode === "light" || mode === "dark") root.setAttribute("data-theme", mode);
    else root.removeAttribute("data-theme");
    document.cookie = `rw_theme=${mode === "system" ? "" : mode}; path=/; max-age=31536000; samesite=lax`;
  }

  const OPS = {
    toggle_class: (el, sel, cls) => targets(el, sel).forEach((t) => t.classList.toggle(cls)),
    add_class: (el, sel, cls) => targets(el, sel).forEach((t) => t.classList.add(cls)),
    remove_class: (el, sel, cls) => targets(el, sel).forEach((t) => t.classList.remove(cls)),
    set_attr: (el, sel, name, value) => targets(el, sel).forEach((t) => setAttr(t, name, value)),
    toggle_attr: (el, sel, name, on, off) => targets(el, sel).forEach((t) => setAttr(t, name, t.getAttribute(name) === on ? off : on)),
    focus: (el, sel) => { const t = targets(el, sel)[0]; if (t) t.focus(); },
    confirm: (_el, _sel, message) => window.confirm(message),
    optimistic: (el, _sel, json) => {
      const comp = el.closest("[data-rw-c]");
      if (comp && !pendingSnapshot) pendingSnapshot = { id: comp.getAttribute("data-rw-c"), html: comp.outerHTML };
      runOps(JSON.parse(json), el);
    },
    set_theme: (_el, _sel, mode) => setTheme(mode),
    set_locale: (_el, _sel, tag) => {
      document.cookie = `rw_lang=${encodeURIComponent(tag)}; path=/; max-age=31536000; samesite=lax`;
      location.reload();
    },
    toggle_theme: () => {
      const root = document.documentElement;
      const current = root.getAttribute("data-theme") ||
        (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
      setTheme(current === "dark" ? "light" : "dark");
    },
    show: (el, sel) => targets(el, sel).forEach((t) => { t.hidden = false; }),
    hide: (el, sel) => targets(el, sel).forEach((t) => { t.hidden = true; }),
    toggle: (el, sel) => targets(el, sel).forEach((t) => { t.hidden = !t.hidden; }),
    remove: (el, sel) => targets(el, sel).forEach((t) => t.remove()),
    set_text: (el, sel, text) => targets(el, sel).forEach((t) => { t.textContent = text; }),
    set_value: (el, sel, value) => targets(el, sel).forEach((t) => {
      t.value = value;
      t.dispatchEvent(new Event("input", { bubbles: true }));  // let on_input handlers see the change
    }),
    copy: (el, sel, text) => {
      const t = targets(el, sel)[0];
      const value = text ?? (t ? (("value" in t && t.value) || t.textContent) : "");
      if (navigator.clipboard) navigator.clipboard.writeText(value).catch(() => {});
    },
    scroll_to: (el, sel) => { const t = targets(el, sel)[0]; if (t) t.scrollIntoView({ block: "center" }); },
    open_dialog: (el, sel) => { const t = targets(el, sel)[0]; if (t && typeof t.showModal === "function" && !t.open) t.showModal(); },
    close_dialog: (el, sel) => { const t = targets(el, sel)[0]; if (t && typeof t.close === "function") t.close(); },
  };

  function runOps(ops, el) {
    for (const [op, ...args] of ops) {
      const fn = OPS[op];
      if (!fn) { if (M.debug) console.warn("[rational] unknown op", op); continue; }
      if (fn(el, ...args) === false) return false;  // e.g. a declined confirm()
    }
    return true;
  }

  // ---- widget keyboard support (tabs, menus) ---------------------------------------------------
  // The focus follows an opened menu a moment later: VoiceOver first says that the button is expanded, and would
  // cut off the name of an item that has the focus by then.
  const MENU_FOCUS_MS = 250;
  let entering = null;  // the item that gets the focus next, and its timer

  function enterMenu() {
    clearTimeout(entering.timer);
    entering.item.focus();
    entering = null;
  }

  function closeMenus(except) {
    if (entering) clearTimeout(entering.timer);
    entering = null;
    document.querySelectorAll("[data-rw-menu]").forEach((menu) => {
      if (menu === except) return;
      const list = menu.querySelector("[role=menu]");
      if (list && !list.hidden) {
        list.hidden = true;
        menu.querySelector("[aria-haspopup=menu]")?.setAttribute("aria-expanded", "false");
      }
    });
  }

  function openMenu(menu, which) {
    closeMenus(menu);
    const list = menu.querySelector("[role=menu]");
    list.hidden = false;
    menu.querySelector("[aria-haspopup=menu]").setAttribute("aria-expanded", "true");
    const items = list.querySelectorAll("[role=menuitem]");
    if (items.length) entering = { item: items[which === "last" ? items.length - 1 : 0], timer: setTimeout(enterMenu, MENU_FOCUS_MS) };
  }

  document.addEventListener("click", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const menu = target ? target.closest("[data-rw-menu]") : null;
    if (menu && target.closest("[aria-haspopup=menu]")) {
      if (menu.querySelector("[role=menu]").hidden) openMenu(menu, "first"); else closeMenus();
    } else {
      closeMenus();  // an item was chosen, or the click was elsewhere
    }
  });

  document.addEventListener("keydown", (e) => {
    let target = e.target instanceof Element ? e.target : null;
    if (entering) {  // typed before the focus moved: the key is for the item
      enterMenu();
      target = document.activeElement;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); target.click(); return; }
    }
    if (!target) return;
    const tab = target.closest("[role=tab]");
    if (tab) {
      const tabs = Array.from(tab.closest("[role=tablist]").querySelectorAll("[role=tab]"));
      const i = tabs.indexOf(tab);
      const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      const to = tabs[(next + tabs.length) % tabs.length];
      to.focus();
      to.click();
      return;
    }
    const menu = target.closest("[data-rw-menu]");
    if (!menu) return;
    const trigger = menu.querySelector("[aria-haspopup=menu]");
    const items = Array.from(menu.querySelectorAll("[role=menuitem]"));
    if (e.key === "Escape") {
      if (!menu.querySelector("[role=menu]").hidden) { e.preventDefault(); closeMenus(); trigger.focus(); }
    } else if (target === trigger && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      openMenu(menu, e.key === "ArrowUp" ? "last" : "first");
    } else if (items.includes(target)) {
      const i = items.indexOf(target);
      const next = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: items.length - 1 }[e.key];
      if (next !== undefined) { e.preventDefault(); items[(next + items.length) % items.length].focus(); }
      else if (e.key === "Tab") closeMenus();
    }
  });

  // ---- combobox ------------------------------------------------------------------------------------
  // WAI-ARIA Authoring Practices: editable combobox with list autocomplete and a listbox popup. Focus stays
  // in the text box; aria-activedescendant names the highlighted option. A static list is filtered here; a
  // list from the server (data-rw-remote) arrives in a patch and is shown as it is.
  const fold = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();

  function cbParts(cb) {
    return {
      input: cb.querySelector("[role=combobox]"),
      hidden: cb.querySelector("input[type=hidden]"),
      list: cb.querySelector("[role=listbox]"),
      status: cb.querySelector("[role=status]"),
    };
  }

  const cbOptions = (cb) => Array.from(cb.querySelectorAll("[role=option]")).filter((o) => !o.hidden);

  function cbHighlight(cb, option) {
    const { input, list } = cbParts(cb);
    for (const o of list.querySelectorAll("[role=option]")) o.setAttribute("aria-selected", o === option ? "true" : "false");
    if (option) {
      input.setAttribute("aria-activedescendant", option.id);
      option.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  // Filter (a static list, once the user has typed), then show the list if it has options and `open`.
  function cbRefresh(cb, open) {
    const { input, list, status } = cbParts(cb);
    const query = cb.rwTyped && !cb.hasAttribute("data-rw-remote") ? fold(input.value) : "";
    for (const o of list.querySelectorAll("[role=option]")) o.hidden = query !== "" && !fold(o.textContent).includes(query);
    const count = cbOptions(cb).length;
    const shown = open && count > 0;
    cb.rwOpen = open;
    list.hidden = !shown;
    input.setAttribute("aria-expanded", shown ? "true" : "false");
    if (!shown) cbHighlight(cb, null);
    const more = cb.getAttribute("data-rw-more");
    status.textContent = !open ? "" : count === 0 ? say("no_results", "No results")
      : sayCount("results", count, "{count} results available", "{count} result available") +
        (more ? ". " + sayCount("more_results", Number(more), "Showing the first {count}; keep typing to narrow them") : "");
  }

  function cbChoose(cb, option) {
    const { input, hidden } = cbParts(cb);
    const value = option.getAttribute("data-value");
    cb.rwTyped = false;
    if (hidden) {
      input.value = option.textContent;
      hidden.setAttribute("data-label", option.textContent);
      if (hidden.value !== value) {
        hidden.value = value;
        hidden.dispatchEvent(new Event("change", { bubbles: true }));
      }
    } else {
      input.value = value;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    cbRefresh(cb, false);
  }

  // The box lost focus: a strict combobox ends on a chosen option, or on none.
  function cbLeave(cb) {
    const { input, hidden, list } = cbParts(cb);
    cbRefresh(cb, false);
    cb.rwTyped = false;
    if (!hidden) return;
    const text = input.value.trim();
    if (text === "") {
      input.value = "";
      if (hidden.value !== "") { hidden.value = ""; hidden.setAttribute("data-label", ""); hidden.dispatchEvent(new Event("change", { bubbles: true })); }
      return;
    }
    const match = Array.from(list.querySelectorAll("[role=option]")).find((o) => fold(o.textContent) === fold(text));
    if (match) cbChoose(cb, match); else input.value = hidden.getAttribute("data-label") ?? "";
  }

  function cbKey(e, cb) {
    const { list } = cbParts(cb);
    const options = cbOptions(cb);
    const at = options.findIndex((o) => o.getAttribute("aria-selected") === "true");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const wasOpen = !list.hidden;
      if (!wasOpen) cbRefresh(cb, true);
      if (e.altKey && e.key === "ArrowDown") return;  // Alt+Down only opens
      const now = cbOptions(cb);
      if (!now.length) return;
      const step = e.key === "ArrowDown" ? 1 : -1;
      const next = !wasOpen ? (step === 1 ? 0 : now.length - 1) : (at < 0 ? (step === 1 ? 0 : now.length - 1) : (at + step + now.length) % now.length);
      cbHighlight(cb, now[next]);
    } else if (e.key === "Enter" && !list.hidden && at >= 0) {
      e.preventDefault();  // choosing is not submitting the form
      cbChoose(cb, options[at]);
    } else if (e.key === "Escape" && !list.hidden) {
      e.preventDefault();  // closes the list, not the dialog around it
      cbRefresh(cb, false);
    } else if (e.key === "Tab") {
      cbRefresh(cb, false);
    }
  }

  const comboboxOf = (el) => (el instanceof Element ? el.closest("[data-rw-combobox]") : null);

  document.addEventListener("input", (e) => {
    const cb = e.target instanceof Element && e.target.matches("[role=combobox]") ? comboboxOf(e.target) : null;
    if (cb) { cb.rwTyped = true; cbRefresh(cb, true); }
  });
  document.addEventListener("keydown", (e) => {
    const cb = e.target instanceof Element && e.target.matches("[role=combobox]") ? comboboxOf(e.target) : null;
    if (cb && !e.isComposing) cbKey(e, cb);
  });
  document.addEventListener("mousedown", (e) => {
    if (e.target instanceof Element && e.target.closest("[role=listbox]") && comboboxOf(e.target)) e.preventDefault();  // keep focus in the box
  });
  document.addEventListener("click", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const cb = comboboxOf(target);
    if (!cb) return;
    const option = target.closest("[role=option]");
    if (option) cbChoose(cb, option);
    else if (target.matches("[role=combobox]") && cbParts(cb).list.hidden) cbRefresh(cb, true);
  });
  document.addEventListener("focusout", (e) => {
    const cb = comboboxOf(e.target);
    if (cb && !(e.relatedTarget instanceof Element && cb.contains(e.relatedTarget))) cbLeave(cb);
  });
  // A patch puts the server's attributes back: show again what the user had open.
  document.addEventListener("rw:updated", () => {
    const cb = comboboxOf(document.activeElement);
    if (cb) cbRefresh(cb, Boolean(cb.rwOpen));
  });

  // ---- client-side navigation (App(client_nav=True)) ---------------------------------------
  function go(url) {
    if (M.nav) navigate(url, true); else location.assign(url);
  }

  document.addEventListener("click", (e) => {
    if (!M.nav || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target instanceof Element ? e.target.closest("a[href]") : null;
    if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download") || a.hasAttribute("data-rw-reload")) return;
    if (a.getAttribute("rel")?.split(/\s+/).includes("external")) return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin || !/^https?:$/.test(url.protocol)) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;  // in-page anchor
    e.preventDefault();
    navigate(url.href, true);
  });

  window.addEventListener("popstate", () => {
    if (!M.nav || location.pathname + location.search === here) return;  // hash-only changes stay in place
    navigate(location.href, false);
  });

  async function navigate(url, push) {
    if (navAbort) navAbort.abort();
    const abort = navAbort = new AbortController();
    emit(document, "rw:navigating", { url });
    document.documentElement.setAttribute("aria-busy", "true");
    try {
      // same-origin: a link of ours that redirects to another site fails here, and is then loaded as a normal page.
      const res = await fetch(url, { mode: "same-origin", credentials: "same-origin", headers: { Accept: "text/html" }, signal: abort.signal });
      if (!(res.headers.get("Content-Type") || "").includes("text/html")) throw new Error("not a page");
      const doc = new DOMParser().parseFromString(await res.text(), "text/html");
      if (abort.signal.aborted) return;
      const apply = () => swap(doc, res.url || url, push);
      if (M.transitions && document.startViewTransition) document.startViewTransition(apply); else apply();
    } catch (err) {
      if (abort.signal.aborted) return;
      if (M.debug) console.warn("[rational] client navigation failed, loading normally:", err);
      location.assign(url);  // anything unexpected falls back to a normal page load
    } finally {
      if (navAbort === abort) { navAbort = null; document.documentElement.removeAttribute("aria-busy"); }
    }
  }

  function anchorOf(url) {
    const hash = new URL(url).hash.slice(1);
    try { return decodeURIComponent(hash); } catch { return hash; }  // "#100%" is no escape
  }

  function swap(doc, url, push) {
    const nextManifest = doc.querySelector(MANIFEST);
    if (!nextManifest) { location.assign(url); return; }  // a page without the runtime
    const next = JSON.parse(nextManifest.textContent);
    if (next.full) { location.assign(url); return; }  // its scripts need a real page load
    epoch++;
    if (source) { source.close(); source = null; }
    queue.length = 0;
    held.length = 0;
    for (const t of timers.values()) clearTimeout(t);
    timers.clear();
    for (const st of streams) clearTimeout(st.timer);
    streams.clear();
    M = next;
    rev = M.rev;
    lastSeq = M.seq || 0;
    busy = false;
    inFlight = null;
    retryMs = 0;
    document.documentElement.removeAttribute("data-rw-busy");
    if (push) history.pushState(null, "", url);
    here = location.pathname + location.search;
    document.title = doc.title;
    for (const name of ["lang", "dir"]) {
      const value = doc.documentElement.getAttribute(name);
      if (value === null) document.documentElement.removeAttribute(name); else document.documentElement.setAttribute(name, value);
    }
    const description = doc.querySelector('meta[name="description"]');
    const current = document.querySelector('meta[name="description"]');
    if (description && current) current.setAttribute("content", description.getAttribute("content") || "");
    else if (description) document.head.appendChild(document.importNode(description, true));
    else if (current) current.remove();
    document.querySelector(STYLES).textContent = doc.querySelector(STYLES).textContent;
    const keep = document.querySelector(MANIFEST);
    for (const n of Array.from(document.body.childNodes)) if (n !== keep && n.nodeName !== "SCRIPT") n.remove();
    keep.textContent = nextManifest.textContent;
    for (const n of Array.from(doc.body.childNodes)) {
      if (n.nodeName === "SCRIPT") continue;
      document.body.insertBefore(document.importNode(n, true), keep);
    }
    load(Array.from(doc.querySelectorAll("script[data-rw-load]"), (s) => s.getAttribute("src")));
    openStream();
    const anchor = document.getElementById(anchorOf(url));
    if (anchor) anchor.scrollIntoView(); else window.scrollTo(0, 0);
    const heading = document.querySelector("main, h1");
    if (heading) { if (!heading.hasAttribute("tabindex")) heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: true }); }
    announce(document.title, 500);  // the focus says only "main"; VoiceOver in Safari drops what comes sooner after it
    emit(document, "rw:navigated", { url });
  }

  // Arguments as FastAPI reads them from a query string: a list repeats its name, and null is left out.
  function queryOf(args) {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(args)) {
      for (const one of Array.isArray(value) ? value : [value]) if (one !== null && one !== undefined) query.append(name, one);
    }
    return query;
  }

  // VoiceOver often says nothing when Safari has loaded a page, and cuts off what is announced. It does read what gets the
  // focus: here the title, above the page, so that Tab still begins at the top. An element that has the focus already is
  // read instead, and where the address names a place on the page, Tab must go on from there.
  if (navigator.vendor.startsWith("Apple")) {
    announce("");  // a region that is as new as its text is often not read out
    const region = document.getElementById("rw-announcer");
    region.tabIndex = -1;
    document.body.prepend(region);
    setTimeout(() => {
      if (document.activeElement !== document.body) return;
      if (location.hash) { announce(document.title); return; }
      region.textContent = document.title;
      region.focus({ preventScroll: true });
    }, 600);
  }

  // ---- public hook for custom scripts ------------------------------------------------------
  openStream();
  document.addEventListener("DOMContentLoaded", () => {  // every script of the page's HTML ran by then, or failed
    checkScripts(Array.from(document.querySelectorAll("script[data-rw-load]")));
  });
  window.rational = {
    version: PROTOCOL,
    // For islands.js (client components); not a public API.
    _morphChildren: (parent, next) => keepingFocus(() => morphChildren(parent, next)),
    _runOps: runOps,
    _go: (url) => { if (isSameOrigin(url)) go(url.startsWith("/") ? (M.base || "") + url : url); },
    get _debug() { return Boolean(M.debug); },
    get _page() { return M.page; },
    get _i18n() { return M.i18n || null; },  // the catalogs for self.t() in client components
    _trace: null,
    get _base() { return M.base || ""; },
    /** Call a @remote method: rational.call("todo", "add", {title: "x"}) -> POST /api/todo/add.
     *  Options: {verb: "GET"} for @remote(method="GET"), whose arguments travel as the query string;
     *  {path: "/api/custom"} for a @remote with a custom path. */
    async call(service, method, args, options) {
      const verb = ((options && options.verb) || "POST").toUpperCase();
      const bodyless = verb === "GET" || verb === "HEAD";
      let url = options && options.path
        ? (M.base || "") + options.path
        : `${M.api}/${encodeURIComponent(service)}/${encodeURIComponent(method)}`;
      if (bodyless && args) url += "?" + queryOf(args);
      const send = () => fetch(url, {
        method: verb,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-RW-CSRF": M.csrf || "" },
        body: bodyless ? undefined : JSON.stringify(args || {}),
      });
      let res = await send();
      let data = await res.json();
      if (res.status === 403 && data.error?.code === "csrf") {
        // A cached page holds no visitor's token: fetch it once, then retry (the call never ran).
        await refreshCsrf();
        res = await send();
        data = await res.json();
      }
      if (!res.ok) throw Object.assign(new Error(data.error?.message || res.statusText), { response: data });
      return data;
    },
  };
})();
