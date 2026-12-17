import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import { sample } from '../lib/testing'
import DiagnosticsSection from './DiagnosticsSection.svelte'

const failedLog = {
  job_id: 'b'.repeat(32),
  finished_at: '2026-01-01T00:00:00Z',
  ok: false,
  error_code: 'out_of_memory',
  error: 'Out of memory',
  tail: ['alloc failed', 'killed'],
  log_url: `/api/jobs/${'b'.repeat(32)}/log`,
}

const respond = (body: unknown, status = 200) =>
  vi.fn<typeof fetch>(async () => new Response(JSON.stringify(body), { status }))

describe('DiagnosticsSection', () => {
  it('shows coloured statuses and an expandable log tail', async () => {
    const d = sample({
      moonraker: {
        status: 'error',
        configured: true,
        reachable: false,
        latency_ms: null,
        error: 'timed out',
        detail: null,
      },
      logs: [failedLog],
    })
    render(DiagnosticsSection, { fetchImpl: respond(d) })
    const moonraker = await screen.findByTestId('diag-moonraker')
    expect(moonraker.textContent).toContain('timed out')
    expect(moonraker.querySelector('.dot.error')).not.toBeNull()
    expect(screen.getByTestId('diag-orca').textContent).toContain('2.4.2')
    expect(screen.getByTestId('diag-spoolman').querySelector('.dot.ok')).not.toBeNull()

    expect(screen.queryByText(/alloc failed/)).toBeNull()
    await fireEvent.click(screen.getByRole('button', { name: /out_of_memory/ }))
    expect(screen.getByText(/alloc failed/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open full log' }).getAttribute('href')).toBe(
      failedLog.log_url,
    )
  })

  it('refreshes', async () => {
    const f = respond(sample())
    render(DiagnosticsSection, { fetchImpl: f })
    await screen.findByTestId('diag-app')
    await fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(f).toHaveBeenCalledTimes(2))
  })

  it('copies a redacted summary', async () => {
    const d = sample({
      moonraker: {
        status: 'error',
        configured: true,
        reachable: false,
        latency_ms: null,
        error: 'cannot reach 192.168.1.50',
        detail: null,
      },
    })
    const copy = vi.fn<(text: string) => Promise<void>>(async () => {})
    render(DiagnosticsSection, { fetchImpl: respond(d), copyImpl: copy })
    await screen.findByTestId('diag-app')
    await fireEvent.click(screen.getByRole('button', { name: 'Copy diagnostics' }))
    await waitFor(() => expect(copy).toHaveBeenCalled())
    const text = copy.mock.calls[0][0]
    expect(text).toContain('<ip>')
    expect(text).not.toContain('192.168')
    expect(await screen.findByText(/Copied/)).toBeTruthy()
  })

  it('shows an error when the request fails', async () => {
    render(DiagnosticsSection, { fetchImpl: respond({}, 500) })
    expect((await screen.findByRole('alert')).textContent).toContain('HTTP 500')
  })
})
