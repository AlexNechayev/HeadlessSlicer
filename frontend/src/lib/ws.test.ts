import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Connectivity } from './connectivity.svelte'
import type { PrinterSnapshot } from './printer'
import { FakeSocket, snap } from './testing'
import { LiveEvents, backoffDelay } from './ws.svelte'

function setup(printer: PrinterSnapshot | null = snap()) {
  const fetchImpl = vi
    .fn<typeof fetch>()
    .mockImplementation(async (input) =>
      String(input).includes('printer') && printer
        ? new Response(JSON.stringify(printer))
        : new Response(null),
    )
  const connectivity = new Connectivity(fetchImpl)
  const live = new LiveEvents({
    connectivity,
    fetchImpl,
    createSocket: (url) => new FakeSocket(url),
    url: 'ws://test/api/ws',
  })
  return { live, connectivity, fetchImpl }
}

beforeEach(() => {
  FakeSocket.all = []
  vi.useFakeTimers()
})
afterEach(() => vi.useRealTimers())

describe('LiveEvents', () => {
  it('loads the initial snapshot from the API', async () => {
    const { live } = setup(snap({ state: 'printing' }))
    const stop = live.start()
    await vi.waitFor(() => expect(live.printer?.state).toBe('printing'))
    stop()
  })

  it('applies printer.status events and ignores bad messages', () => {
    const { live } = setup()
    live.start()
    const ws = FakeSocket.all[0]
    ws.open()
    expect(live.status).toBe('open')
    ws.send({ type: 'hello', data: { version: '1.2.3' } })
    expect(live.version).toBe('1.2.3')
    ws.send({ type: 'printer.status', data: snap({ state: 'paused' }) })
    expect(live.printer?.state).toBe('paused')
    ws.onmessage?.(new MessageEvent('message', { data: 'not json' }))
    expect(live.printer?.state).toBe('paused')
    live.stop()
  })

  it('reconnects with exponential backoff and resets after open', () => {
    const { live } = setup()
    live.start()
    FakeSocket.all[0].drop()
    expect(live.status).toBe('closed')
    vi.advanceTimersByTime(999)
    expect(FakeSocket.all).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(FakeSocket.all).toHaveLength(2)
    FakeSocket.all[1].drop()
    vi.advanceTimersByTime(2000)
    expect(FakeSocket.all).toHaveLength(3)
    FakeSocket.all[2].open()
    FakeSocket.all[2].drop()
    vi.advanceTimersByTime(1000)
    expect(FakeSocket.all).toHaveLength(4)
    live.stop()
  })

  it('does not reconnect after stop', () => {
    const { live } = setup()
    live.start()
    live.stop()
    expect(FakeSocket.all[0].closed).toBe(true)
    vi.advanceTimersByTime(60000)
    expect(FakeSocket.all).toHaveLength(1)
  })

  it('re-probes connectivity when the socket drops', async () => {
    const { live, connectivity, fetchImpl } = setup()
    fetchImpl.mockRejectedValue(new TypeError('down'))
    live.start()
    FakeSocket.all[0].drop()
    await vi.waitFor(() => expect(connectivity.reachable).toBe(false))
    live.stop()
  })
})

it('backoffDelay doubles up to a cap', () => {
  expect([0, 1, 2, 10].map(backoffDelay)).toEqual([1000, 2000, 4000, 30000])
})
