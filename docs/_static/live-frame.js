// Runs in the frame of a preview (docs/_ext/live.py), before the page is drawn: its theme, light or dark, its height.
(() => {
  "use strict";
  const root = document.documentElement;
  const follows = document.currentScript.dataset.follows.split(" ");
  const sheet = document.querySelector("link[rel=stylesheet]");

  // The storage event says when the docs around the frame, or another tab, choose something else.
  function dress() {
    if (follows.includes("theme")) sheet.href = `themes/${localStorage.getItem("live-theme") || "modern"}.css`;
    if (follows.includes("mode")) {
      const mode = localStorage.getItem("theme");  // where Furo, the theme of the docs, keeps light, dark or auto
      if (mode === "light" || mode === "dark") root.dataset.theme = mode;
      else delete root.dataset.theme;
    }
  }

  // The page around the frame asks for its height with a number, and hears it again when it changes.
  let number = null;
  function tellHeight() {
    if (number !== null) parent.postMessage({ preview: number, height: root.offsetHeight }, "*");
  }
  addEventListener("message", (e) => { number = e.data.preview; tellHeight(); });
  addEventListener("DOMContentLoaded", () => new ResizeObserver(tellHeight).observe(document.body));

  // Links and forms lead nowhere, and a chosen file stays with the reader: the runtime would send it to the docs' host.
  addEventListener("click", (e) => { if (e.target.closest("a")) e.preventDefault(); }, true);
  addEventListener("submit", (e) => e.preventDefault(), true);
  addEventListener("change", (e) => { if (e.target.type === "file") e.stopPropagation(); }, true);

  // A picture in the index names what to open in its address: #%23menu-button. What opens must not take the focus.
  addEventListener("load", () => {
    if (!location.hash) return;
    root.inert = true;
    document.querySelector(decodeURIComponent(location.hash.slice(1))).click();
  });

  addEventListener("storage", dress);
  dress();
})();
