/// <reference lib="webworker" />
/**
 * HeadlessSlicer service worker (built by vite-plugin-pwa with `injectManifest`).
 *
 * - Precaches the app shell (`self.__WB_MANIFEST` is filled in at build time), so the
 *   app always starts, even when the server is down. The app then shows its own
 *   "Server unreachable" screen with a Retry button (see src/lib/connectivity).
 * - Never handles `/api/*` or `/browse/*`: those always go straight to the network.
 *
 * Add new event handlers (e.g. `push` and `notificationclick` for HS-35/37) at the
 * bottom of this file.
 */
import { clientsClaim } from 'workbox-core'
import {
  cleanupOutdatedCaches,
  createHandlerBoundToURL,
  precacheAndRoute,
} from 'workbox-precaching'
import { NavigationRoute, registerRoute } from 'workbox-routing'
import { isNetworkOnly } from './lib/network-only'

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
