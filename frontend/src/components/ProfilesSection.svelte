<script lang="ts">
  import { defaultsStore, type BrimMode, type SupportMode } from '../lib/defaults.svelte'
  import {
    activateImport,
    getActiveProfiles,
    importBundle,
    type ActiveProfiles,
    type ImportPreview,
  } from '../lib/profilesApi'

  let {
    fetchImpl = (...a: Parameters<typeof fetch>) => fetch(...a),
  }: { fetchImpl?: typeof fetch } = $props()

  let active = $state<ActiveProfiles | null>(null)
  let loading = $state(true)
  let loadError = $state<string | null>(null)
  let bundle = $state<File | null>(null)
  let vendor = $state<File | null>(null)
  let preview = $state<ImportPreview | null>(null)
  let busy = $state<'import' | 'activate' | null>(null)
  let error = $state<string | null>(null)
  let notice = $state<string | null>(null)

  let quality = $state(defaultsStore.processName ?? '')
  let supports = $state<string>(defaultsStore.overrides.supports ?? '')
  let brim = $state<string>(defaultsStore.overrides.brim ?? '')
  let infill = $state<number | string | null>(defaultsStore.overrides.infill)
  let defaultsMsg = $state<string | null>(null)

  const hasSet = $derived(active?.set_id != null)
  const changeCount = $derived(
    preview ? preview.diff.changed.reduce((n, c) => n + c.keys.length, 0) : 0,
  )

  $effect(() => {
    getActiveProfiles(fetchImpl)
      .then((a) => (active = a))
      .catch((e: Error) => (loadError = e.message))
      .finally(() => (loading = false))
  })

  const fmt = (v: unknown) =>
    v === null || v === undefined ? '(not set)' : typeof v === 'string' ? v : JSON.stringify(v)

  function pick(event: Event, which: 'bundle' | 'vendor') {
    const file = (event.currentTarget as HTMLInputElement).files?.[0] ?? null
    if (which === 'bundle') bundle = file
    else vendor = file
    preview = null
    error = null
    notice = null
  }

  async function runImport() {
    if (!bundle) return
    busy = 'import'
    error = null
    notice = null
    try {
      preview = await importBundle(bundle, vendor, fetchImpl)
    } catch (e) {
      preview = null
      error = (e as Error).message
    } finally {
      busy = null
    }
  }

  async function activate() {
    if (!preview) return
    busy = 'activate'
    error = null
    try {
      active = await activateImport(preview.id, fetchImpl)
      notice = 'Profiles activated.'
      preview = null
      bundle = null
      vendor = null
      if (!active.processes.some((p) => p.name === quality)) quality = ''
    } catch (e) {
      error = (e as Error).message
    } finally {
      busy = null
    }
  }

  function saveDefaults(event: Event) {
    event.preventDefault()
    const n = infill === null || String(infill).trim() === '' ? null : Number(infill)
    if (n !== null && (!Number.isInteger(n) || n < 0 || n > 100)) {
      defaultsMsg = 'Infill must be a whole number from 0 to 100.'
      return
    }
    defaultsStore.set({
      processName: quality || null,
      overrides: {
        supports: (supports || null) as SupportMode | null,
        brim: (brim || null) as BrimMode | null,
        infill: n,
      },
    })
    defaultsMsg = 'Defaults saved.'
  }
</script>

