/** Client for `POST /api/jobs/{id}/print` (HS-33) and shared print-start error text (HS-34). */
import type { PrinterState } from './printer'

export interface Confirmed {
  bed_clear: boolean
  filament_loaded: boolean
  plate_ok: boolean
}

export interface PrintRequest {
  filament_name?: string
  quality_name?: string
  model_name?: string
  confirmed: Confirmed
}

/** Printer details the backend attaches to busy/offline/error failures. */
export interface ErrorPrinter {
  state?: PrinterState
  progress?: number | null
  eta_s?: number | null
}

/** Any start failure. HS-39's re-print submit should throw this too, so the checklist can explain it. */
export class PrintApiError extends Error {
  constructor(
    public code: string,
    message = '',
    public status = 0,
    public printer?: ErrorPrinter,
    public filename?: string,
  ) {
    super(message)
  }
}

export async function startPrint(
  jobId: string,
  body: PrintRequest,
  fetchImpl: typeof fetch = (...a) => fetch(...a),
): Promise<{ started: true; filename: string }> {
  let res: Response
  try {
    res = await fetchImpl(`/api/jobs/${encodeURIComponent(jobId)}/print`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    throw new PrintApiError('network', 'Could not reach the server. Check your connection.')
  }
  const json = (await res.json().catch(() => null)) as Record<string, unknown> | null
  if (!res.ok) {
    const b = ((json?.detail as Record<string, unknown> | undefined) ?? json ?? {}) as {
      code?: string
      message?: string
      printer?: ErrorPrinter
      filename?: string
    }
    throw new PrintApiError(b.code ?? 'unknown', b.message ?? '', res.status, b.printer, b.filename)
  }
  return json as { started: true; filename: string }
}

/** Plain-language text per error code. Busy/offline details are rendered by the checklist itself. */
export function printErrorMessage(e: PrintApiError): string {
  switch (e.code) {
    case 'checklist_incomplete':
      return 'Please tick all three checks before starting.'
    case 'job_not_found':
      return 'This job no longer exists. Upload the model again.'
    case 'slice_not_found':
    case 'slice_not_ready':
      return 'The slice is not finished yet. Wait for slicing to complete.'
    case 'slice_failed':
      return 'Slicing failed, so there is nothing to print. Go back and slice again.'
    case 'printer_busy':
    case 'print_in_progress':
      return 'The printer is busy with another print.'
    case 'printer_error':
      return `The printer reports an error${e.message ? `: ${e.message}` : ''}. Fix it in Mainsail, then try again.`
    case 'printer_offline':
      return 'The printer is offline. Check that it is powered on and connected, then try again.'
    case 'upload_failed':
      return `The file could not be sent to the printer${e.message ? `: ${e.message}` : ''}. Try again.`
    case 'start_failed':
      return `The file is on the printer; you can start it from History or Mainsail${e.message ? ` (printer said: ${e.message})` : ''}.`
    case 'file_missing':
      return 'The G-code file was deleted from the printer, so it cannot be re-printed.'
    case 'network':
      return e.message
    default:
      return e.message || 'Something went wrong starting the print.'
  }
}
