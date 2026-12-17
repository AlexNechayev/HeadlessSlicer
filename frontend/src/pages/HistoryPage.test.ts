import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import HistoryPage from './HistoryPage.svelte'

const job = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  file_name: `headlessslicer/${id}.gcode`,
  display_name: `model-${id}`,
  status: 'completed',
  start_time: 1_700_000_000,
  end_time: 1_700_003_600,
  print_duration: 3600,
  total_duration: 3700,
  filament_used_mm: 1000,
  filament_used_g: 3.5,
  thumbnail_url: `/api/history/thumbnail?path=${id}`,
  file_exists: true,
  ...over,
})

const DETAIL = {
  ...job('a'),
  metadata: {
    slicer: 'OrcaSlicer',
    slicer_version: '2.1',
    layer_height: 0.2,
    layer_count: 100,
    object_height: 20,
    estimated_time: 3500,
    filament_name: 'Generic PLA',
    filament_type: 'PLA',
  },
}

const json = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }))

let handlers: Record<string, (url: string, init?: RequestInit) => Promise<Response>>
const fetchMock = vi.fn((url: string, init?: RequestInit) => {
  const path = url.split('?')[0]
  const key = `${init?.method ?? 'GET'} ${path}`
  const h = handlers[key]
  return h ? h(url, init) : json(404, { code: 'x' })
})

beforeEach(() => {
  fetchMock.mockClear()
  vi.stubGlobal('fetch', fetchMock)
  window.location.hash = '#/history'
  handlers = {
    'GET /api/history': () =>
      json(200, { jobs: [job('a'), job('b')], total: 2, limit: 30, offset: 0 }),
    'GET /api/history/totals': () => json(200, { total_jobs: 12, total_print_time: 7200 }),
    'GET /api/history/a': () => json(200, DETAIL),
    'GET /api/printer': () => json(200, {}),
  }
})
afterEach(() => vi.unstubAllGlobals())

describe('HistoryPage', () => {
  it('lists jobs with status, duration and grams, plus totals', async () => {
    render(HistoryPage)
    expect(await screen.findByText('model-a')).toBeTruthy()
    expect(screen.getAllByText('Completed')).toHaveLength(2)
    expect(screen.getAllByText(/1h 00m · 3.5 g/)).toHaveLength(2)
    expect(await screen.findByTestId('totals')).toHaveTextContent('12 prints')
  })

  it('shows the empty state', async () => {
    handlers['GET /api/history'] = () => json(200, { jobs: [], total: 0, limit: 30, offset: 0 })
    render(HistoryPage)
    expect(await screen.findByTestId('empty')).toBeTruthy()
  })

  it('shows the offline state and retries', async () => {
    handlers['GET /api/history'] = () =>
      json(503, { code: 'printer_offline', message: 'Moonraker is unreachable.' })
    render(HistoryPage)
    expect(await screen.findByTestId('offline')).toBeTruthy()
    handlers['GET /api/history'] = () =>
      json(200, { jobs: [job('a')], total: 1, limit: 30, offset: 0 })
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('model-a')).toBeTruthy()
  })

  it('filters by source and loads more', async () => {
    const urls: string[] = []
    handlers['GET /api/history'] = (url) => {
      urls.push(url)
      const id = url.includes('offset=1') ? 'b' : 'a'
      return json(200, { jobs: [job(id)], total: 2, limit: 30, offset: 0 })
    }
    render(HistoryPage)
    await screen.findByText('model-a')
    await fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await waitFor(() => expect(urls.some((u) => u.includes('offset=1'))).toBe(true))
    await fireEvent.click(screen.getByRole('button', { name: 'From HeadlessSlicer' }))
    await waitFor(() => expect(urls.at(-1)).toContain('source=headlessslicer'))
  })

  it('re-prints through the checklist and goes to the printer tab', async () => {
    let body: unknown
    handlers['POST /api/history/a/reprint'] = (_u, init) => {
      body = JSON.parse(String(init?.body))
      return json(202, { started: true, filename: 'headlessslicer/a.gcode' })
    }
    render(HistoryPage)
    await fireEvent.click(await screen.findByText('model-a'))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('OrcaSlicer 2.1')).toBeTruthy()
    await fireEvent.click(within(dialog).getByRole('button', { name: 'Re-print' }))
    const sheets = await screen.findAllByRole('dialog')
    const checklist = sheets[sheets.length - 1]
    for (const box of within(checklist).getAllByRole('checkbox')) await fireEvent.click(box)
    await fireEvent.click(within(checklist).getByRole('button', { name: 'Start re-print' }))
    await waitFor(() => expect(window.location.hash).toBe('#/printer'))
    expect(body).toEqual({
      confirmed: { bed_clear: true, filament_loaded: true, plate_ok: true },
    })
  })

  it('disables re-print with an explanation when the file is gone', async () => {
    handlers['GET /api/history'] = () =>
      json(200, { jobs: [job('a', { file_exists: false })], total: 1, limit: 30, offset: 0 })
    handlers['GET /api/history/a'] = () => json(200, { ...DETAIL, file_exists: false })
    render(HistoryPage)
    await fireEvent.click(await screen.findByText('model-a'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Re-print' })).toBeDisabled()
    expect(within(dialog).getByTestId('missing')).toBeTruthy()
  })
})
