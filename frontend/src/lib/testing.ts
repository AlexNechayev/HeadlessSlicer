/** Test helpers shared by the live-status tests. */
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
