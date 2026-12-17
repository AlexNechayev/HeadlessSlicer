import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import FilamentMappingSection from './FilamentMappingSection.svelte'

type Body = Record<string, unknown>

const entry = (over: Body = {}) => ({
  key: 'spoolman:10',
  filament_id: 10,
  vendor: 'Prusament',
  name: 'Galaxy Black',
  material: 'PLA',
  color_hex: '1A1A1A',
  spool_count: 2,
  mapping: null,
  suggestions: [{ preset: 'Prusament PLA', score: 80 }],
  ...over,
})

const overview = (over: Body = {}) => ({
  configured: true,
  reachable: true,
  error: null,
  has_profiles: true,
  presets: ['Generic PLA', 'Prusament PLA'],
  mappings: [],
  filaments: [entry()],
  ...over,
})

const active = (over: Body = {}) => ({
  configured: true,
  reachable: true,
  error: null,
  has_profiles: true,
  spool_id: 1,
  filament_key: 'spoolman:10',
  mapped: false,
  stale: false,
  preset: null,
  stale_preset: null,
  suggestions: [],
  ...over,
})

function mockFetch(state: { overview: Body; active: Body }) {
  return vi.fn<typeof fetch>(async (input, init) => {
    const method = init?.method ?? 'GET'
    if (method === 'PUT') {
      const b = JSON.parse(String(init?.body))
      const mapped = b.preset !== null
      state.overview = overview({
        filaments: [
          entry({
            mapping: mapped ? { key: b.key, preset: b.preset, stale: false } : null,
            suggestions: mapped ? [] : entry().suggestions,
          }),
        ],
      })
      state.active = active({ mapped, preset: b.preset })
      return new Response(JSON.stringify({ key: b.key, mapping: null }))
    }
    if (String(input) === '/api/filament-mapping')
      return new Response(JSON.stringify(state.overview))
    if (String(input) === '/api/filament-mapping/active')
      return new Response(JSON.stringify(state.active))
    throw new Error(`unexpected ${method} ${String(input)}`)
  })
}

const select = () =>
  screen.getByLabelText('Orca preset for Prusament Galaxy Black') as HTMLSelectElement

describe('FilamentMappingSection', () => {
  it('preselects the suggestion without saving, saves on Use suggestion', async () => {
    const f = mockFetch({ overview: overview(), active: active() })
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    await screen.findByText('Prusament Galaxy Black')
    expect(select().value).toBe('Prusament PLA')
    expect(screen.getByText('2 spools', { exact: false })).toBeTruthy()
    expect(f.mock.calls.some((c) => c[1]?.method === 'PUT')).toBe(false)
    expect(screen.getByTestId('unmapped-banner')).toBeTruthy()

    await fireEvent.click(screen.getByRole('button', { name: 'Use suggestion' }))
    await waitFor(() => expect(screen.queryByTestId('unmapped-banner')).toBeNull())
    const put = f.mock.calls.find((c) => c[1]?.method === 'PUT')!
    expect(JSON.parse(String(put[1]!.body))).toEqual({
      key: 'spoolman:10',
      preset: 'Prusament PLA',
    })
    expect(screen.getByRole('button', { name: 'Clear' })).toBeTruthy()
  })

  it('saves a manual choice and clears it', async () => {
    const f = mockFetch({
      overview: overview({ filaments: [entry({ suggestions: [] })] }),
      active: active(),
    })
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    await screen.findByText('Prusament Galaxy Black')
    expect(select().value).toBe('')
    await fireEvent.change(select(), { target: { value: 'Generic PLA' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByRole('button', { name: 'Clear' })
    expect(select().value).toBe('Generic PLA')
    await fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull())
    const bodies = f.mock.calls
      .filter((c) => c[1]?.method === 'PUT')
      .map((c) => JSON.parse(String(c[1]!.body)))
    expect(bodies.map((b) => b.preset)).toEqual(['Generic PLA', null])
  })

  it('warns about a stale mapping', async () => {
    const stale = entry({ mapping: { key: 'spoolman:10', preset: 'Old', stale: true } })
    const f = mockFetch({
      overview: overview({ filaments: [stale] }),
      active: active({ stale: true, stale_preset: 'Old' }),
    })
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    await screen.findByText(/Was "Old"/)
    expect(screen.getByTestId('unmapped-banner').textContent).toContain('no longer')
    expect(select().value).toBe('Prusament PLA')
  })

  it('hides the banner when the active spool is mapped', async () => {
    const f = mockFetch({
      overview: overview({
        filaments: [
          entry({
            mapping: { key: 'spoolman:10', preset: 'Generic PLA', stale: false },
            suggestions: [],
          }),
        ],
      }),
      active: active({ mapped: true, preset: 'Generic PLA' }),
    })
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    await screen.findByText('Prusament Galaxy Black')
    expect(select().value).toBe('Generic PLA')
    expect(screen.queryByTestId('unmapped-banner')).toBeNull()
  })

  it.each([
    [{ configured: false, reachable: false }, /Connect a printer/],
    [{ reachable: false, error: 'timeout' }, /not reachable: timeout/],
    [{ has_profiles: false, presets: [] }, /Import and activate slicer profiles/],
    [{ filaments: [] }, /No spools found/],
  ])('shows a graceful state %#', async (over, text) => {
    const f = mockFetch({ overview: overview(over), active: active() })
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    await screen.findByText(text)
  })

  it('shows a load error', async () => {
    const f = vi.fn<typeof fetch>(async () => new Response('{}', { status: 500 }))
    render(FilamentMappingSection, { props: { fetchImpl: f } })
    expect((await screen.findByRole('alert')).textContent).toContain('500')
  })
})
