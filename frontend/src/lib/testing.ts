/** Test helpers shared by the live-status tests. */
import type { Diagnostics } from './diagnostics'
import type { PrinterSnapshot } from './printer'

export const snap = (over: Partial<PrinterSnapshot> = {}): PrinterSnapshot => ({
  state: 'ready_idle',
  connected: true,
  message: null,
  file_name: null,
  progress: null,
  elapsed_s: null,
  eta_s: null,
  current_layer: null,
  total_layer: null,
  hotend: { actual: 25, target: 0 },
  bed: { actual: 24, target: 0 },
  ...over,
})

export class FakeSocket {
  static all: FakeSocket[] = []
  onopen: ((ev: Event) => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null
  onerror: ((ev: Event) => void) | null = null
  closed = false
  constructor(public url: string) {
    FakeSocket.all.push(this)
  }
  close() {
    this.closed = true
  }
  open() {
    this.onopen?.(new Event('open'))
  }
  send(event: unknown) {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(event) }))
  }
  drop() {
    this.onclose?.(new CloseEvent('close'))
  }
}

export const conn = (over = {}) => ({
  status: 'ok' as const,
  configured: true,
  reachable: true,
  latency_ms: 12,
  error: null,
  detail: null,
  ...over,
})

export const sample = (over: Partial<Diagnostics> = {}): Diagnostics => ({
  generated_at: '2026-01-01T00:00:00Z',
  app: { version: '0.1.0', schema_version: 3, uptime_s: 4000 },
  orca: { status: 'ok', version: '2.4.2', source: 'config' },
  worker: {
    status: 'ok',
    volume_ok: true,
    running: true,
    busy_job: null,
    heartbeat_age_s: 1,
    error: null,
  },
  moonraker: conn(),
  spoolman: conn(),
  printables: conn(),
  storage: {
    status: 'ok',
    total_bytes: 1e10,
    used_bytes: 4e9,
    free_bytes: 6e9,
    jobs_count: 2,
    jobs_bytes: 5000,
    error: null,
  },
  push: { status: 'ok', subscriptions: 1, vapid_configured: true, error: null },
  logs: [],
  logs_error: null,
  ...over,
})
