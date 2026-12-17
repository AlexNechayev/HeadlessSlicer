/** Client for `/api/filament-mapping`: Spoolman filament to Orca filament preset (HS-31). */

export interface Suggestion {
  preset: string
  score: number
}

export interface Mapping {
  key: string
  preset: string
  /** The preset is no longer in the active profile set. */
  stale: boolean
}

export interface FilamentEntry {
  key: string
  filament_id: number | null
  vendor: string | null
  name: string | null
  material: string | null
  color_hex: string | null
  spool_count: number
  mapping: Mapping | null
  /** Only for filaments without a valid mapping, best first. */
  suggestions: Suggestion[]
}

export interface MappingOverview {
  configured: boolean
  reachable: boolean
  error: string | null
  has_profiles: boolean
  presets: string[]
  mappings: Mapping[]
  filaments: FilamentEntry[]
}

export interface ActiveMapping {
  configured: boolean
  reachable: boolean
  error: string | null
  has_profiles: boolean
  spool_id: number | null
  filament_key: string | null
  mapped: boolean
  stale: boolean
  /** The valid mapped preset; null when unmapped or stale. */
  preset: string | null
  stale_preset: string | null
  suggestions: Suggestion[]
}

async function request<T>(
  path: string,
  init: RequestInit | undefined,
  f: typeof fetch,
): Promise<T> {
  const res = await f(path, init)
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.message ?? `Request failed (${res.status})`)
  return body as T
}

export const getFilamentMapping = (f: typeof fetch = (...a) => fetch(...a)) =>
  request<MappingOverview>('/api/filament-mapping', undefined, f)

export const getActiveMapping = (f: typeof fetch = (...a) => fetch(...a)) =>
  request<ActiveMapping>('/api/filament-mapping/active', undefined, f)

/** Set the mapping for a Spoolman filament key, or clear it with `preset: null`. */
export const putMapping = (
  key: string,
  preset: string | null,
  f: typeof fetch = (...a) => fetch(...a),
) =>
  request<{ key: string; mapping: Mapping | null }>(
    '/api/filament-mapping',
    {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ key, preset }),
    },
    f,
  )
