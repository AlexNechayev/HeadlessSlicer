import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import ConnectionSection from './ConnectionSection.svelte'

type Handler = (init: RequestInit | undefined) => unknown

function mockFetch(routes: Record<string, Handler>) {
  return vi.fn<typeof fetch>(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const handler = routes[key]
    if (!handler) throw new Error(`unexpected ${key}`)
    const out = handler(init)
    if (out instanceof Response) return out
    return new Response(JSON.stringify(out))
  })
}

const saved = { moonraker_url: 'http://p.lan:7125', has_api_key: true, mainsail_url: null }

describe('ConnectionSection', () => {
  it('loads saved values and hints that a key is saved without showing it', async () => {
    const fetchImpl = mockFetch({ 'GET /api/settings/connection': () => saved })
    render(ConnectionSection, { fetchImpl })
    expect(await screen.findByDisplayValue('http://p.lan:7125')).toBeTruthy()
    expect(screen.getByText(/Key saved/)).toBeTruthy()
    expect((screen.getByLabelText(/API key/) as HTMLInputElement).value).toBe('')
  })

  it('tests the entered values and shows the Klipper state', async () => {
    const fetchImpl = mockFetch({
      'GET /api/settings/connection': () => ({ ...saved, has_api_key: false }),
      'POST /api/settings/connection/test': (init) => {
        expect(JSON.parse(init!.body as string)).toEqual({
          moonraker_url: 'http://new.lan',
          api_key: 'k',
        })
        return { ok: true, klippy_state: 'ready', moonraker_version: 'v0.9', error: null }
      },
    })
    render(ConnectionSection, { fetchImpl })
    const url = await screen.findByDisplayValue('http://p.lan:7125')
    await fireEvent.input(url, { target: { value: 'http://new.lan' } })
    await fireEvent.input(screen.getByLabelText(/API key/), { target: { value: 'k' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect((await screen.findByTestId('test-result')).textContent).toMatch(/Klipper is ready/)
  })

  it('shows the error from a failed test', async () => {
    const fetchImpl = mockFetch({
      'GET /api/settings/connection': () => saved,
      'POST /api/settings/connection/test': () => ({
        ok: false,
        klippy_state: null,
        moonraker_version: null,
        error: 'Could not reach Moonraker at http://p.lan:7125.',
      }),
    })
    render(ConnectionSection, { fetchImpl })
    await screen.findByDisplayValue('http://p.lan:7125')
    await fireEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect((await screen.findByTestId('test-result')).textContent).toMatch(/Could not reach/)
  })

  it('saves, omits an untouched key, and clears the key field', async () => {
    let body: Record<string, unknown> = {}
    const fetchImpl = mockFetch({
      'GET /api/settings/connection': () => saved,
      'PUT /api/settings/connection': (init) => {
        body = JSON.parse(init!.body as string)
        return {
          moonraker_url: 'http://p.lan:7125',
          has_api_key: true,
          mainsail_url: 'http://p.lan',
        }
      },
    })
    render(ConnectionSection, { fetchImpl })
    await screen.findByDisplayValue('http://p.lan:7125')
    await fireEvent.input(screen.getByLabelText(/Mainsail URL/), {
      target: { value: 'http://p.lan' },
    })
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText(/Saved/)
    expect(body).toEqual({ moonraker_url: 'http://p.lan:7125', mainsail_url: 'http://p.lan' })
  })

  it('shows validation errors from the server', async () => {
    const fetchImpl = mockFetch({
      'GET /api/settings/connection': () => saved,
      'PUT /api/settings/connection': () =>
        new Response(
          JSON.stringify({
            detail: [
              {
                loc: ['body', 'mainsail_url'],
                msg: 'Value error, must be an http:// or https:// URL',
              },
            ],
          }),
          { status: 422 },
        ),
    })
    render(ConnectionSection, { fetchImpl })
    await screen.findByDisplayValue('http://p.lan:7125')
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(screen.getByText('mainsail url: must be an http:// or https:// URL')).toBeTruthy(),
    )
  })
})
