import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { deviceLabel } from '../lib/pushApi'
import NotificationsSection from './NotificationsSection.svelte'

const ENDPOINT = 'https://push.example/abc'
let current: unknown
const fakeSub = () => ({
  endpoint: ENDPOINT,
  toJSON: () => ({ endpoint: ENDPOINT, keys: { p256dh: 'p', auth: 'a' }, expirationTime: null }),
  unsubscribe: vi.fn(async () => {
    current = null
    return true
  }),
})

let pushManager: { getSubscription: ReturnType<typeof vi.fn>; subscribe: ReturnType<typeof vi.fn> }
let permission: NotificationPermission
let requestPermission: ReturnType<typeof vi.fn>
let calls: string[]
let statusSubscribed: boolean
let testBody: unknown

function mockFetch() {
  return vi.fn<typeof fetch>(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input).split('?')[0]}`
    calls.push(key + (init?.body ? ` ${init.body}` : ''))
    const json = (b: unknown) => new Response(JSON.stringify(b))
    switch (key) {
      case 'GET /api/push/vapid-public-key':
        return json({ public_key: 'AQAB' })
      case 'POST /api/push/subscribe':
        return json({ id: '1', subscribed: true })
      case 'DELETE /api/push/subscribe':
        return json({ ok: true })
      case 'GET /api/push/status':
        return json({ subscribed: statusSubscribed, count: statusSubscribed ? 1 : 0 })
      case 'POST /api/push/test':
        return json(testBody)
    }
    throw new Error(`unexpected ${key}`)
  })
}

function setup(opts: { supported?: boolean } = {}) {
  if (opts.supported !== false) {
    vi.stubGlobal('PushManager', class {})
    const N = function () {}
    Object.defineProperty(N, 'permission', { get: () => permission })
    Object.defineProperty(N, 'requestPermission', { get: () => requestPermission })
    vi.stubGlobal('Notification', N)
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { ready: Promise.resolve({ pushManager }) },
    })
  }
  const f = mockFetch()
  return { f, ...render(NotificationsSection, { fetchImpl: f }) }
}

beforeEach(() => {
  localStorage.clear()
  calls = []
  current = null
  statusSubscribed = false
  permission = 'default'
  testBody = { sent: 1, results: [{ ok: true, status: 201, removed: false, error: null }] }
  requestPermission = vi.fn(async () => {
    permission = 'granted'
    return 'granted'
  })
  pushManager = {
    getSubscription: vi.fn(async () => current),
    subscribe: vi.fn(async () => {
      current = fakeSub()
      return current
    }),
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

describe('NotificationsSection', () => {
  it('shows the Home Screen hint when push is unsupported', () => {
    setup({ supported: false })
    expect(screen.getByTestId('notif-hint').textContent).toMatch(/Add to Home Screen/)
    expect(screen.getByTestId('notif-hint').textContent).toMatch(/16\.4/)
    expect(screen.queryByRole('button', { name: /Enable/ })).toBeNull()
  })

  it('enables: permission, subscribe, POST with label', async () => {
    const { f } = setup()
    expect(screen.getByTestId('notif-status').textContent).toBe('Disabled')
    statusSubscribed = true
    await fireEvent.click(screen.getByRole('button', { name: 'Enable notifications' }))
    await waitFor(() => expect(screen.getByTestId('notif-status').textContent).toBe('Enabled'))
    expect(requestPermission).toHaveBeenCalledOnce()
    expect(pushManager.subscribe).toHaveBeenCalledWith(
      expect.objectContaining({ userVisibleOnly: true }),
    )
    const post = calls.find((c) => c.startsWith('POST /api/push/subscribe'))!
    expect(post).toContain(ENDPOINT)
    expect(post).toContain(`"label":"${deviceLabel()}"`)
    expect(f).toHaveBeenCalled()
  })

  it('does not subscribe when permission is denied and explains how to re-enable', async () => {
    requestPermission = vi.fn(async () => {
      permission = 'denied'
      return 'denied'
    })
    setup()
    await fireEvent.click(screen.getByRole('button', { name: 'Enable notifications' }))
    await waitFor(() => expect(screen.getByTestId('notif-status').textContent).toBe('Blocked'))
    expect(screen.getByTestId('notif-blocked').textContent).toMatch(/iOS Settings/)
    expect(pushManager.subscribe).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Enable notifications' })).toBeDisabled()
  })

  it('starts blocked when permission was already denied', () => {
    permission = 'denied'
    setup()
    expect(screen.getByTestId('notif-status').textContent).toBe('Blocked')
  })

  it('starts enabled for an existing subscription and disables with DELETE', async () => {
    permission = 'granted'
    current = fakeSub()
    statusSubscribed = true
    setup()
    await waitFor(() => expect(screen.getByTestId('notif-status').textContent).toBe('Enabled'))
    await fireEvent.click(screen.getByRole('button', { name: 'Disable' }))
    await waitFor(() => expect(screen.getByTestId('notif-status').textContent).toBe('Disabled'))
    expect(
      calls.some((c) => c.startsWith('DELETE /api/push/subscribe') && c.includes(ENDPOINT)),
    ).toBe(true)
    expect(current).toBeNull()
  })

  it('saves per-event toggles', async () => {
    setup()
    await fireEvent.click(screen.getByRole('checkbox', { name: 'Print paused' }))
    expect(JSON.parse(localStorage.getItem('hs.push.prefs')!)).toMatchObject({
      paused: false,
      complete: true,
    })
    expect(screen.getByRole('checkbox', { name: 'Print paused' })).not.toBeChecked()
  })

  it('sends a test and shows success and failure', async () => {
    permission = 'granted'
    current = fakeSub()
    statusSubscribed = true
    setup()
    await waitFor(() => screen.getByRole('button', { name: 'Send test' }))
    await fireEvent.click(screen.getByRole('button', { name: 'Send test' }))
    await waitFor(() => expect(screen.getByTestId('test-result').textContent).toMatch(/sent/))
    expect(calls.find((c) => c.startsWith('POST /api/push/test'))).toContain(ENDPOINT)

    testBody = { sent: 0, results: [{ ok: false, status: 410, removed: true, error: 'gone' }] }
    await fireEvent.click(screen.getByRole('button', { name: 'Send test' }))
    await waitFor(() =>
      expect(screen.getByTestId('test-result').textContent).toMatch(/Test failed: gone/),
    )
  })
})
