import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ModelFile, UploadResult } from '../lib/importApi'
import type { LiveEvent } from '../lib/ws.svelte'
import JobSheet from './JobSheet.svelte'

const mf = (over: Partial<ModelFile> = {}): ModelFile => ({
  id: 'a',
  name: 'benchy.stl',
  archive: null,
  path: 'benchy.stl',
  type: 'stl',
  size: 2048,
  supported: true,
  reason_code: null,
  reason: null,
  three_mf: null,
  ...over,
})

const job = (files: ModelFile[] = [mf()]): UploadResult => ({ job_id: 'j1', files, ignored: [] })

const PROFILES = {
  set_id: 's1',
  printer: { name: 'P' },
  processes: [{ name: '0.20mm Standard' }, { name: '0.12mm Fine' }],
  filaments: [{ name: 'Generic PETG' }, { name: 'Polymaker PolyLite PLA' }],
}
const SPOOL = {
  configured: true,
  reachable: true,
  spool: {
    filament_name: 'PolyLite PLA',
    vendor: 'Polymaker',
    material: 'PLA',
    color_hex: null,
    remaining_weight: 612,
  },
}

const json = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }))

let routes: Record<string, () => Promise<Response>>
const fetchMock = vi.fn((url: string, init?: RequestInit) => {
  const key = `${init?.method ?? 'GET'} ${url}`
  const r = routes[key]
  return r ? r() : json(404, { code: 'x' })
})

let listener: (e: LiveEvent) => void
const events = {
  subscribe: (l: (e: LiveEvent) => void) => {
    listener = l
    return () => {}
  },
}

const open = async (j = job()) => {
  const r = render(JobSheet, { props: { job: j, onclose: vi.fn(), bus: events } })
  await screen.findByRole('button', { name: 'Slice' })
  return r
}
const body = () =>
  JSON.parse(fetchMock.mock.calls.find((c) => c[1]?.method === 'POST')![1]!.body as string)

beforeEach(() => {
  localStorage.clear()
  fetchMock.mockClear()
  routes = {
    'GET /api/profiles': () => json(200, PROFILES),
    'GET /api/spool/active': () => json(200, SPOOL),
    'POST /api/jobs/j1/slice': () =>
      json(202, { job_id: 'j1', state: 'queued', queue_position: 2 }),
  }
  vi.stubGlobal('fetch', fetchMock)
})

describe('form', () => {
  it('preselects the filament from the spool and shows the hint', async () => {
    await open()
    expect((screen.getByLabelText('Filament') as HTMLSelectElement).value).toBe(
      'Polymaker PolyLite PLA',
    )
    expect(screen.getByText(/Loaded: PolyLite PLA, 612 g left/)).toBeTruthy()
    expect((screen.getByLabelText('Quality') as HTMLSelectElement).value).toBe('0.20mm Standard')
  })

  it('prefers the saved filament mapping over the fuzzy match', async () => {
    routes['GET /api/filament-mapping/active'] = () =>
      json(200, { mapped: true, preset: 'Generic PETG' })
    await open()
    expect((screen.getByLabelText('Filament') as HTMLSelectElement).value).toBe('Generic PETG')
  })

  it('ignores a mapped preset that is not in the profiles', async () => {
    routes['GET /api/filament-mapping/active'] = () => json(200, { mapped: true, preset: 'Gone' })
    await open()
    expect((screen.getByLabelText('Filament') as HTMLSelectElement).value).toBe(
      'Polymaker PolyLite PLA',
    )
  })

  it('falls back to the first filament without a spool and uses saved defaults', async () => {
    routes['GET /api/spool/active'] = () =>
      json(200, { configured: false, reachable: false, spool: null })
    localStorage.setItem(
      'headlessslicer.defaults',
      JSON.stringify({
        quality: '0.12mm Fine',
        overrides: { supports: 'tree', brim: 'outer', infill: 30 },
      }),
    )
    await open()
    expect((screen.getByLabelText('Filament') as HTMLSelectElement).value).toBe('Generic PETG')
    expect((screen.getByLabelText('Quality') as HTMLSelectElement).value).toBe('0.12mm Fine')
    expect(screen.getByText('Infill: 30%')).toBeTruthy()
    expect((screen.getByRole('radio', { name: 'tree' }) as HTMLInputElement).checked).toBe(true)
  })

  it('ignores malformed defaults', async () => {
    localStorage.setItem('headlessslicer.defaults', '{oops')
    await open()
    expect(screen.getByText('Infill: 15%')).toBeTruthy()
  })

  it('disables unsupported files with the reason', async () => {
    await open(job([mf(), mf({ id: 'b', name: 'x.obj', supported: false, reason: 'too big' })]))
    expect((screen.getByRole('radio', { name: /x\.obj/ }) as HTMLInputElement).disabled).toBe(true)
    expect(screen.getByText(/Not supported: too big/)).toBeTruthy()
  })

  it('submits the chosen options', async () => {
    await open()
    await fireEvent.change(screen.getByLabelText('Quality'), { target: { value: '0.12mm Fine' } })
    await fireEvent.click(screen.getByRole('radio', { name: 'tree' }))
    await fireEvent.click(screen.getByRole('radio', { name: 'outer' }))
    await fireEvent.click(screen.getByRole('button', { name: '50%' }))
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    await screen.findByText(/position 2/)
    expect(body()).toEqual({
      file_id: 'a',
      process: '0.12mm Fine',
      filament: 'Polymaker PolyLite PLA',
      overrides: { supports: 'tree', brim: 'outer', infill: 50 },
    })
  })

  it('shows plate thumbnails and falls back to the number on error', async () => {
    const three_mf = {
      objects: 2,
      instances: 2,
      is_project: true,
      plates: [
        { index: 1, name: null, thumbnail: null, objects: 1 },
        { index: 2, name: 'Lid', thumbnail: 'Metadata/plate_2.png', objects: 1 },
      ],
    }
    const { container } = await open(job([mf({ id: 'p', name: 'box.3mf', type: '3mf', three_mf })]))
    const imgs = container.querySelectorAll('.plates img')
    expect(imgs).toHaveLength(1)
    expect(imgs[0].getAttribute('src')).toMatch(/\/files\/p\/plates\/2\/thumbnail$/)
    expect(imgs[0].getAttribute('loading')).toBe('lazy')
    await fireEvent.error(imgs[0])
    expect(container.querySelectorAll('.plates img')).toHaveLength(0)
  })

  it('sends the plate for a project 3MF', async () => {
    const three_mf = {
      objects: 2,
      instances: 2,
      is_project: true,
      plates: [
        { index: 1, name: null, thumbnail: null, objects: 1 },
        { index: 2, name: 'Lid', thumbnail: 'Metadata/plate_2.png', objects: 1 },
      ],
    }
    await open(job([mf({ id: 'p', name: 'box.3mf', type: '3mf', three_mf })]))
    await fireEvent.click(screen.getByRole('radio', { name: /Plate 2: Lid/ }))
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    await screen.findByRole('status')
    expect(body().plate).toBe(2)
    expect(body().file_id).toBe('p')
  })

  it('validates before submitting', async () => {
    await open(job([mf({ supported: false, reason: 'bad' })]))
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    expect(screen.getByRole('alert').textContent).toContain('Choose a file')
    expect(fetchMock.mock.calls.some((c) => c[1]?.method === 'POST')).toBe(false)
  })

  it('shows a Settings CTA without active profiles', async () => {
    routes['GET /api/profiles'] = () =>
      json(200, { set_id: null, printer: null, processes: [], filaments: [] })
    render(JobSheet, { props: { job: job(), onclose: vi.fn(), bus: events } })
    const link = await screen.findByRole('link', { name: /Slicer profiles/ })
    expect(link.getAttribute('href')).toBe('#/settings')
    expect(screen.queryByRole('button', { name: 'Slice' })).toBeNull()
  })
})

