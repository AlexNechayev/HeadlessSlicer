export type Status = 'ok' | 'warn' | 'error'

export interface Connectivity {
  status: Status
  configured: boolean
  reachable: boolean
  latency_ms: number | null
  error: string | null
  detail: string | null
}

export interface SliceLog {
  job_id: string
  finished_at: string
  ok: boolean
  error_code: string | null
  error: string | null
  tail: string[]
  log_url: string | null
}

export interface Diagnostics {
  generated_at: string
  app: { version: string; schema_version: number | null; uptime_s: number }
  orca: { status: Status; version: string | null; source: string | null }
  worker: {
    status: Status
    volume_ok: boolean
    running: boolean
    busy_job: string | null
    heartbeat_age_s: number | null
    error: string | null
  }
  moonraker: Connectivity
  spoolman: Connectivity
  printables: Connectivity
  storage: {
    status: Status
    total_bytes: number | null
    used_bytes: number | null
    free_bytes: number | null
    jobs_count: number | null
    jobs_bytes: number | null
    error: string | null
  }
  push: {
    status: Status
    subscriptions: number | null
    vapid_configured: boolean
    error: string | null
  }
  logs: SliceLog[]
  logs_error: string | null
}

export async function fetchDiagnostics(f: typeof fetch, logs = 10): Promise<Diagnostics> {
  const res = await f(`/api/diagnostics?logs=${logs}`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as Diagnostics
}

export function formatBytes(n: number | null): string {
  if (n === null) return 'n/a'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${i === 0 ? v : v.toFixed(1)} ${units[i]}`
}

export function formatUptime(s: number): string {
  if (s < 60) return `${Math.floor(s)}s`
  if (s < 3600) return `${Math.floor(s / 60)}m`
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`
}

/** Hide where the printer lives: URLs, IP addresses and local hostnames (with or without port). */
export function redact(text: string): string {
  return text
    .replace(/[a-z][a-z0-9+.-]*:\/\/\S+/gi, '<url>')
    .replace(/\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b/g, '<ip>')
    .replace(/\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}\b/gi, '<ip>')
    .replace(
      /\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:home\.arpa|lan|local|home|internal|localdomain|ts\.net)(?::\d+)?\b/gi,
      '<host>',
    )
    .replace(/\b(?:localhost|[a-z0-9-]+):\d{4,5}\b/gi, '<host>')
}

function connLine(name: string, c: Connectivity): string {
  const state = !c.configured
    ? 'not configured'
    : c.reachable
      ? `reachable${c.latency_ms !== null ? ` (${c.latency_ms} ms)` : ''}`
      : `unreachable${c.error ? `: ${c.error}` : ''}`
  return `${name}: ${state}${c.detail ? `, ${c.detail}` : ''}`
}

/** A plain-text report that is safe to paste into an issue. */
export function summarize(d: Diagnostics, appUrl = ''): string {
  const lines = [
    `HeadlessSlicer diagnostics (${d.generated_at})`,
    `App: ${d.app.version}, schema ${d.app.schema_version ?? 'n/a'}, up ${formatUptime(d.app.uptime_s)}`,
    `Orca: ${d.orca.version ?? 'unknown'}${d.orca.source ? ` (${d.orca.source})` : ''}`,
    `Slicer worker: ${d.worker.running ? 'running' : 'not running'}${d.worker.busy_job ? ', busy' : ''}${d.worker.error ? `: ${d.worker.error}` : ''}; volume ${d.worker.volume_ok ? 'ok' : 'NOT accessible'}`,
    connLine('Moonraker', d.moonraker),
    connLine('Spoolman', d.spoolman),
    connLine('Printables', d.printables),
    `Storage: ${formatBytes(d.storage.used_bytes)} used, ${formatBytes(d.storage.free_bytes)} free of ${formatBytes(d.storage.total_bytes)}; ${d.storage.jobs_count ?? 'n/a'} jobs, ${formatBytes(d.storage.jobs_bytes)}`,
    `Push: ${d.push.subscriptions ?? 'n/a'} subscriptions, VAPID ${d.push.vapid_configured ? 'configured' : 'missing'}`,
    '',
    `Last ${d.logs.length} slices:`,
  ]
  for (const l of d.logs) {
    lines.push(
      `- ${l.job_id.slice(0, 8)} ${l.finished_at} ${l.ok ? 'ok' : `FAILED ${l.error_code ?? ''} ${l.error ?? ''}`.trim()}`,
    )
    if (!l.ok) for (const t of l.tail.slice(-5)) lines.push(`    ${t}`)
  }
  let out = lines.join('\n')
  if (appUrl) out = out.split(appUrl).join('<url>')
  return redact(out)
}
