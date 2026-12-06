// Registers the service worker of an app with Pwa(app, ...). Its URL is this script's data-sw attribute.
"use strict";

(() => {
  const script = document.currentScript;
  if (!("serviceWorker" in navigator) || !script) {
    return;
  }
  navigator.serviceWorker.register(script.dataset.sw).catch((error) => {
    console.warn("Rational: the service worker could not be registered", error);
  });
})();
