/** Types and formatting helpers for the printer status API (`GET /api/printer`). */

export type PrinterState =
  | 'offline'
  | 'startup'
  | 'ready_idle'
  | 'printing'
  | 'paused'
  | 'complete'
  | 'cancelled'
  | 'error'
  | 'shutdown'

export interface Temperature {
  actual: number
  target: number
}

/** Mirrors the backend `PrinterSnapshot`. Progress is a 0..1 fraction; times are seconds. */
export interface PrinterSnapshot {
  state: PrinterState
  connected: boolean
  message: string | null
  file_name: string | null
  progress: number | null
  elapsed_s: number | null
  eta_s: number | null
  current_layer: number | null
  total_layer: number | null
  hotend: Temperature
  bed: Temperature
}

export const stateLabels: Record<PrinterState, string> = {
  offline: 'Offline',
  startup: 'Starting up',
  ready_idle: 'Idle',
  printing: 'Printing',
  paused: 'Paused',
  complete: 'Complete',
  cancelled: 'Cancelled',
  error: 'Error',
  shutdown: 'Shutdown',
}

/** `3725` -> `1h 02m`, `125` -> `2m`, `20` -> `<1m`. Missing/invalid -> `--`. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '--'
  const totalMinutes = Math.floor(seconds / 60)
  if (totalMinutes < 1) return '<1m'
  const h = Math.floor(totalMinutes / 60)
  const m = totalMinutes % 60
  return h > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`
}

/** 0..1 fraction -> whole percent, clamped. Missing -> `null`. */
export function percent(progress: number | null | undefined): number | null {
  if (progress == null || !Number.isFinite(progress)) return null
  return Math.round(Math.min(Math.max(progress, 0), 1) * 100)
}

/** `{actual: 209.6, target: 210}` -> `210° / 210°`. */
export function formatTemp(t: Temperature): string {
  return `${Math.round(t.actual)}° / ${Math.round(t.target)}°`
}

/** Only http(s) URLs are accepted; trailing slashes are dropped. */
export function normalizeMainsailUrl(value: string | null | undefined): string | null {
  const v = value?.trim()
  if (!v) return null
  try {
    const url = new URL(v)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
    return url.href.replace(/\/+$/, '')
  } catch {
    return null
  }
}

/** Mainsail base URL; unknown (null) until the API exposes it. Build-time override for now. */
export function mainsailUrl(): string | null {
  return normalizeMainsailUrl(import.meta.env.VITE_MAINSAIL_URL as string | undefined)
}
