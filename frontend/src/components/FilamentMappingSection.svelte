<script lang="ts">
  import {
    getActiveMapping,
    getFilamentMapping,
    putMapping,
    type ActiveMapping,
    type FilamentEntry,
    type MappingOverview,
  } from '../lib/filamentMappingApi'

  let {
    fetchImpl = (...a: Parameters<typeof fetch>) => fetch(...a),
  }: { fetchImpl?: typeof fetch } = $props()

  let overview = $state<MappingOverview | null>(null)
  let active = $state<ActiveMapping | null>(null)
  let loading = $state(true)
  let loadError = $state<string | null>(null)
  let draft = $state<Record<string, string>>({})
  let busy = $state<string | null>(null)
  let error = $state<string | null>(null)

  /** The value the dropdown starts with: the saved preset, else the best suggestion. */
  const initial = (f: FilamentEntry) =>
    f.mapping && !f.mapping.stale ? f.mapping.preset : (f.suggestions[0]?.preset ?? '')
  const saved = (f: FilamentEntry) => (f.mapping && !f.mapping.stale ? f.mapping.preset : '')
  const label = (f: FilamentEntry) =>
    [f.vendor, f.name].filter(Boolean).join(' ') || `Filament ${f.filament_id ?? ''}`.trim()

  const unmappedActive = $derived(
    active != null && active.reachable && active.spool_id != null && !active.mapped,
  )

  async function load() {
    try {
      const [o, a] = await Promise.all([
        getFilamentMapping(fetchImpl),
        getActiveMapping(fetchImpl).catch(() => null),
      ])
      overview = o
      active = a
      draft = Object.fromEntries(o.filaments.map((f) => [f.key, initial(f)]))
      loadError = null
    } catch (e) {
      loadError = (e as Error).message
    } finally {
      loading = false
    }
  }

  $effect(() => {
    void load()
  })

  async function save(f: FilamentEntry, preset: string | null) {
    busy = f.key
    error = null
    try {
      await putMapping(f.key, preset, fetchImpl)
      await load()
    } catch (e) {
      error = (e as Error).message
    } finally {
      busy = null
    }
  }
</script>

<section class="section" aria-labelledby="mapping-heading">
  <h2 id="mapping-heading">Filament mapping</h2>
  <div class="card">
    {#if loading}
      <p class="muted">Loading…</p>
    {:else if loadError || !overview}
      <p class="result error" role="alert">{loadError ?? 'Could not load the mapping.'}</p>
    {:else if !overview.configured}
      <p class="muted">Connect a printer above to read filaments from Spoolman.</p>
    {:else if !overview.reachable}
      <p class="result error" role="alert">
        Spoolman is not reachable{overview.error ? `: ${overview.error}` : ''}.
      </p>
    {:else if !overview.has_profiles}
      <p class="muted">Import and activate slicer profiles first, then link your filaments.</p>
    {:else}
      {#if unmappedActive && active}
        <p class="banner" role="status" data-testid="unmapped-banner">
          {#if active.stale}
            The saved preset for the active spool ({active.stale_preset}) is no longer in your
            profiles.
          {:else}
            The active spool has no Orca filament preset yet.
          {/if}
          Pick one below.
        </p>
      {/if}
      {#if error}
        <p class="result error" role="alert">{error}</p>
      {/if}
      {#each overview.filaments as f (f.key)}
        {@const current = draft[f.key] ?? ''}
        {@const suggested = !f.mapping && f.suggestions[0]?.preset === current}
        <div class="item" data-testid="filament-{f.key}">
          <div class="title">
            <span
              class="swatch"
              style:background={f.color_hex ? `#${f.color_hex}` : 'transparent'}
              aria-hidden="true"
            ></span>
            <span>
              <strong>{label(f)}</strong>
              <small>
                {f.material ?? ''}{f.spool_count > 1 ? ` · ${f.spool_count} spools` : ''}
              </small>
            </span>
          </div>
          {#if f.mapping?.stale}
            <p class="warn">Was "{f.mapping.preset}", which is not in the active profiles.</p>
          {/if}
          <label>
            <span class="sr">Orca filament preset for {label(f)}</span>
            <select
              aria-label="Orca preset for {label(f)}"
              value={current}
              onchange={(e) => (draft[f.key] = e.currentTarget.value)}
            >
              <option value="">Not mapped</option>
              {#each overview.presets as p (p)}
                <option value={p}>{p}</option>
              {/each}
            </select>
          </label>
          {#if suggested}
            <p class="muted">Suggested, not saved yet.</p>
          {/if}
          <div class="actions">
            {#if current && current !== saved(f)}
              <button
                type="button"
                class="primary"
                disabled={busy !== null}
                onclick={() => save(f, current)}
              >
                {suggested ? 'Use suggestion' : 'Save'}
              </button>
            {/if}
            {#if f.mapping}
              <button
                type="button"
                class="secondary"
                disabled={busy !== null}
                onclick={() => save(f, null)}
              >
                Clear
              </button>
            {/if}
          </div>
        </div>
      {:else}
        <p class="muted">No spools found in Spoolman.</p>
      {/each}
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

  p {
    margin: 0;
    line-height: 1.4;
  }

  .muted,
  small {
    font-weight: 400;
    color: var(--text-secondary);
  }

  small {
    display: block;
  }

  .item {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding-top: 14px;
    border-top: 1px solid var(--separator);
  }

  .item:first-of-type {
    padding-top: 0;
    border-top: 0;
  }

  .title {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .swatch {
    flex: none;
    width: 22px;
    height: 22px;
    border-radius: 50%;
    border: 1px solid var(--separator);
  }

  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }

  select {
    width: 100%;
    min-height: 44px;
    padding: 0 12px;
    border: 1px solid var(--separator);
    border-radius: 10px;
    background: var(--bg);
    color: var(--text);
    font: inherit;
    font-weight: 400;
  }

  select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }

  .actions {
    display: flex;
    gap: 8px;
  }

  .actions button {
    flex: 1;
  }

  .banner,
  .warn {
    padding: 10px 12px;
    border-radius: 10px;
    background: color-mix(in srgb, #f9a825 18%, transparent);
    font-size: 14px;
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
