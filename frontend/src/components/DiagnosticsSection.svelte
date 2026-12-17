<script lang="ts">
  import {
    fetchDiagnostics,
    formatBytes,
    formatUptime,
    summarize,
    type Connectivity,
    type Diagnostics,
    type Status,
  } from '../lib/diagnostics'

  let {
    fetchImpl = (...a: Parameters<typeof fetch>) => fetch(...a),
    copyImpl = (text: string) => navigator.clipboard.writeText(text),
  }: { fetchImpl?: typeof fetch; copyImpl?: (text: string) => Promise<void> } = $props()

  let data = $state<Diagnostics | null>(null)
  let loading = $state(false)
  let error = $state<string | null>(null)
  let copied = $state<'ok' | 'failed' | null>(null)
  let open = $state<Record<string, boolean>>({})

  async function load() {
    loading = true
    error = null
    try {
      data = await fetchDiagnostics(fetchImpl)
    } catch (e) {
      error = `Could not load diagnostics: ${(e as Error).message}`
    } finally {
      loading = false
    }
  }

  $effect(() => {
    void load()
  })

  async function copy() {
    if (!data) return
    try {
      await copyImpl(summarize(data, window.location.origin))
      copied = 'ok'
    } catch {
      copied = 'failed'
    }
  }

  function conn(c: Connectivity): string {
    if (!c.configured) return c.error ?? 'Not configured'
    if (!c.reachable) return c.error ?? 'Unreachable'
    return `Reachable${c.latency_ms !== null ? `, ${c.latency_ms} ms` : ''}`
  }

  const rows = $derived.by((): { key: string; label: string; status: Status; text: string }[] => {
    const d = data
    if (!d) return []
    return [
      {
        key: 'app',
        label: 'App',
        status: 'ok',
        text: `v${d.app.version}, schema ${d.app.schema_version ?? 'n/a'}, up ${formatUptime(d.app.uptime_s)}`,
      },
      {
        key: 'orca',
        label: 'Orca (pinned)',
        status: d.orca.status,
        text: d.orca.version ?? 'Unknown version',
      },
      {
        key: 'worker',
        label: 'Slicer worker',
        status: d.worker.status,
        text: d.worker.running
          ? d.worker.busy_job
            ? 'Running, slicing'
            : 'Running, idle'
          : (d.worker.error ?? 'Not running'),
      },
      { key: 'moonraker', label: 'Moonraker', status: d.moonraker.status, text: conn(d.moonraker) },
      { key: 'spoolman', label: 'Spoolman', status: d.spoolman.status, text: conn(d.spoolman) },
      {
        key: 'printables',
        label: 'Printables',
        status: d.printables.status,
        text: conn(d.printables),
      },
      {
        key: 'storage',
        label: 'Storage',
        status: d.storage.status,
        text: d.storage.error
          ? d.storage.error
          : `${formatBytes(d.storage.free_bytes)} free of ${formatBytes(d.storage.total_bytes)}; ${d.storage.jobs_count ?? 0} cached jobs, ${formatBytes(d.storage.jobs_bytes)}`,
      },
      {
        key: 'push',
        label: 'Push',
        status: d.push.status,
        text:
          d.push.error ??
          `${d.push.subscriptions ?? 0} subscribed, VAPID ${d.push.vapid_configured ? 'configured' : 'missing'}`,
      },
    ]
  })

  const time = (iso: string) => new Date(iso).toLocaleString()
</script>

