import { render, screen } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Connectivity } from '../lib/connectivity.svelte'
import type { PrinterSnapshot } from '../lib/printer'
import { FakeSocket, snap } from '../lib/testing'
import { LiveEvents } from '../lib/ws.svelte'
import PrinterPage from './PrinterPage.svelte'

function renderPage(initial: PrinterSnapshot, mainsailUrl: string | null = null) {
  const fetchImpl = vi
    .fn<typeof fetch>()
    .mockImplementation(async () => new Response(JSON.stringify(initial)))
  const live = new LiveEvents({
    connectivity: new Connectivity(fetchImpl),
    fetchImpl,
    createSocket: (url) => new FakeSocket(url),
  })
  render(PrinterPage, { live, mainsailUrl })
  return live
}

const badge = () => screen.findByTestId('state-badge')

beforeEach(() => {
  FakeSocket.all = []
})

describe('PrinterPage', () => {
  it('shows a loading state until the snapshot arrives', async () => {
    renderPage(snap())
    expect(screen.getByRole('status')).toHaveTextContent('Loading')
    expect(await badge()).toHaveTextContent('Idle')
  })

  it.each([
    ['ready_idle', 'Idle'],
    ['printing', 'Printing'],
    ['paused', 'Paused'],
    ['complete', 'Complete'],
    ['cancelled', 'Cancelled'],
    ['error', 'Error'],
    ['shutdown', 'Shutdown'],
    ['offline', 'Offline'],
  ] as const)('renders the %s state', async (state, label) => {
    renderPage(snap({ state }))
    expect(await badge()).toHaveTextContent(label)
  })

  it('shows job details while printing', async () => {
    renderPage(
      snap({
        state: 'printing',
        file_name: 'benchy.gcode',
        progress: 0.42,
        elapsed_s: 3725,
        eta_s: 5100,
        current_layer: 21,
        total_layer: 50,
        hotend: { actual: 209.6, target: 210 },
        bed: { actual: 60, target: 60 },
      }),
    )
    expect(await screen.findByText('benchy.gcode')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '42')
    expect(screen.getByText('42%')).toBeInTheDocument()
    expect(screen.getByText('1h 02m')).toBeInTheDocument()
    expect(screen.getByText('1h 25m')).toBeInTheDocument()
    expect(screen.getByText('21 / 50')).toBeInTheDocument()
    expect(screen.getByText('210° / 210°')).toBeInTheDocument()
    expect(screen.getByText('60° / 60°')).toBeInTheDocument()
  })

  it('shows Klipper errors and the offline reason', async () => {
    renderPage(snap({ state: 'shutdown', message: 'MCU shutdown: Timer too close' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Timer too close')
  })

  it('shows why the printer is offline', async () => {
    renderPage(snap({ state: 'offline', connected: false, message: 'Moonraker not configured' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Moonraker not configured')
  })

  it('hides the job card when idle', async () => {
    renderPage(snap())
    await badge()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('links to Mainsail when the URL is known', async () => {
    renderPage(snap(), 'http://printer.local')
    const link = await screen.findByRole('link', { name: 'Open in Mainsail' })
    expect(link).toHaveAttribute('href', 'http://printer.local')
  })

  it('uses the saved Mainsail URL from the settings API', async () => {
    const printer = JSON.stringify(snap())
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async (input) =>
      String(input).includes('/api/settings/connection')
        ? new Response(
            JSON.stringify({
              moonraker_url: null,
              has_api_key: false,
              mainsail_url: 'http://m.lan/',
            }),
          )
        : new Response(printer),
    )
    vi.stubGlobal('fetch', fetchImpl)
    const live = new LiveEvents({
      connectivity: new Connectivity(fetchImpl),
      fetchImpl,
      createSocket: (url) => new FakeSocket(url),
    })
    render(PrinterPage, { live })
    const link = await screen.findByRole('link', { name: 'Open in Mainsail' })
    expect(link).toHaveAttribute('href', 'http://m.lan')
    vi.unstubAllGlobals()
  })

  it('has no Mainsail link when unknown', async () => {
    renderPage(snap())
    await badge()
    expect(screen.queryByRole('link', { name: /Mainsail/ })).not.toBeInTheDocument()
  })

  it('updates live from the WebSocket', async () => {
    renderPage(snap())
    expect(await badge()).toHaveTextContent('Idle')
    const ws = FakeSocket.all[0]
    ws.open()
    ws.send({
      type: 'printer.status',
      data: snap({ state: 'printing', file_name: 'a.gcode', progress: 0.5 }),
    })
    await vi.waitFor(() => expect(screen.getByTestId('state-badge')).toHaveTextContent('Printing'))
    expect(screen.getByText('50%')).toBeInTheDocument()
  })
})