describe('errors', () => {
  it.each([
    ['preset_not_found', 404, /no longer exists/],
    ['plate_not_found', 404, /not in the project/],
    ['no_active_profiles', 409, /No printer profiles/],
    ['slice_in_progress', 409, /already being sliced/],
    ['object_too_large', 422, /too large/],
    ['invalid_3mf', 422, /could not be read/],
    ['job_not_found', 404, /expired/],
  ])('explains %s', async (code, status, text) => {
    routes['POST /api/jobs/j1/slice'] = () => json(status, { code, message: 'raw' })
    await open()
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(text)
  })

  it('offers re-arrange on plate_does_not_fit and resends with arrange', async () => {
    routes['POST /api/jobs/j1/slice'] = () =>
      json(422, { code: 'plate_does_not_fit', message: 'm', recommendation: 'arrange' })
    await open()
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    const btn = await screen.findByRole('button', {
      name: /Re-arrange automatically \(loses the layout\)/,
    })
    routes['POST /api/jobs/j1/slice'] = () =>
      json(202, { job_id: 'j1', state: 'queued', queue_position: 0 })
    await fireEvent.click(btn)
    await screen.findByText(/Waiting in queue/)
    expect(JSON.parse(fetchMock.mock.calls.at(-1)![1]!.body as string).arrange).toBe(true)
  })
})

describe('progress', () => {
  it('follows events and shows the result', async () => {
    await open()
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    await screen.findByText(/position 2/)
    listener({ type: 'slice.progress', data: { job_id: 'other', state: 'running', percent: 99 } })
    listener({ type: 'slice.progress', data: { job_id: 'j1', state: 'running', percent: 42 } })
    await waitFor(() =>
      expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('42'),
    )
    routes['GET /api/jobs/j1/slice'] = () =>
      json(200, {
        job_id: 'j1',
        state: 'done',
        ok: true,
        metadata: { estimated_time_s: 4500, filament_g: 12.34 },
      })
    listener({ type: 'slice.done', data: { job_id: 'j1', state: 'done', ok: true } })
    await screen.findByText('Slice complete')
    expect(await screen.findByText('1 h 15 min')).toBeTruthy()
    expect(screen.getByText(/12.3 g/)).toBeTruthy()
  })

  it('reports a failed slice', async () => {
    await open()
    await fireEvent.click(screen.getByRole('button', { name: 'Slice' }))
    await screen.findByText(/position/)
    routes['GET /api/jobs/j1/slice'] = () => json(500, {})
    listener({
      type: 'slice.failed',
      data: {
        job_id: 'j1',
        state: 'failed',
        ok: false,
        error: { code: 'e', message: 'Orca crashed' },
      },
    })
    expect((await screen.findByRole('alert')).textContent).toContain('Orca crashed')
  })
})
