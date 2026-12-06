// The service worker of an app with Pwa(app, ...): it makes the app installable and shows an offline page.
// The server puts `self.RW_PWA = {cache, offline, precache}` before this file. The URLs are relative to
// this file, so the app works under any root path.
//
// It caches only what it is told to: the offline page, its stylesheet and the app's `precache` files. Pages,
// events, streams and API calls always go to the network, so nothing personal is ever kept on the device.
"use strict";

const config = self.RW_PWA;
const PREFIX = "rational-";
const resolve = (path) => new URL(path, self.location).href;
const offlineUrl = resolve(config.offline);
const precached = new Set([offlineUrl, ...config.precache.map(resolve)]);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(PREFIX + config.cache)
      .then((cache) => cache.addAll([...precached]))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  // An older version's files go: their cache names carry another digest.
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names.filter((name) => name.startsWith(PREFIX) && name !== PREFIX + config.cache)
          .map((name) => caches.delete(name)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") {
    return;
  }
  if (request.mode === "navigate") {
    // The network first, always; the offline page only when the network cannot be reached at all.
    event.respondWith(fetch(request).catch(() => caches.match(offlineUrl)));
  } else if (precached.has(request.url)) {
    event.respondWith(caches.match(request.url).then((hit) => hit || fetch(request)));
  }
});
