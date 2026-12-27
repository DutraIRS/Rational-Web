// The docs' side of the previews (docs/_ext/live.py): the theme menus, which all show one choice, and the frames' heights.
(() => {
  "use strict";
  const menus = document.querySelectorAll(".live select");
  const frames = document.querySelectorAll(".live iframe:not([height])");

  function show(theme) {
    for (const menu of menus) menu.value = theme;
  }

  for (const menu of menus) {
    menu.parentElement.hidden = false;
    menu.addEventListener("change", () => {
      localStorage.setItem("live-theme", menu.value);  // the frames hear of it: see live-frame.js
      show(menu.value);
    });
  }

  // A frame is known by its number: in WebKit, the source of its messages is not always its contentWindow.
  addEventListener("message", (e) => {
    const frame = frames[e.data.preview];
    if (frame) frame.style.height = `${e.data.height}px`;
  });
  frames.forEach((frame, preview) => {
    const ask = () => frame.contentWindow.postMessage({ preview }, "*");
    frame.addEventListener("load", ask);
    ask();  // it may have loaded before this script
  });

  const chosen = localStorage.getItem("live-theme");
  if (chosen) show(chosen);
})();
