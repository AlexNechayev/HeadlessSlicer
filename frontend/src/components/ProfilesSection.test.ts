import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULTS_KEY, defaultsStore } from '../lib/defaults.svelte'
import { loadDefaults } from '../lib/slicingApi'
import ProfilesSection from './ProfilesSection.svelte'

type Handler = (init: RequestInit | undefined) => unknown

function mockFetch(routes: Record<string, Handler>) {
  return vi.fn<typeof fetch>(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const handler = routes[key]
    if (!handler) throw new Error(`unexpected ${key}`)
    const out = handler(init)
    return out instanceof Response ? out : new Response(JSON.stringify(out))
  })
}

const preset = (name: string) => ({ name, system_name: 'sys' })
const printer = { ...preset('Voron 2.4'), vendor: 'Voron', default_bed_type: null }
const none = { set_id: null, activated_at: null, printer: null, processes: [], filaments: [] }
const activeSet = {
  set_id: 's1',
  activated_at: 'now',
  printer,
  processes: [preset('0.20mm Standard'), preset('0.12mm Fine')],
  filaments: [preset('Generic PLA')],
}
const previewBody = {
  id: 'imp1',
  printer,
  processes: activeSet.processes,
  filaments: activeSet.filaments,
  warnings: ['G-code thumbnails are off'],
  diff: {
    added: [{ type: 'filament', name: 'Generic PLA' }],
    removed: [{ type: 'process', name: 'Old' }],
    changed: [
      {
        type: 'process',
        name: '0.20mm Standard',
        keys: [
          {
            key: 'layer_height',
            old: '0.2',
            new: '0.25',
            old_set_by: null,
            new_set_by: 'My process',
          },
        ],
      },
    ],
  },
  active_set_id: null,
}

const bundleFile = () => new File(['x'], 'b.orca_printer')

async function pickAndImport() {
  await fireEvent.change(screen.getByLabelText('Preset bundle'), {
    target: { files: [bundleFile()] },
  })
  await fireEvent.click(screen.getByRole('button', { name: 'Import and review' }))
}

beforeEach(() => {
  localStorage.clear()
  defaultsStore.reload()
})

describe('ProfilesSection', () => {
  it('shows an empty state explaining the export', async () => {
    render(ProfilesSection, { fetchImpl: mockFetch({ 'GET /api/profiles': () => none }) })
    expect(await screen.findByText(/Export Preset Bundle/)).toBeTruthy()
    expect(screen.getByText(/vendor folder as a zip/)).toBeTruthy()
    expect(screen.queryByText('Defaults for new jobs')).toBeNull()
  })

  it('shows the active set', async () => {
    render(ProfilesSection, { fetchImpl: mockFetch({ 'GET /api/profiles': () => activeSet }) })
    const box = await screen.findByTestId('active-profiles')
    expect(box.textContent).toContain('Voron 2.4')
    expect(box.textContent).toContain('0.20mm Standard, 0.12mm Fine')
    expect(box.textContent).toContain('Generic PLA')
  })

  it('uploads a bundle and shows warnings and the diff', async () => {
    const fetchImpl = mockFetch({
      'GET /api/profiles': () => none,
      'POST /api/profiles/import': (init) => {
        const form = init!.body as FormData
        expect((form.get('bundle') as File).name).toBe('b.orca_printer')
        expect(form.has('vendor')).toBe(false)
        return new Response(JSON.stringify(previewBody), { status: 201 })
      },
    })
    render(ProfilesSection, { fetchImpl })
    await screen.findByText(/Export Preset Bundle/)
    await pickAndImport()
    expect(await screen.findByText('G-code thumbnails are off')).toBeTruthy()
    expect(screen.getByText('Added (1)')).toBeTruthy()
    expect(screen.getByText('Removed (1)')).toBeTruthy()
    expect(screen.getByText('Changed (1)')).toBeTruthy()
    expect(screen.getByText(/0.2 → 0.25/)).toBeTruthy()
    expect(screen.getByText('set by My process')).toBeTruthy()
  })

  it.each([
    ['invalid_bundle', 422, /not a valid OrcaSlicer preset bundle/],
    ['invalid_vendor', 422, /vendor zip could not be used/],
    ['unresolved_inheritance', 422, /vendor folder as a zip/],
    ['unsafe_archive', 400, /unsafe paths/],
    ['limit_exceeded', 413, /too large/],
  ])('explains %s in plain language', async (code, status, text) => {
    const fetchImpl = mockFetch({
      'GET /api/profiles': () => none,
      'POST /api/profiles/import': () =>
        new Response(JSON.stringify({ code, message: 'raw', details: [] }), { status }),
    })
    render(ProfilesSection, { fetchImpl })
    await screen.findByText(/Export Preset Bundle/, { selector: 'p' })
    await pickAndImport()
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toMatch(text)
    expect(alert.textContent).not.toContain('raw')
  })

  it('activates the import and shows the new active set', async () => {
    const fetchImpl = mockFetch({
      'GET /api/profiles': () => none,
      'POST /api/profiles/import': () => new Response(JSON.stringify(previewBody), { status: 201 }),
      'POST /api/profiles/import/imp1/activate': () => activeSet,
    })
    render(ProfilesSection, { fetchImpl })
    await screen.findByText(/Export Preset Bundle/, { selector: 'p' })
    await pickAndImport()
    await fireEvent.click(await screen.findByRole('button', { name: 'Activate' }))
    expect(await screen.findByTestId('active-profiles')).toBeTruthy()
    expect(screen.getByText('Profiles activated.')).toBeTruthy()
    expect(screen.queryByTestId('preview')).toBeNull()
  })

  it('saves the default quality preset and overrides', async () => {
    render(ProfilesSection, { fetchImpl: mockFetch({ 'GET /api/profiles': () => activeSet }) })
    await screen.findByText('Defaults for new jobs')
    await fireEvent.change(screen.getByLabelText('Quality preset'), {
      target: { value: '0.12mm Fine' },
    })
    await fireEvent.change(screen.getByLabelText('Supports'), { target: { value: 'tree' } })
    await fireEvent.change(screen.getByLabelText('Brim'), { target: { value: 'auto' } })
    await fireEvent.input(screen.getByLabelText('Infill %'), { target: { value: '25' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Save defaults' }))
    await waitFor(() => expect(screen.getByText('Defaults saved.')).toBeTruthy())
    const expected = {
      quality: '0.12mm Fine',
      overrides: { supports: 'tree', brim: 'auto', infill: 25 },
    }
    expect(JSON.parse(localStorage.getItem(DEFAULTS_KEY)!)).toEqual(expected)
    expect(DEFAULTS_KEY).toBe('headlessslicer.defaults')
    expect(loadDefaults()).toEqual(expected)
    expect(defaultsStore.quality).toBe('0.12mm Fine')
    expect(defaultsStore.overrides.infill).toBe(25)
  })

  it('rejects an out-of-range infill', async () => {
    render(ProfilesSection, { fetchImpl: mockFetch({ 'GET /api/profiles': () => activeSet }) })
    await screen.findByText('Defaults for new jobs')
    await fireEvent.input(screen.getByLabelText('Infill %'), { target: { value: '150' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Save defaults' }))
    expect(await screen.findByText(/whole number from 0 to 100/)).toBeTruthy()
    expect(localStorage.getItem(DEFAULTS_KEY)).toBeNull()
  })
})
