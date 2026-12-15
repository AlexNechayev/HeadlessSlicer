import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.svelte'
import { Connectivity } from './lib/connectivity.svelte'

const reachableFetch = () => vi.fn<typeof fetch>().mockResolvedValue(new Response(null))
const failingFetch = () => vi.fn<typeof fetch>().mockRejectedValue(new TypeError('Failed to fetch'))

function renderApp(fetchImpl = reachableFetch()) {
  const connectivity = new Connectivity(fetchImpl)
  render(App, { connectivity })
  return connectivity
}

function tabBar() {
  return within(screen.getByRole('navigation', { name: 'Main' }))
}

function pageHeading() {
  return screen.getByRole('heading', { level: 1 })
}

beforeEach(() => {
  history.replaceState(null, '', '/')
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('App tabs', () => {
  it('shows the four tabs in order with accessible names', () => {
    renderApp()

    const links = tabBar().getAllByRole('link')
    expect(links.map((link) => link.textContent?.trim())).toEqual([
      'Import',
      'Printer',
      'History',
      'Settings',
    ])
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '#/import',
      '#/printer',
      '#/history',
      '#/settings',
    ])
  })

  it('opens Import by default and marks it as the current tab', () => {
    renderApp()

    expect(pageHeading()).toHaveTextContent('Import')
    expect(window.location.hash).toBe('#/import')
    expect(tabBar().getByRole('link', { name: 'Import' })).toHaveAttribute('aria-current', 'page')
    expect(tabBar().getByRole('link', { name: 'Printer' })).not.toHaveAttribute('aria-current')
  })

  it('switches page and active tab when a tab is tapped', async () => {
    renderApp()

    await fireEvent.click(tabBar().getByRole('link', { name: 'Printer' }))

    await waitFor(() => expect(pageHeading()).toHaveTextContent('Printer'))
    expect(window.location.hash).toBe('#/printer')
    expect(tabBar().getByRole('link', { name: 'Printer' })).toHaveAttribute('aria-current', 'page')
    expect(tabBar().getByRole('link', { name: 'Import' })).not.toHaveAttribute('aria-current')
    expect(document.title).toBe('Printer · HeadlessSlicer')
  })

  it('renders the page for a deep link', () => {
    history.replaceState(null, '', '/#/history')
    renderApp()

    expect(pageHeading()).toHaveTextContent('History')
    expect(tabBar().getByRole('link', { name: 'History' })).toHaveAttribute('aria-current', 'page')
  })

  it('follows hash changes such as the Back button', async () => {
    renderApp()

    window.location.hash = '#/settings'
    await waitFor(() => expect(pageHeading()).toHaveTextContent('Settings'))

    window.location.hash = '#/history'
    await waitFor(() => expect(pageHeading()).toHaveTextContent('History'))
  })

  it('redirects an unknown route to Import', () => {
    history.replaceState(null, '', '/#/nope')
    renderApp()

    expect(pageHeading()).toHaveTextContent('Import')
    expect(window.location.hash).toBe('#/import')
  })
})

describe('App offline state', () => {
  it('probes the server on start without leaving the shell', async () => {
    const fetchImpl = reachableFetch()
    renderApp(fetchImpl)

    await waitFor(() => expect(fetchImpl).toHaveBeenCalledWith('/api/health', expect.anything()))
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()
    expect(screen.queryByText('Server unreachable')).not.toBeInTheDocument()
  })

  it('shows Server unreachable with Retry when the server cannot be reached', async () => {
    renderApp(failingFetch())

    expect(await screen.findByRole('heading', { name: 'Server unreachable' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()
  })

  it('returns to the app when Retry reaches the server', async () => {
    const fetchImpl = failingFetch()
    renderApp(fetchImpl)
    await screen.findByRole('button', { name: 'Retry' })

    fetchImpl.mockResolvedValue(new Response(null))
    await fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(pageHeading()).toHaveTextContent('Import'))
    expect(screen.queryByText('Server unreachable')).not.toBeInTheDocument()
  })

  it('goes offline when the device loses its connection', async () => {
    renderApp()
    await waitFor(() => expect(pageHeading()).toHaveTextContent('Import'))

    window.dispatchEvent(new Event('offline'))

    expect(await screen.findByRole('heading', { name: 'Server unreachable' })).toBeInTheDocument()
  })
})
