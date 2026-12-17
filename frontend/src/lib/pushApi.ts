import { normalizePrefs, PREFS_CACHE, PREFS_KEY, type PushPrefs } from './pushPayload'

type Fetch = typeof fetch

export interface PushStatus {
  subscribed: boolean
  count: number
}
export interface TestResult {
  sent: number
  results: { ok: boolean; status: number | null; removed: boolean; error: string | null }[]
}

const LS_PREFS = 'hs.push.prefs'
const LS_ENDPOINT = 'hs.push.endpoint'

async function call<T>(f: Fetch, path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await f(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    let detail = `${res.status}`
    try {
      const j = await res.json()
      if (typeof j?.detail === 'string') detail = j.detail
    } catch {
      /* keep the status */
    }
    throw new Error(detail)
  }
  return (await res.json()) as T
}

export const getVapidKey = (f: Fetch) =>
  call<{ public_key: string }>(f, '/api/push/vapid-public-key').then((r) => r.public_key)
export const getStatus = (f: Fetch, endpoint: string) =>
  call<PushStatus>(f, `/api/push/status?endpoint=${encodeURIComponent(endpoint)}`)
export const postSubscription = (f: Fetch, sub: unknown, label: string) =>
  call<{ id: string; subscribed: boolean }>(f, '/api/push/subscribe', 'POST', {
    ...(sub as object),
    label,
  })
export const deleteSubscription = (f: Fetch, endpoint: string) =>
  call<unknown>(f, '/api/push/subscribe', 'DELETE', { endpoint })
export const sendTest = (f: Fetch, endpoint: string) =>
  call<TestResult>(f, '/api/push/test', 'POST', { endpoint })

export function urlBase64ToUint8Array(b64: string): Uint8Array<ArrayBuffer> {
  const padded = (b64 + '='.repeat((4 - (b64.length % 4)) % 4))
    .replace(/-/g, '+')
    .replace(/_/g, '/')
  const raw = atob(padded)
  const out = new Uint8Array(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

// TODO: per-event toggles are client-side only; the server does not filter by kind yet.
export function loadPrefs(): PushPrefs {
  try {
    return normalizePrefs(JSON.parse(localStorage.getItem(LS_PREFS) ?? 'null'))
  } catch {
    return normalizePrefs(null)
  }
}

export async function savePrefs(prefs: PushPrefs): Promise<void> {
  localStorage.setItem(LS_PREFS, JSON.stringify(prefs))
  // Mirror for the service worker, which has no localStorage.
  try {
    if (typeof caches !== 'undefined') {
      const c = await caches.open(PREFS_CACHE)
      await c.put(PREFS_KEY, new Response(JSON.stringify(prefs)))
    }
  } catch {
    /* best effort */
  }
}

export const rememberEndpoint = (e: string | null) =>
  e ? localStorage.setItem(LS_ENDPOINT, e) : localStorage.removeItem(LS_ENDPOINT)
export const lastEndpoint = () => localStorage.getItem(LS_ENDPOINT)

export function deviceLabel(ua: string = navigator.userAgent): string {
  if (/iPad/.test(ua)) return 'iPad'
  if (/iPhone|iPod/.test(ua)) return 'iPhone'
  if (/Android/.test(ua)) return 'Android'
  if (/Macintosh/.test(ua)) return 'Mac'
  return 'Browser'
}

export function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean }
  return (
    nav.standalone === true || window.matchMedia?.('(display-mode: standalone)').matches === true
  )
}

export const pushSupported = () =>
  'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window

// One subscribe at a time: overlapping pushManager.subscribe() calls can create duplicate
// subscriptions (found in the HS-05 spike).
let inflight: Promise<PushSubscription> | null = null
export function subscribe(f: Fetch): Promise<PushSubscription> {
  inflight ??= doSubscribe(f).finally(() => {
    inflight = null
  })
  return inflight
}

async function doSubscribe(f: Fetch): Promise<PushSubscription> {
  const reg = await navigator.serviceWorker.ready
  let sub = await reg.pushManager.getSubscription()
  if (!sub) {
    const key = await getVapidKey(f)
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(key),
    })
  }
  await postSubscription(f, sub.toJSON(), deviceLabel())
  rememberEndpoint(sub.endpoint)
  return sub
}

export async function unsubscribe(f: Fetch): Promise<void> {
  const reg = await navigator.serviceWorker.ready
  const sub = await reg.pushManager.getSubscription()
  if (sub) {
    await deleteSubscription(f, sub.endpoint).catch(() => {})
    await sub.unsubscribe()
  }
  rememberEndpoint(null)
}

/** On app start: if permission is granted, make sure the backend knows the current endpoint. */
export async function resyncSubscription(f: Fetch): Promise<void> {
  if (!pushSupported() || Notification.permission !== 'granted') return
  const reg = await navigator.serviceWorker.ready
  const sub = await reg.pushManager.getSubscription()
  if (!sub) return
  const status = await getStatus(f, sub.endpoint)
  if (!status.subscribed || lastEndpoint() !== sub.endpoint) {
    await subscribe(f)
  }
}
