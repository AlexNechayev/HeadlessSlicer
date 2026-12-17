/// <reference lib="webworker" />
/**
 * HeadlessSlicer service worker (built by vite-plugin-pwa with `injectManifest`).
 *
 * - Precaches the app shell (`self.__WB_MANIFEST` is filled in at build time), so the
 *   app always starts, even when the server is down. The app then shows its own
 *   "Server unreachable" screen with a Retry button (see src/lib/connectivity).
 * - Never handles `/api/*` or `/browse/*`: those always go straight to the network.
 *
 * `push` and `notificationclick` handlers (HS-37) are at the bottom of this file.
 */
import { clientsClaim } from 'workbox-core'
import {
  cleanupOutdatedCaches,
  createHandlerBoundToURL,
  precacheAndRoute,
} from 'workbox-precaching'
import { NavigationRoute, registerRoute } from 'workbox-routing'
import { isNetworkOnly } from './lib/network-only'
import {
  normalizePrefs,
  parsePushPayload,
  PREFS_CACHE,
  PREFS_KEY,
  shouldShow,
  type PushPrefs,
} from './lib/pushPayload'

declare let self: ServiceWorkerGlobalScope

// Registered before any Workbox route, so this listener runs first. Not calling
// respondWith() leaves the request to the network, and stopping propagation keeps any
// route added later from caching server-owned paths.
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url)
  if (url.origin === self.location.origin && isNetworkOnly(url.pathname)) {
    event.stopImmediatePropagation()
  }
})

// registerType: 'autoUpdate' — a new deploy takes over straight away.
void self.skipWaiting()
clientsClaim()

precacheAndRoute(self.__WB_MANIFEST)
cleanupOutdatedCaches()

// Every other in-app navigation gets the precached shell; the hash router does the rest.
registerRoute(new NavigationRoute(createHandlerBoundToURL('index.html')))

async function readPrefs(): Promise<PushPrefs> {
  try {
    const res = await (await caches.open(PREFS_CACHE)).match(PREFS_KEY)
    return normalizePrefs(res ? await res.json() : null)
  } catch {
    return normalizePrefs(null)
  }
}

self.addEventListener('push', (event) => {
  const msg = parsePushPayload(event.data ? event.data.text() : null)
  event.waitUntil(
    (async () => {
      // Per-event toggles are stored client-side (mirrored into Cache Storage by the page).
      if (!shouldShow(msg.kind, await readPrefs())) return
      await self.registration.showNotification(msg.title, {
        body: msg.body,
        tag: msg.tag,
        icon: msg.icon ?? '/pwa-192x192.png',
        data: { url: msg.url },
      })
    })(),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const data = event.notification.data as { url?: unknown } | null
  const target = new URL(
    typeof data?.url === 'string' ? data.url : '/#/printer',
    self.location.origin,
  )
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      const win = wins.find((c) => new URL(c.url).origin === target.origin)
      if (win) {
        await win.focus()
        // navigate() is unsupported in some Safari versions; fall back to opening a window.
        try {
          await win.navigate(target.href)
        } catch {
          /* focused is good enough */
        }
        return
      }
      await self.clients.openWindow(target.href)
    })(),
  )
})
