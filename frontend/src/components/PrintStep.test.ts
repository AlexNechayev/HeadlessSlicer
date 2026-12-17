import { render, screen, fireEvent, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { jobStore } from '../lib/job.svelte'
import { snap } from '../lib/testing'
import { live } from '../lib/ws.svelte'
import PrintStep from './PrintStep.svelte'

const json = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }))
let routes: Record<string, () => Promise<Response>>
const fetchMock = vi.fn((url: string, init?: RequestInit) => {
  const r = routes[`${init?.method ?? 'GET'} ${url}`]
  return r ? r() : json(404, { code: 'x' })
})
const spool = (name: string, material = 'PLA', vendor = 'Polymaker') => ({
  configured: true,
  reachable: true,
  spool: { filament_name: name, vendor, material, color_hex: null, remaining_weight: 500 },
})

const setup = () =>
  render(PrintStep, {
    props: {
      jobId: 'j1',
      filament: 'Polymaker PolyLite PLA',
      quality: '0.20mm Standard',
      model: 'benchy.stl',
      bedLabel: 'Textured PEI',
      oncancel: vi.fn(),
    },
  })
const tickAll = async () => {
  for (const c of screen.getAllByRole('checkbox')) await fireEvent.click(c)
}

beforeEach(() => {
  fetchMock.mockClear()
  vi.stubGlobal('fetch', fetchMock)
  live.printer = snap()
  window.location.hash = '#/import'
  jobStore.set({ job_id: 'j1', files: [], ignored: [] })
  routes = {
    'GET /api/spool/active': () => json(200, spool('PolyLite PLA')),
    'GET /api/filament-mapping/active': () => json(200, { preset: null }),
    'POST /api/jobs/j1/print': () => json(202, { started: true, filename: 'benchy.gcode' }),
  }
})

describe('PrintStep', () => {
  it('posts confirmations, clears the job and navigates to the printer tab', async () => {
    setup()
    await tickAll()
    await fireEvent.click(screen.getByRole('button', { name: 'Start print' }))
    await waitFor(() => expect(window.location.hash).toBe('#/printer'))
    const post = fetchMock.mock.calls.find((c) => c[1]?.method === 'POST')!
    expect(JSON.parse(post[1]!.body as string)).toEqual({
      filament_name: 'Polymaker PolyLite PLA',
      quality_name: '0.20mm Standard',
      model_name: 'benchy.stl',
      confirmed: { bed_clear: true, filament_loaded: true, plate_ok: true },
    })
    expect(jobStore.current).toBeNull()
  })

  it('does not flag a matching spool', async () => {
    setup()
    await screen.findByLabelText(/Polymaker PolyLite PLA is loaded/)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    expect(screen.queryByText(/Mismatch/)).toBeNull()
  })

  it('flags a different active spool', async () => {
    routes['GET /api/spool/active'] = () => json(200, spool('PETG', 'PETG', 'Generic'))
    setup()
    expect(await screen.findByText(/Mismatch/)).toBeInTheDocument()
  })

  it('uses the saved mapping over fuzzy matching', async () => {
    routes['GET /api/filament-mapping/active'] = () => json(200, { preset: 'Other preset' })
    setup()
    expect(await screen.findByText(/Mismatch/)).toBeInTheDocument()
  })

  it('shows a server busy error and stays', async () => {
    routes['POST /api/jobs/j1/print'] = () =>
      json(409, {
        code: 'printer_busy',
        message: '',
        printer: { state: 'printing', progress: 0.42, eta_s: 4320 },
      })
    setup()
    await tickAll()
    await fireEvent.click(screen.getByRole('button', { name: 'Start print' }))
    expect(await screen.findByTestId('start-error')).toHaveTextContent('42% · ETA 1h 12m')
    expect(window.location.hash).toBe('#/import')
    expect(jobStore.current).not.toBeNull()
  })
})