<section class="section" aria-labelledby="diag-title">
  <h2 id="diag-title">Diagnostics</h2>
  <div class="card">
    {#if error}<p class="result error" role="alert">{error}</p>{/if}

    {#if data}
      <ul class="status-list" data-testid="diag-status">
        {#each rows as row (row.key)}
          <li data-testid="diag-{row.key}">
            <span class="dot {row.status}" role="img" aria-label={row.status}></span>
            <span class="label">{row.label}</span>
            <span class="value">{row.text}</span>
          </li>
        {/each}
      </ul>

      <h3>Last slices</h3>
      {#if data.logs_error}<p class="result error">{data.logs_error}</p>{/if}
      {#if data.logs.length === 0}
        <p class="hint">No slices yet.</p>
      {:else}
        <ul class="logs" data-testid="diag-logs">
          {#each data.logs as l (l.job_id)}
            <li>
              <button
                type="button"
                class="log-head"
                aria-expanded={!!open[l.job_id]}
                onclick={() => (open[l.job_id] = !open[l.job_id])}
              >
                <span class="dot {l.ok ? 'ok' : 'error'}" aria-hidden="true"></span>
                <span class="log-main">
                  <span class="log-title">
                    {l.ok ? 'Sliced' : (l.error_code ?? 'Failed')} · {l.job_id.slice(0, 8)}
                  </span>
                  <span class="hint">{time(l.finished_at)}</span>
                </span>
              </button>
              {#if open[l.job_id]}
                <div class="log-body">
                  {#if l.error}<p class="result error">{l.error}</p>{/if}
                  {#if l.tail.length}
                    <pre>{l.tail.join('\n')}</pre>
                  {:else}
                    <p class="hint">No log output recorded.</p>
                  {/if}
                  {#if l.log_url}
                    <a href={l.log_url} target="_blank" rel="noopener">Open full log</a>
                  {/if}
                </div>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    {:else if loading}
      <p class="hint">Loading...</p>
    {/if}

    <div class="actions">
      <button type="button" class="secondary" onclick={load} disabled={loading}>
        {loading ? 'Checking...' : 'Refresh'}
      </button>
      <button type="button" class="primary" onclick={copy} disabled={!data}>
        Copy diagnostics
      </button>
    </div>
    {#if copied === 'ok'}
      <p class="result ok" role="status">
        Copied. Printer addresses and URLs are replaced with placeholders.
      </p>
    {:else if copied === 'failed'}
      <p class="result error" role="status">Could not copy to the clipboard.</p>
    {/if}
  </div>
</section>

<style>
  .section h2 {
    margin: 0 0 8px 16px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--text-secondary);
  }

  h3 {
    margin: 4px 0 0;
    font-size: 15px;
    font-weight: 600;
  }

  .card {
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding: 16px;
    border-radius: 12px;
    background: var(--surface);
  }

  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }

  .status-list li {
    display: grid;
    grid-template-columns: 12px minmax(0, 1fr);
    column-gap: 10px;
    padding: 8px 0;
    border-bottom: 1px solid var(--separator);
    font-size: 15px;
  }

  .status-list li:last-child {
    border-bottom: 0;
  }

  .status-list .dot {
    grid-row: 1 / span 2;
    margin-top: 5px;
  }

  .label {
    font-weight: 600;
  }

  .value {
    color: var(--text-secondary);
    font-size: 14px;
    overflow-wrap: anywhere;
  }

  .dot {
    width: 12px;
    height: 12px;
    border-radius: 50%;
    flex: none;
    background: var(--text-secondary);
  }

  .dot.ok {
    background: #1f8a4c;
  }

  .dot.warn {
    background: #e0a100;
  }

  .dot.error {
    background: #c62828;
  }

  .hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
  }

  .result {
    margin: 0;
    font-size: 14px;
    line-height: 1.4;
  }

  .result.ok {
    color: #1f8a4c;
  }

  .result.error {
    color: #c62828;
  }

  .log-head {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    min-height: 44px;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .log-main {
    display: flex;
    flex-direction: column;
  }

  .log-title {
    font-size: 15px;
    font-weight: 600;
  }

  .log-body {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0 0 12px 22px;
  }

  pre {
    margin: 0;
    padding: 10px;
    max-height: 220px;
    overflow: auto;
    border-radius: 8px;
    background: var(--separator);
    font-size: 12px;
    line-height: 1.4;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  a {
    color: var(--accent);
    font-size: 14px;
  }

  .actions {
    display: flex;
    gap: 10px;
  }

  .actions button {
    flex: 1;
    min-height: 44px;
    border: 0;
    border-radius: 10px;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }

  .actions button:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .primary {
    background: var(--accent);
    color: var(--on-accent);
  }

  .secondary {
    background: var(--separator);
    color: var(--text);
  }
</style>
