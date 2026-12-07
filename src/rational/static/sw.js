// The service worker of an app with Pwa(app, ...): it makes the app installable, shows an offline page and
// shows web push notifications (rational.notifications).
// The server puts `self.RW_PWA = {cache, offline, precache, icon}` before this file. The URLs are relative to
// this file, so the app works under any root path.
//
// It caches only what it is told to: the offline page, its stylesheet and the app's `precache` files. Page loads,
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

// A push message from the server (rational.webpush): {title, body, url, tag}, shown as a notification.
self.addEventListener("push", (event) => {
  let data;
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: event.data.text() };
  }
  const url = typeof data.url === "string" && data.url.startsWith("/") ? resolve("." + data.url) : null;
  event.waitUntil(self.registration.showNotification(data.title || "", {
    body: data.body || "",
    tag: data.tag || undefined,
    icon: config.icon ? resolve(config.icon) : undefined,
    data: { url },
  }));
});

// A click on the notification opens its page, or brings forward a window that shows it already.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = event.notification.data && event.notification.data.url;
  if (!url) {
    return;
  }
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true })
      .then((windows) => {
        const open = windows.find((w) => w.url === url);
        return open ? open.focus() : self.clients.openWindow(url);
      }),
  );
});
