import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { SliceStatus } from '../lib/slicingApi'
import type { LiveEvent } from '../lib/ws.svelte'
import SliceResult from './SliceResult.svelte'

const json = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }))

let current: unknown
let spool: unknown
const fetchMock = vi.fn((url: string) =>
  url === '/api/spool/active' ? json(200, spool) : json(200, current),
)
let listener: (e: LiveEvent) => void
const bus = {
  subscribe: (l: (e: LiveEvent) => void) => {
    listener = l
    return () => {}
  },
}
const base: SliceStatus = { job_id: 'j1', state: 'queued', queue_position: 2 }
const handlers = () => ({ onback: vi.fn(), onleave: vi.fn(), onprint: vi.fn() })
const show = (status: SliceStatus = base, h = handlers(), presets = {}) => {
  current = status
  render(SliceResult, { props: { status, bus, presets, ...h } })
  return h
}
const calls = (u: string) => fetchMock.mock.calls.filter((c) => c[0].endsWith(u)).length

const DONE: SliceStatus = {
  job_id: 'j1',
  state: 'done',
  ok: true,
  metadata: {
    estimated_time_s: 4500,
    filament_g: 12.34,
    filament_mm: 4100,
    layer_height: 0.2,
    layer_count: 150,
  },
  warnings: ['Thin wall detected'],
  thumbnail_url: '/api/jobs/j1/thumbnail',
}

beforeEach(() => {
  fetchMock.mockClear()
  spool = { configured: true, reachable: true, spool: { remaining_weight: 5 } }
  vi.stubGlobal('fetch', fetchMock)
})

describe('progress', () => {
  it('shows queue position, then stage and percent, then indeterminate', async () => {
    show()
    expect(await screen.findByText(/position 2/)).toBeTruthy()
    listener({
      type: 'slice.progress',
      data: { job_id: 'other', state: 'running', percent: 99 },
    })
    listener({
      type: 'slice.progress',
      data: {
        job_id: 'j1',
        state: 'running',
        stage: 'Generating G-code',
        percent: 42,
        elapsed_s: 75,
      },
    })
    await screen.findByText('Generating G-code')
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('42')
    expect(screen.getByText(/Elapsed 1:15/)).toBeTruthy()
    listener({
      type: 'slice.progress',
      data: { job_id: 'j1', state: 'running', stage: 'Preparing', percent: null },
    })
    await waitFor(() =>
      expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBeNull(),
    )
  })

  it('leaves the job', async () => {
    const h = show()
    await fireEvent.click(screen.getByRole('button', { name: 'Leave' }))
    expect(h.onleave).toHaveBeenCalled()
  })

  it('refetches on websocket reconnect and when the page becomes visible', async () => {
    show()
    current = { ...base, state: 'running', stage: 'Slicing', percent: 60 }
    listener({ type: 'hello', data: {} })
    await screen.findByText('Slicing', { selector: 'p' })
    expect(calls('/slice')).toBe(1)
    document.dispatchEvent(new Event('visibilitychange'))
    await waitFor(() => expect(calls('/slice')).toBe(2))
  })
})

describe('result', () => {
  it('summarises, warns and prints', async () => {
    const h = show(DONE, handlers(), { process: '0.20mm Standard', filament: 'PLA' })
    expect(await screen.findByText('1 h 15 min')).toBeTruthy()
    expect(screen.getByText(/12\.3 g/)).toBeTruthy()
    expect(screen.getByText(/4\.10 m/)).toBeTruthy()
    expect(screen.getByText(/150 layers/)).toBeTruthy()
    expect(screen.getByText('0.20mm Standard')).toBeTruthy()
    expect(screen.getByText('Thin wall detected')).toBeTruthy()
    expect(screen.getByAltText(/Preview/).getAttribute('src')).toBe('/api/jobs/j1/thumbnail')
    await fireEvent.click(screen.getByRole('button', { name: 'Print' }))
    expect(h.onprint).toHaveBeenCalled()
    await fireEvent.click(screen.getByRole('button', { name: 'Back to settings' }))
    expect(h.onback).toHaveBeenCalled()
  })

  it('uses a placeholder without a thumbnail', async () => {
    show({ ...DONE, thumbnail_url: null })
    expect(await screen.findByRole('img', { name: /No preview/ })).toBeTruthy()
  })

  it('warns when the spool is too light', async () => {
    show(DONE)
    expect((await screen.findByRole('alert')).textContent).toMatch(/12\.3 g[\s\S]*5\s*g\s*left/)
  })

  it('does not warn when the spool is enough or unavailable', async () => {
    spool = { configured: true, reachable: true, spool: { remaining_weight: 500 } }
    const { unmount } = render(SliceResult, { props: { status: DONE, bus, ...handlers() } })
    await waitFor(() => expect(calls('/spool/active')).toBe(1))
    expect(screen.queryByRole('alert')).toBeNull()
    unmount()
    fetchMock.mockImplementation(() => Promise.reject(new Error('down')))
    render(SliceResult, { props: { status: DONE, bus, ...handlers() } })
    expect(await screen.findByText('Slice complete')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('failure', () => {
  const FAILED: SliceStatus & Record<string, unknown> = {
    job_id: 'j1',
    state: 'failed',
    ok: false,
    error: { code: 'object_too_large', message: 'raw' },
    log_tail: 'line one\nboom',
    log_url: '/api/jobs/j1/log',
  }

  it('maps the code, shows the log and offers retry', async () => {
    const h = show(FAILED)
    expect((await screen.findByRole('alert')).textContent).toContain('too large for the print bed')
    await fireEvent.click(screen.getByRole('button', { name: 'View log' }))
    expect(screen.getByRole('dialog').textContent).toContain('boom')
    expect(screen.getByRole('link', { name: /full log/ }).getAttribute('href')).toBe(
      '/api/jobs/j1/log',
    )
    await fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(h.onback).toHaveBeenCalled()
  })

  it('falls back to the server message for unknown codes', async () => {
    show({ ...FAILED, error: { code: 'zzz', message: 'Orca crashed' } })
    expect((await screen.findByRole('alert')).textContent).toContain('Orca crashed')
  })
})
