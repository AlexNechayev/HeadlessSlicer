/**
 * Live event socket (`/api/ws`) and the latest printer status.
 *
 * The initial snapshot comes from `GET /api/printer`; `printer.status` events then replace
 * it. The socket reconnects with exponential backoff. When it drops, the connectivity
 * store is asked to re-probe, so a dead server shows the offline screen.
 */
import { connectivity as appConnectivity, type Connectivity } from './connectivity.svelte'
import type { PrinterSnapshot } from './printer'

export const PRINTER_URL = '/api/printer'
export const PRINTER_EVENT = 'printer.status'
export const BACKOFF_BASE_MS = 1000
export const BACKOFF_MAX_MS = 30000

export interface LiveEvent {
  type: string
  ts?: string
  data: Record<string, unknown>
}

export type SocketStatus = 'connecting' | 'open' | 'closed'

interface SocketLike {
  onopen: ((ev: Event) => void) | null
  onmessage: ((ev: MessageEvent) => void) | null
  onclose: ((ev: CloseEvent) => void) | null
  onerror: ((ev: Event) => void) | null
  close(): void
}

export interface LiveOptions {
  connectivity?: Connectivity
  fetchImpl?: typeof fetch
  createSocket?: (url: string) => SocketLike
  url?: string
}

export function defaultSocketUrl(): string {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${location.host}/api/ws`
}

export function backoffDelay(attempt: number): number {
  return Math.min(BACKOFF_BASE_MS * 2 ** attempt, BACKOFF_MAX_MS)
}

export class LiveEvents {
  /** Latest printer snapshot, or `null` until the first one arrives. */
  printer = $state<PrinterSnapshot | null>(null)
  status = $state<SocketStatus>('closed')
  /** Server version from the last `hello` event. */
  version = $state<string | null>(null)

  readonly #connectivity: Connectivity
  readonly #fetch: typeof fetch
  readonly #createSocket: (url: string) => SocketLike
  readonly #url?: string
  // Plain callbacks, not reactive state.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity
  readonly #listeners = new Set<(event: LiveEvent) => void>()
  #socket: SocketLike | null = null
  #timer: ReturnType<typeof setTimeout> | undefined
  #attempt = 0
  #running = false

  constructor(options: LiveOptions = {}) {
    this.#connectivity = options.connectivity ?? appConnectivity
    this.#fetch = options.fetchImpl ?? ((...args) => fetch(...args))
    this.#createSocket = options.createSocket ?? ((url) => new WebSocket(url))
    this.#url = options.url
  }

  /** Subscribe to every event (including `hello`). Returns an unsubscribe function. */
  subscribe(listener: (event: LiveEvent) => void): () => void {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  /** Fetches the initial snapshot and keeps the socket connected. Returns a cleanup. */
  start(): () => void {
    this.#running = true
    void this.refresh()
    this.#connect()
    return () => this.stop()
  }

  stop(): void {
    this.#running = false
    clearTimeout(this.#timer)
    const socket = this.#socket
    this.#socket = null
    if (socket) {
      socket.onclose = null
      socket.close()
    }
    this.status = 'closed'
  }

  /** Loads `GET /api/printer`. Never overwrites a newer event with an older response. */
  async refresh(): Promise<void> {
    try {
      const response = await this.#fetch(PRINTER_URL, { cache: 'no-store' })
      if (!response.ok) return
      const snapshot = (await response.json()) as PrinterSnapshot
      this.printer ??= snapshot
    } catch {
      this.#connectivity.markUnreachable()
    }
  }

  #connect(): void {
    if (!this.#running) return
    this.status = 'connecting'
    const socket = this.#createSocket(this.#url ?? defaultSocketUrl())
    this.#socket = socket
    socket.onopen = () => {
      this.#attempt = 0
      this.status = 'open'
    }
    socket.onmessage = (ev) => this.#handle(ev.data)
    socket.onclose = () => {
      this.#socket = null
      this.status = 'closed'
      if (!this.#running) return
      void this.#connectivity.check()
      this.#timer = setTimeout(() => this.#connect(), backoffDelay(this.#attempt++))
    }
  }

  #handle(raw: unknown): void {
    let event: LiveEvent
    try {
      event = JSON.parse(String(raw)) as LiveEvent
    } catch {
      return
    }
    if (typeof event?.type !== 'string') return
    if (event.type === PRINTER_EVENT) this.printer = event.data as unknown as PrinterSnapshot
    else if (event.type === 'hello') this.version = String(event.data?.version ?? '')
    for (const listener of this.#listeners) listener(event)
  }
}

/** App-wide instance. */
export const live = new LiveEvents()
