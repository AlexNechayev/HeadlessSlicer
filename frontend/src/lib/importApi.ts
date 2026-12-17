/** Client for the upload and Printables-resolve endpoints. */

export interface Plate {
  index: number
  name: string | null
  thumbnail: string | null
  objects: number | null
}

export interface ModelFile {
  id: string
  name: string
  archive: string | null
  path: string
  type: string
  size: number
  supported: boolean
  reason_code: string | null
  reason: string | null
  three_mf: { objects: number; instances: number; plates: Plate[]; is_project: boolean } | null
}

export interface UploadResult {
  job_id: string
  files: ModelFile[]
  ignored: string[]
}

export interface PrintablesFile {
  id: string
  name: string
  category: string | null
  type: string | null
  size_bytes: number | null
  preview_url: string | null
}

export interface PrintablesModel {
  id: string
  name: string
  url: string
  author: { name: string; handle: string | null } | null
  license: { name: string; abbreviation: string | null } | null
  preview_url: string | null
  images: string[]
  files: PrintablesFile[]
}

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public filename?: string,
    public status = 0,
  ) {
    super(message)
  }
}

const FALLBACK = 'Something went wrong. Please try again.'

function toError(status: number, body: unknown): ApiError {
  const b = (body ?? {}) as { code?: string; message?: string; filename?: string }
  return new ApiError(b.code ?? 'unknown', b.message ?? FALLBACK, b.filename, status)
}

export function uploadFiles(
  files: File[],
  onProgress: (fraction: number) => void,
  makeXhr: () => XMLHttpRequest = () => new XMLHttpRequest(),
): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = makeXhr()
    const form = new FormData()
    for (const f of files) form.append('files', f, f.name)
    xhr.open('POST', '/api/uploads')
    xhr.responseType = 'text'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) onProgress(e.loaded / e.total)
    }
    xhr.onerror = () =>
      reject(new ApiError('network', 'Could not reach the server. Check your connection.'))
    xhr.ontimeout = xhr.onerror
    xhr.onload = () => {
      let body: unknown = null
      try {
        body = JSON.parse(xhr.responseText)
      } catch {
        /* non-JSON error body */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as UploadResult)
      else reject(toError(xhr.status, body))
    }
    xhr.send(form)
  })
}

export async function resolvePrintables(
  input: string,
  fetchImpl: typeof fetch = fetch,
): Promise<PrintablesModel> {
  let res: Response
  try {
    res = await fetchImpl(`/api/printables/resolve?url=${encodeURIComponent(input)}`)
  } catch {
    throw new ApiError('network', 'Could not reach the server. Check your connection.')
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) throw toError(res.status, body)
  return body as PrintablesModel
}

export function formatSize(bytes: number | null | undefined): string {
  if (bytes == null) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
