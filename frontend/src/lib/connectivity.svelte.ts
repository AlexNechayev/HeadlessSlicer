/**
 * Tracks whether the HeadlessSlicer server is reachable.
 *
 * The service worker serves the app shell from cache, so the app always starts. On
 * start (and on Retry, or when the device comes back online) we probe the server. Any
 * HTTP response counts as reachable: only a network error or timeout means the server
 * is down. API code added in later tasks can call `markUnreachable()` when a request
 * fails with a network error.
 */

export const PROBE_URL = '/api/health'
export const PROBE_TIMEOUT_MS = 5000

type Fetch = typeof fetch

export class Connectivity {
  /** `false` once a probe failed or the device went offline. */
  reachable = $state(true)
  /** A probe is in flight. */
  checking = $state(false)

  readonly #fetch: Fetch
  readonly #timeoutMs: number

  constructor(fetchImpl: Fetch = (...args) => fetch(...args), timeoutMs = PROBE_TIMEOUT_MS) {
    this.#fetch = fetchImpl
    this.#timeoutMs = timeoutMs
  }

  /** Probes once and follows the browser's online/offline events. Returns a cleanup. */
  start(): () => void {
    const onOffline = () => this.markUnreachable()
    const onOnline = () => void this.check()
    window.addEventListener('offline', onOffline)
    window.addEventListener('online', onOnline)
    if (navigator.onLine === false) this.markUnreachable()
    else void this.check()
    return () => {
      window.removeEventListener('offline', onOffline)
      window.removeEventListener('online', onOnline)
    }
  }

  markUnreachable(): void {
    this.reachable = false
  }

  /** Probes the server and updates `reachable`. Resolves to the new value. */
  async check(): Promise<boolean> {
    this.checking = true
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), this.#timeoutMs)
    try {
      await this.#fetch(PROBE_URL, { cache: 'no-store', signal: controller.signal })
      this.reachable = true
    } catch {
      this.reachable = false
    } finally {
      clearTimeout(timer)
      this.checking = false
    }
    return this.reachable
  }
}

/** App-wide instance. */
export const connectivity = new Connectivity()
