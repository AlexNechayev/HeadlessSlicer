/** Client for `/api/profiles`: active set, bundle import preview and activation. */

export interface PresetSummary {
  name: string
  system_name: string
}

export interface PrinterSummary extends PresetSummary {
  vendor: string | null
  default_bed_type: string | null
}

export interface ActiveProfiles {
  set_id: string | null
  activated_at: string | null
  printer: PrinterSummary | null
  processes: PresetSummary[]
  filaments: PresetSummary[]
}

export interface PresetRef {
  type: string
  name: string
}

export interface KeyChange {
  key: string
  old: unknown
  new: unknown
  old_set_by: string | null
  new_set_by: string | null
}

export interface PresetChange {
  type: string
  name: string
  keys: KeyChange[]
}

export interface ImportPreview {
  id: string
  printer: PrinterSummary
  processes: PresetSummary[]
  filaments: PresetSummary[]
  warnings: string[]
  diff: { added: PresetRef[]; removed: PresetRef[]; changed: PresetChange[] }
  active_set_id: string | null
}

export class ProfileApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status = 0,
  ) {
    super(message)
  }
}

const MESSAGES: Record<string, string> = {
  invalid_bundle:
    'This file is not a valid OrcaSlicer preset bundle. Export it with File → Export → Export Preset Bundle and pick the .orca_printer file.',
  invalid_vendor:
    'The vendor zip could not be used. Zip the vendor folder (the <Vendor>.json file and the <Vendor> folder) and try again.',
  unresolved_inheritance:
    'Some presets inherit from a vendor profile that was not found. Add the vendor folder as a zip next to the bundle.',
  unsafe_archive: 'The archive contains unsafe paths and was rejected.',
  limit_exceeded: 'The file is too large to import.',
  not_found: 'This import is no longer available. Pick the bundle again.',
}

const FALLBACK = 'Something went wrong. Please try again.'
const NETWORK = 'Could not reach the server. Check your connection.'

type Fetch = typeof fetch
const defaultFetch: Fetch = (...a) => fetch(...a)

async function request<T>(fetchImpl: Fetch, path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetchImpl(path, { cache: 'no-store', ...init })
  } catch {
    throw new ProfileApiError('network', NETWORK)
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const code = typeof body?.code === 'string' ? body.code : 'unknown'
    throw new ProfileApiError(code, MESSAGES[code] ?? body?.message ?? FALLBACK, res.status)
  }
  return body as T
}

export const getActiveProfiles = (fetchImpl: Fetch = defaultFetch) =>
  request<ActiveProfiles>(fetchImpl, '/api/profiles')

export function importBundle(bundle: File, vendor: File | null, fetchImpl: Fetch = defaultFetch) {
  const form = new FormData()
  form.append('bundle', bundle, bundle.name)
  if (vendor) form.append('vendor', vendor, vendor.name)
  return request<ImportPreview>(fetchImpl, '/api/profiles/import', { method: 'POST', body: form })
}

export const activateImport = (id: string, fetchImpl: Fetch = defaultFetch) =>
  request<ActiveProfiles>(fetchImpl, `/api/profiles/import/${encodeURIComponent(id)}/activate`, {
    method: 'POST',
  })