<section class="section" aria-labelledby="profiles-heading">
  <h2 id="profiles-heading">Slicer profiles</h2>
  <div class="card">
    {#if loading}
      <p class="muted">Loading…</p>
    {:else if loadError}
      <p class="result error" role="alert">{loadError}</p>
    {:else if hasSet && active}
      <div class="active" data-testid="active-profiles">
        <p class="row"><span class="label">Printer</span> {active.printer?.name}</p>
        <p class="row">
          <span class="label">Process</span>
          {active.processes.map((p) => p.name).join(', ') || 'none'}
        </p>
        <p class="row">
          <span class="label">Filament</span>
          {active.filaments.map((p) => p.name).join(', ') || 'none'}
        </p>
      </div>
    {:else}
      <div class="empty">
        <p><strong>No profiles yet.</strong> Slicing needs your OrcaSlicer presets.</p>
        <p class="muted">
          In OrcaSlicer choose File → Export → Export Preset Bundle, then pick the
          <code>.orca_printer</code> file below. If your presets inherit from a vendor profile, you may
          also need to add the vendor folder as a zip.
        </p>
      </div>
    {/if}

    <label>
      Preset bundle
      <input
        type="file"
        accept=".orca_printer"
        aria-label="Preset bundle"
        onchange={(e) => pick(e, 'bundle')}
      />
    </label>
    <label>
      Vendor folder zip <small>(optional)</small>
      <input
        type="file"
        accept=".zip"
        aria-label="Vendor zip"
        onchange={(e) => pick(e, 'vendor')}
      />
    </label>
    <button type="button" class="secondary" onclick={runImport} disabled={!bundle || busy !== null}>
      {busy === 'import' ? 'Importing…' : 'Import and review'}
    </button>

    {#if error}
      <p class="result error" role="alert">{error}</p>
    {/if}
    {#if notice}
      <p class="result ok" role="status">{notice}</p>
    {/if}

    {#if preview}
      <div class="preview" data-testid="preview">
        <h3>Review import</h3>
        <p class="row"><span class="label">Printer</span> {preview.printer.name}</p>
        <p class="row">
          <span class="label">Process</span>
          {preview.processes.map((p) => p.name).join(', ')}
        </p>
        <p class="row">
          <span class="label">Filament</span>
          {preview.filaments.map((p) => p.name).join(', ')}
        </p>

        {#if preview.warnings.length}
          <ul class="warnings" aria-label="Warnings">
            {#each preview.warnings as w (w)}
              <li>{w}</li>
            {/each}
          </ul>
        {/if}

        <details>
          <summary>Added ({preview.diff.added.length})</summary>
          <ul>
            {#each preview.diff.added as p (p.type + p.name)}
              <li>{p.name} <small>{p.type}</small></li>
            {:else}
              <li class="muted">Nothing added</li>
            {/each}
          </ul>
        </details>
        <details>
          <summary>Removed ({preview.diff.removed.length})</summary>
          <ul>
            {#each preview.diff.removed as p (p.type + p.name)}
              <li>{p.name} <small>{p.type}</small></li>
            {:else}
              <li class="muted">Nothing removed</li>
            {/each}
          </ul>
        </details>
        <details>
          <summary>Changed ({changeCount})</summary>
          {#each preview.diff.changed as c (c.type + c.name)}
            <h4>{c.name} <small>{c.type}</small></h4>
            <ul>
              {#each c.keys as k (k.key)}
                <li>
                  <code>{k.key}</code>: {fmt(k.old)} → {fmt(k.new)}
                  {#if k.new_set_by}<small>set by {k.new_set_by}</small>{/if}
                </li>
              {/each}
            </ul>
          {:else}
            <p class="muted">No changes</p>
          {/each}
        </details>

        <button type="button" class="primary" onclick={activate} disabled={busy !== null}>
          {busy === 'activate' ? 'Activating…' : 'Activate'}
        </button>
      </div>
    {/if}

    {#if hasSet && active}
      <form class="defaults" novalidate onsubmit={saveDefaults}>
        <h3>Defaults for new jobs</h3>
        <label>
          Quality preset
          <select bind:value={quality}>
            <option value="">First available</option>
            {#each active.processes as p (p.name)}
              <option value={p.name}>{p.name}</option>
            {/each}
          </select>
        </label>
        <label>
          Supports
          <select bind:value={supports}>
            <option value="">Keep profile value</option>
            <option value="off">Off</option>
            <option value="normal">Normal</option>
            <option value="tree">Tree</option>
          </select>
        </label>
        <label>
          Brim
          <select bind:value={brim}>
            <option value="">Keep profile value</option>
            <option value="off">Off</option>
            <option value="auto">Auto</option>
            <option value="outer">Outer only</option>
          </select>
        </label>
        <label>
          Infill %
          <input
            type="number"
            inputmode="numeric"
            min="0"
            max="100"
            placeholder="Keep profile value"
            bind:value={infill}
          />
        </label>
        {#if defaultsMsg}
          <p class="result" role="status">{defaultsMsg}</p>
        {/if}
        <button type="submit" class="primary">Save defaults</button>
      </form>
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

  .card {
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding: 16px;
    border-radius: 12px;
    background: var(--surface);
  }

  h3 {
    margin: 0;
    font-size: 16px;
  }

  h4 {
    margin: 8px 0 0;
    font-size: 14px;
  }

  p {
    margin: 0;
    line-height: 1.4;
  }

  .muted,
  small {
    font-weight: 400;
    color: var(--text-secondary);
  }

  .row {
    display: flex;
    gap: 8px;
  }

  .label {
    min-width: 64px;
    color: var(--text-secondary);
  }

  .empty,
  .preview,
  .defaults {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .preview,
  .defaults {
    padding-top: 14px;
    border-top: 1px solid var(--separator);
  }

  label {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 15px;
    font-weight: 600;
  }

  input,
  select {
    min-height: 44px;
    padding: 0 12px;
    border: 1px solid var(--separator);
    border-radius: 10px;
    background: var(--bg);
    color: var(--text);
    font: inherit;
    font-weight: 400;
  }

  input[type='file'] {
    padding: 10px 12px;
  }

  input:focus-visible,
  select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }

  .warnings {
    margin: 0;
    padding: 10px 12px 10px 28px;
    border-radius: 10px;
    background: color-mix(in srgb, #f9a825 18%, transparent);
    font-size: 14px;
  }

  details {
    border-radius: 10px;
    background: var(--bg);
    padding: 10px 12px;
  }

  summary {
    cursor: pointer;
    font-weight: 600;
    min-height: 24px;
  }

  details ul {
    margin: 8px 0 0;
    padding-left: 18px;
    font-size: 14px;
    overflow-wrap: anywhere;
  }

  code {
    font-size: 13px;
    overflow-wrap: anywhere;
  }

  .result {
    font-size: 15px;
  }

  .result.ok {
    color: #1f8a4c;
  }

  .result.error {
    color: #c62828;
  }

  button {
    min-height: 44px;
    border: 0;
    border-radius: 10px;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }

  button:disabled {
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
