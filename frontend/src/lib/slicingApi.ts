/** Client for profiles, the active spool and the slice job endpoints (HS-27). */

export interface Preset {
  name: string
  system_name?: string
}

export interface ActiveProfiles {
  set_id: string | null
  printer: (Preset & { default_bed_type?: string | null }) | null
  processes: Preset[]
  filaments: Preset[]
}

export interface Spool {
  filament_name: string | null
  vendor: string | null
  material: string | null
  color_hex: string | null
  remaining_weight: number | null
}

export interface SpoolState {
  configured: boolean
  reachable: boolean
  spool: Spool | null
}

export type SupportMode = 'off' | 'normal' | 'tree'
export type BrimMode = 'off' | 'auto' | 'outer'

export interface Overrides {
  supports: SupportMode
  brim: BrimMode
  infill: number
}

export interface SliceRequest {
  file_id: string
  plate?: number
  process: string
  filament: string
  overrides: Overrides
  arrange?: boolean
}

export interface SliceMetadata {
  estimated_time_s?: number
  estimated_time?: string
  filament_g?: number
  filament_mm?: number
  layer_height?: number
  layer_count?: number
}

export interface SliceStatus {
  job_id: string
  state: 'queued' | 'running' | 'done' | 'failed'
  queue_position?: number | null
  stage?: string | null
  percent?: number | null
  ok?: boolean | null
  metadata?: SliceMetadata | null
  warnings?: string[]
  error?: { code: string; message: string } | null
  elapsed_s?: number | null
  log_tail?: string | null
  gcode_url?: string | null
  log_url?: string | null
  thumbnail_url?: string | null
}

export class SliceApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status = 0,
    public recommendation?: string,
  ) {
    super(message)
  }
}

export const INFILL_PRESETS = [10, 15, 20, 30, 50, 100] as const
export const BUILTIN_OVERRIDES: Overrides = { supports: 'off', brim: 'auto', infill: 15 }

async function request<T>(url: string, init?: RequestInit, fetchImpl: typeof fetch = fetch) {
  let res: Response
  try {
    res = await fetchImpl(url, init)
  } catch {
    throw new SliceApiError('network', 'Could not reach the server. Check your connection.')
  }
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null
  if (!res.ok) {
    // FastAPI may wrap the error body in `detail`.
    const b = ((body?.detail as Record<string, unknown> | undefined) ?? body ?? {}) as {
      code?: string
      message?: string
      recommendation?: string
    }
    throw new SliceApiError(b.code ?? 'unknown', b.message ?? '', res.status, b.recommendation)
  }
  return body as T
}

export const getProfiles = (f?: typeof fetch) =>
  request<ActiveProfiles>('/api/profiles', undefined, f)

export const getActiveSpool = (f?: typeof fetch) =>
  request<SpoolState>('/api/spool/active', undefined, f)

export const getSliceStatus = (jobId: string, f?: typeof fetch) =>
  request<SliceStatus>(`/api/jobs/${encodeURIComponent(jobId)}/slice`, undefined, f)

export const submitSlice = (jobId: string, body: SliceRequest, f?: typeof fetch) =>
  request<{ job_id: string; state: SliceStatus['state']; queue_position: number | null }>(
    `/api/jobs/${encodeURIComponent(jobId)}/slice`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    },
    f,
  )

/** Plain-language text for each slice error code. */
export function errorMessage(e: SliceApiError): string {
  switch (e.code) {
    case 'job_not_found':
      return 'This upload has expired. Go back to Import and upload the model again.'
    case 'file_not_found':
      return 'That file is no longer part of this upload. Upload the model again.'
    case 'preset_not_found':
      return 'The chosen filament or quality preset no longer exists. Pick another one.'
    case 'plate_not_found':
      return 'That plate is not in the project. Pick another plate.'
    case 'no_active_profiles':
      return 'No printer profiles are active yet. Import them in Settings first.'
    case 'slice_in_progress':
      return 'This job is already being sliced. Wait for it to finish.'
    case 'unsupported_file':
      return 'This file type cannot be sliced. Choose another file.'
    case 'object_too_large':
      return 'The model is too large for the print bed. Scale it down in your slicer and upload it again.'
    case 'plate_does_not_fit':
      return 'The objects on this plate do not fit the print bed.'
    case 'invalid_3mf':
      return 'This 3MF file could not be read. Re-export it and try again.'
    case 'invalid_machine_profile':
      return 'The active printer profile is invalid. Re-import your profiles in Settings.'
    case 'network':
      return e.message
    default:
      return e.message || 'Slicing could not be started. Please try again.'
  }
}

const words = (s: string) =>
  s
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean)

/** Picks the filament preset that best matches the loaded spool, or null. */
export function matchFilament(spool: Spool | null, presets: Preset[]): string | null {
  if (!spool) return null
  const material = (spool.material ?? '').toLowerCase()
  const wanted = new Set(words(`${spool.vendor ?? ''} ${spool.filament_name ?? ''}`))
  let best: { name: string; score: number } | null = null
  for (const p of presets) {
    const have = words(p.name)
    if (material && !have.includes(material)) continue
    const score = have.filter((w) => wanted.has(w)).length
    if (score > 0 && (!best || score > best.score)) best = { name: p.name, score }
  }
  return best?.name ?? null
}

export interface JobDefaults {
  quality?: string
  overrides?: Partial<Overrides>
}

/**
 * Saved defaults (HS-17) from localStorage. Read defensively: a missing or malformed
 * value falls back to the built-ins.
 */
export function loadDefaults(): JobDefaults {
  try {
    const raw = JSON.parse(localStorage.getItem('headlessslicer.defaults') ?? 'null')
    if (!raw || typeof raw !== 'object') return {}
    const o = raw.overrides ?? {}
    const out: JobDefaults = {}
    if (typeof raw.quality === 'string') out.quality = raw.quality
    out.overrides = {}
    if (['off', 'normal', 'tree'].includes(o.supports)) out.overrides.supports = o.supports
    if (['off', 'auto', 'outer'].includes(o.brim)) out.overrides.brim = o.brim
    if (Number.isInteger(o.infill) && o.infill >= 0 && o.infill <= 100)
      out.overrides.infill = o.infill
    return out
  } catch {
    return {}
  }
}

export function formatDuration(s: number): string {
  const m = Math.round(s / 60)
  const h = Math.floor(m / 60)
  return h ? `${h} h ${m % 60} min` : `${m} min`
}
