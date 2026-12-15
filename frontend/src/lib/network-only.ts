/**
 * Server-owned path prefixes. The service worker never caches or answers these:
 * `/api/*` is the live API and `/browse/*` is reserved for server-side proxying
 * (it may arrive as a navigation request, e.g. from an iframe or a link).
 *
 * Shared by the service worker and its tests; keep it free of DOM and worker globals.
 */
export const NETWORK_ONLY_PREFIXES = ['/api', '/browse'] as const

export function isNetworkOnly(pathname: string): boolean {
  return NETWORK_ONLY_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(prefix + '/'),
  )
}
