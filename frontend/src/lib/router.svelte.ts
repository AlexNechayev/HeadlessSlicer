/**
 * A tiny hash router: `#/printer/abc` -> path `printer`, params `['abc']`.
 *
 * Hash routing keeps the app a static SPA (Caddy serves one index.html) and never
 * collides with the server-owned `/api/*` and `/browse/*` paths.
 */

export interface ParsedHash {
  /** First path segment, e.g. `printer`. Empty string when the hash is empty. */
  path: string
  /** Remaining path segments, URI-decoded. */
  params: string[]
}

export function parseHash(hash: string): ParsedHash {
  const segments = hash
    .replace(/^#\/?/, '')
    .split('/')
    .filter(Boolean)
    .map((segment) => decodeURIComponent(segment))
  return { path: segments[0] ?? '', params: segments.slice(1) }
}

export function hrefFor(path: string, ...params: string[]): string {
  return '#/' + [path, ...params].map((segment) => encodeURIComponent(segment)).join('/')
}

export class HashRouter {
  path = $state('')
  params = $state<string[]>([])

  readonly #known: readonly string[]
  readonly #fallback: string

  /**
   * @param known Paths this router can show. Anything else redirects to `fallback`.
   * @param fallback Path used for an empty or unknown hash.
   */
  constructor(known: readonly string[], fallback: string) {
    this.#known = [...known]
    this.#fallback = fallback
    this.#sync()
  }

  /** Listens for hash changes. Returns a cleanup function (fits `$effect`). */
  start(): () => void {
    const onHashChange = () => this.#sync()
    window.addEventListener('hashchange', onHashChange)
    this.#sync()
    return () => window.removeEventListener('hashchange', onHashChange)
  }

  navigate(path: string, ...params: string[]): void {
    window.location.hash = hrefFor(path, ...params)
  }

  #sync(): void {
    const parsed = parseHash(window.location.hash)
    if (this.#known.includes(parsed.path)) {
      this.path = parsed.path
      this.params = parsed.params
      return
    }
    // Replace rather than push, so Back doesn't return to the unknown route.
    history.replaceState(history.state, '', hrefFor(this.#fallback))
    this.path = this.#fallback
    this.params = []
  }
}
