/** Client for `/api/history` (HS-38) and the re-print endpoint (HS-39). */
import { PrintApiError, type Confirmed, type ErrorPrinter } from './printApi'

export type HistoryStatus = 'completed' | 'cancelled' | 'error' | 'in_progress' | 'interrupted'
export type HistorySource = 'all' | 'headlessslicer'

export interface HistoryJob {
  id: string
  file_name: string
  display_name: string
  status: HistoryStatus
  start_time: number
  end_time: number | null
  print_duration: number
  total_duration: number
  filament_used_mm: number
  filament_used_g: number | null
  thumbnail_url: string | null
  file_exists: boolean
}

export interface HistoryMetadata {
  slicer: string | null
  slicer_version: string | null
  layer_height: number | null
  layer_count: number | null
  object_height: number | null
  estimated_time: number | null
  filament_name: string | null
  filament_type: string | null
  filament_weight_total_g: number | null
  size: number | null
}

export interface HistoryDetail extends HistoryJob {
  metadata: HistoryMetadata
}

export interface HistoryPage {
  jobs: HistoryJob[]
  total: number
  limit: number
  offset: number
}

export interface HistoryTotals {
  total_jobs?: number
  total_print_time?: number
  total_filament_used?: number
}

export class HistoryApiError extends Error {
  constructor(
    public code: string,
    message = '',
    public status = 0,
  ) {
    super(message)
  }
}

type Fetch = typeof fetch
const defaultFetch: Fetch = (...a) => fetch(...a)

async function getJson<T>(url: string, fetchImpl: Fetch): Promise<T> {
  let res: Response
  try {
    res = await fetchImpl(url)
  } catch {
    throw new HistoryApiError('network', 'Could not reach the server.')
  }
  const json = (await res.json().catch(() => null)) as Record<string, unknown> | null
  if (!res.ok) {
    throw new HistoryApiError(
      String(json?.code ?? 'unknown'),
      String(json?.message ?? ''),
      res.status,
    )
  }
  return json as T
}

export const listHistory = (
  p: { limit?: number; offset?: number; source?: HistorySource },
  fetchImpl: Fetch = defaultFetch,
) =>
  getJson<HistoryPage>(
    `/api/history?limit=${p.limit ?? 50}&offset=${p.offset ?? 0}&source=${p.source ?? 'all'}`,
    fetchImpl,
  )

export const getHistoryJob = (id: string, fetchImpl: Fetch = defaultFetch) =>
  getJson<HistoryDetail>(`/api/history/${encodeURIComponent(id)}`, fetchImpl)

export const getHistoryTotals = (fetchImpl: Fetch = defaultFetch) =>
  getJson<HistoryTotals>('/api/history/totals', fetchImpl)

/** Starts a past job's file again. Throws `PrintApiError` so the checklist can explain it. */
export async function reprintJob(
  id: string,
  confirmed: Confirmed,
  fetchImpl: Fetch = defaultFetch,
): Promise<{ started: true; filename: string }> {
  let res: Response
  try {
    res = await fetchImpl(`/api/history/${encodeURIComponent(id)}/reprint`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ confirmed }),
    })
  } catch {
    throw new PrintApiError('network', 'Could not reach the server. Check your connection.')
  }
  const json = (await res.json().catch(() => null)) as {
    code?: string
    message?: string
    printer?: ErrorPrinter
    filename?: string
  } | null
  if (!res.ok) {
    throw new PrintApiError(
      json?.code ?? 'unknown',
      json?.message ?? '',
      res.status,
      json?.printer,
      json?.filename,
    )
  }
  return json as unknown as { started: true; filename: string }
}

export function historyErrorMessage(e: unknown): string {
  if (e instanceof HistoryApiError) {
    if (e.code === 'printer_offline')
      return 'The printer is offline. Check that it is powered on and connected.'
    if (e.code === 'network') return 'Could not reach the server. Check your connection.'
    return e.message || 'Could not load history.'
  }
  return 'Could not load history.'
}

export function isOfflineError(e: unknown): boolean {
  return e instanceof HistoryApiError && (e.code === 'printer_offline' || e.code === 'network')
}
