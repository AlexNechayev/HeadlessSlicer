/** Pure helpers shared by the service worker and the page for push notifications. */

export type PushKind = 'complete' | 'error' | 'cancelled' | 'paused'
export const PUSH_KINDS: PushKind[] = ['complete', 'error', 'cancelled', 'paused']
export type PushPrefs = Record<PushKind, boolean>
export const DEFAULT_PREFS: PushPrefs = {
  complete: true,
  error: true,
  cancelled: true,
  paused: true,
}

/** The service worker cannot read localStorage, so the page mirrors prefs into this cache entry. */
export const PREFS_CACHE = 'hs-push-prefs'
export const PREFS_KEY = '/__push-prefs'

export interface ParsedPush {
  title: string
  body: string
  url: string
  tag: string | undefined
  icon: string | undefined
  kind: PushKind | null
}

const DEFAULT_URL = '/#/printer'

const str = (v: unknown): string | undefined => (typeof v === 'string' && v ? v : undefined)

function asKind(v: unknown): PushKind | null {
  return PUSH_KINDS.includes(v as PushKind) ? (v as PushKind) : null
}

/** Parse a push payload without ever throwing; text and garbage still produce a notification. */
export function parsePushPayload(raw: string | null | undefined): ParsedPush {
  let msg: Record<string, unknown> = {}
  let text = ''
  if (raw) {
    try {
      const parsed: unknown = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        msg = parsed as Record<string, unknown>
      } else {
        text = String(parsed)
      }
    } catch {
      text = raw
    }
  }
  const data = msg.data && typeof msg.data === 'object' ? (msg.data as Record<string, unknown>) : {}
  // The backend does not put `kind` in the payload yet; its `data.state` has the same values
  // for the four events (complete/error/cancelled/paused).
  const kind = asKind(msg.kind) ?? asKind(data.kind) ?? asKind(data.state)
  return {
    title: str(msg.title) ?? 'HeadlessSlicer',
    body: str(msg.body) ?? text,
    url: str(msg.url) ?? str(data.url) ?? DEFAULT_URL,
    tag: str(msg.tag),
    icon: str(msg.icon),
    kind,
  }
}

export function normalizePrefs(raw: unknown): PushPrefs {
  const out = { ...DEFAULT_PREFS }
  if (raw && typeof raw === 'object') {
    for (const k of PUSH_KINDS) {
      const v = (raw as Record<string, unknown>)[k]
      if (typeof v === 'boolean') out[k] = v
    }
  }
  return out
}

/** Unknown kinds are always shown: dropping a push risks Safari revoking the subscription. */
export function shouldShow(kind: PushKind | null, prefs: PushPrefs): boolean {
  return kind === null || prefs[kind]
}
