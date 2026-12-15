// HS-05 spike service worker: push + notificationclick, plus a tiny offline shell.
"use strict";

const SHELL_CACHE = "hs05-shell-v1";
const SHELL = ["/", "/app.js", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/apple-touch-icon.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL_CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key !== SHELL_CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

// Network first; fall back to the cached shell (or a plain message) when the server is down.
self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET" || new URL(req.url).pathname.startsWith("/api/")) return;
  event.respondWith((async () => {
    try {
      return await fetch(req);
    } catch (e) {
      const cached = await caches.match(req, { ignoreSearch: true });
      if (cached) return cached;
      return new Response("<h1>Server unreachable</h1><p>Is the HS-05 server running?</p>",
        { status: 503, headers: { "Content-Type": "text/html" } });
    }
  })());
});

self.addEventListener("push", (event) => {
  let msg;
  try {
    msg = event.data ? event.data.json() : {};
  } catch (e) {
    msg = { body: event.data ? event.data.text() : "" };
  }
  const title = msg.title || "HeadlessSlicer";
  const receivedAt = Date.now() / 1000;

  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const visible = windows.filter((c) => c.visibilityState === "visible").length;

    // iOS/Safari and Chrome require a visible notification for EVERY push
    // (userVisibleOnly). Safari revokes the subscription after a few silent pushes.
    let shown = false;
    try {
      await self.registration.showNotification(title, {
        body: msg.body || "",
        tag: msg.tag || msg.id,
        icon: "/icons/icon-192.png",
        badge: "/icons/icon-192.png",
        data: { url: msg.url || "/", id: msg.id },
      });
      shown = true;
    } catch (e) {
      console.error("showNotification failed", e);
    }

    // Delivery receipt: lets the Mac see that the push reached the phone even if
    // nobody is looking at it. Best effort; never blocks the notification.
    try {
      await fetch("/api/receipt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: msg.id, title, sent_at: msg.sent_at, received_at: receivedAt,
                               visible_clients: visible, shown }),
      });
    } catch (e) { /* server unreachable */ }

    for (const c of windows) c.postMessage({ type: "push", id: msg.id });
    if (self.navigator.setAppBadge) self.navigator.setAppBadge(1).catch(() => {});
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil((async () => {
    if (self.navigator.clearAppBadge) self.navigator.clearAppBadge().catch(() => {});
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of windows) {
      if (new URL(c.url).origin === self.location.origin && "focus" in c) {
        if (c.url !== target && "navigate" in c) await c.navigate(target).catch(() => {});
        return c.focus();
      }
    }
    return self.clients.openWindow(target);
  })());
});

// Fired by some browsers when the push service rotates the subscription
// (Safari historically does not). Re-register the new one with the server.
self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil((async () => {
    const opts = event.oldSubscription?.options;
    const sub = event.newSubscription ||
      (opts ? await self.registration.pushManager.subscribe(opts) : null);
    if (!sub) return;
    await fetch("/api/subscribe", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(sub.toJSON()),
    });
  })());
});
