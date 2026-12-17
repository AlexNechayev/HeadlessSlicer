/** Client for `/api/settings/connection`. The API key is write-only: the server never returns it. */

export interface ConnectionSettings {
  moonraker_url: string | null
  has_api_key: boolean
  mainsail_url: string | null
}

export interface ConnectionUpdate {
  moonraker_url: string
  /** Omit to keep the saved key; empty string removes it. */
  api_key?: string
  mainsail_url: string | null
}

export interface ConnectionTestResult {
  ok: boolean
  klippy_state: string | null
  moonraker_version: string | null
  error: string | null
}

type Fetch = typeof fetch

const URL_BASE = '/api/settings/connection'

async function failure(response: Response): Promise<Error> {
  try {
    const body = await response.json()
    const detail = body?.detail
    if (Array.isArray(detail) && detail[0]?.msg) {
      const field = String(detail[0].loc?.at(-1) ?? '').replace(/_/g, ' ')
      return new Error(
        `${field ? field + ': ' : ''}${String(detail[0].msg).replace(/^Value error, /, '')}`,
      )
    }
    if (typeof detail === 'string') return new Error(detail)
  } catch {
    // fall through
  }
  return new Error(`Request failed (${response.status})`)
}

async function send<T>(fetchImpl: Fetch, method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetchImpl(path, {
    method,
    cache: 'no-store',
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw await failure(response)
  return (await response.json()) as T
}

export const getConnection = (fetchImpl: Fetch = (...a) => fetch(...a)) =>
  send<ConnectionSettings>(fetchImpl, 'GET', URL_BASE)

export const saveConnection = (
  update: ConnectionUpdate,
  fetchImpl: Fetch = (...a) => fetch(...a),
) => send<ConnectionSettings>(fetchImpl, 'PUT', URL_BASE, update)

/** Tests the entered values; an empty URL/key falls back to the saved ones server-side. */
export const testConnection = (
  values: { moonraker_url?: string; api_key?: string },
  fetchImpl: Fetch = (...a) => fetch(...a),
) => send<ConnectionTestResult>(fetchImpl, 'POST', `${URL_BASE}/test`, values)
