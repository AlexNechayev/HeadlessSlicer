<script lang="ts">
  import { onMount } from 'svelte'
  import { formatSize, type UploadResult } from '../lib/importApi'
  import { live as appLive, type LiveEvent } from '../lib/ws.svelte'
  import {
    BUILTIN_OVERRIDES,
    INFILL_PRESETS,
    SliceApiError,
    errorMessage,
    formatDuration,
    getActiveSpool,
    getProfiles,
    getSliceStatus,
    loadDefaults,
    matchFilament,
    submitSlice,
    type ActiveProfiles,
    type BrimMode,
    type SliceStatus,
    type Spool,
    type SupportMode,
  } from '../lib/slicingApi'

  let {
    job,
    onclose,
    bus = appLive,
  }: {
    job: UploadResult
    onclose: () => void
    bus?: { subscribe: (l: (e: LiveEvent) => void) => () => void }
  } = $props()

  type Phase = 'loading' | 'noprofiles' | 'form' | 'slicing'

  const supported = $derived(job.files.filter((f) => f.supported))

  let phase = $state<Phase>('loading')
  let profiles = $state<ActiveProfiles | null>(null)
  let spool = $state<Spool | null>(null)
  let loadError = $state('')
  let fileId = $state('')
  let plate = $state(1)
  let filament = $state('')
  let process = $state('')
  let supports = $state<SupportMode>(BUILTIN_OVERRIDES.supports)
  let brim = $state<BrimMode>(BUILTIN_OVERRIDES.brim)
  let infill = $state(BUILTIN_OVERRIDES.infill)
  let submitting = $state(false)
  let error = $state<SliceApiError | null>(null)
  let status = $state<SliceStatus | null>(null)
  let heading: HTMLHeadingElement | undefined = $state()

  const file = $derived(supported.find((f) => f.id === fileId))
  const plates = $derived(file?.three_mf?.plates ?? [])
  const problems = $derived.by(() => {
    const p: string[] = []
    if (!file) p.push('Choose a file to slice.')
    if (!filament) p.push('Choose a filament.')
    if (!process) p.push('Choose a quality preset.')
    if (!Number.isInteger(infill) || infill < 0 || infill > 100)
      p.push('Infill must be between 0 and 100%.')
    return p
  })
  let showProblems = $state(false)

  async function load() {
    phase = 'loading'
    loadError = ''
    try {
      const [p, s] = await Promise.all([
        getProfiles(),
        getActiveSpool().then(
          (x) => x.spool,
          () => null,
        ),
      ])
      profiles = p
      spool = s
    } catch (e) {
      loadError = e instanceof SliceApiError ? errorMessage(e) : 'Could not load profiles.'
      return
    }
    if (!profiles.set_id || !profiles.processes.length || !profiles.filaments.length) {
      phase = 'noprofiles'
      return
    }
    const d = loadDefaults()
    supports = d.overrides?.supports ?? supports
    brim = d.overrides?.brim ?? brim
    infill = d.overrides?.infill ?? infill
    process =
      profiles.processes.find((x) => x.name === d.quality)?.name ?? profiles.processes[0].name
    filament = matchFilament(spool, profiles.filaments) ?? profiles.filaments[0].name
    fileId = supported[0]?.id ?? ''
    phase = 'form'
  }

  $effect(() => {
    // Keep the plate valid when switching files.
    if (plates.length && !plates.some((p) => p.index === plate)) plate = plates[0].index
  })

  onMount(() => {
    void load()
    const off = bus.subscribe(onEvent)
    heading?.focus()
    return off
  })

  function onEvent(ev: LiveEvent) {
    if (!ev.type.startsWith('slice.') || ev.data?.job_id !== job.job_id || phase !== 'slicing')
      return
    status = {
      ...(status ?? { job_id: job.job_id, state: 'running' }),
      ...(ev.data as object),
    } as SliceStatus
    if (ev.type === 'slice.done' || ev.type === 'slice.failed') void finish()
  }

  async function finish() {
    try {
      status = await getSliceStatus(job.job_id)
    } catch {
      /* keep what the event told us */
    }
  }

  async function slice(arrange = false) {
    showProblems = true
    if (problems.length || submitting) return
    submitting = true
    error = null
    try {
      const res = await submitSlice(job.job_id, {
        file_id: fileId,
        ...(plates.length ? { plate } : {}),
        process,
        filament,
        overrides: { supports, brim, infill },
        ...(arrange ? { arrange: true } : {}),
      })
      status = { job_id: res.job_id, state: res.state, queue_position: res.queue_position }
      phase = 'slicing'
    } catch (e) {
      error = e instanceof SliceApiError ? e : new SliceApiError('unknown', '')
    } finally {
      submitting = false
    }
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape') onclose()
  }

  const failed = $derived(status?.state === 'failed' || status?.ok === false)
  const done = $derived(status?.state === 'done' || status?.ok === true)
  const meta = $derived(status?.metadata ?? null)
  const settingsHref = '#/settings'
</script>

<svelte:window onkeydown={onKey} />

<div class="backdrop">
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="job-h">
    <header>
      <h2 id="job-h" tabindex="-1" bind:this={heading}>New print job</h2>
      <button type="button" class="close" onclick={onclose} aria-label="Close">Close</button>
    </header>

    {#if phase === 'loading'}
      {#if loadError}
        <p class="err" role="alert">{loadError}</p>
        <button class="secondary" type="button" onclick={load}>Retry</button>
      {:else}
        <p class="hint" role="status">Loading profiles…</p>
      {/if}
    {:else if phase === 'noprofiles'}
      <div class="cta">
        <p>No printer profiles are active yet. Import your Orca profiles before slicing.</p>
        <a class="primary link" href={settingsHref} onclick={onclose}>
          Go to Settings → Slicer profiles
        </a>
      </div>
    {:else if phase === 'form'}
      <form
        novalidate
        onsubmit={(e) => {
          e.preventDefault()
          void slice()
        }}
      >
        <fieldset>
          <legend>File</legend>
          {#each job.files as f (f.id)}
            <label class="row" class:disabled={!f.supported}>
              <input
                type="radio"
                name="file"
                value={f.id}
                bind:group={fileId}
                disabled={!f.supported}
              />
              <span class="grow">
                <span class="name">{f.name}</span>
                <span class="meta">{f.type.toUpperCase()} · {formatSize(f.size)}</span>
                {#if !f.supported}<span class="meta why">
                    Not supported: {f.reason ?? 'unknown reason'}
                  </span>{/if}
              </span>
            </label>
          {/each}
        </fieldset>

        {#if plates.length > 1}
          <fieldset>
            <legend>Plate</legend>
            <div class="plates">
              {#each plates as p (p.index)}
                <label class="plate" class:on={plate === p.index}>
                  <input type="radio" name="plate" value={p.index} bind:group={plate} />
                  <!-- No endpoint serves source-plate thumbnails yet: placeholder. -->
                  <span class="thumb" aria-hidden="true">{p.index}</span>
                  <span>Plate {p.index}{p.name ? `: ${p.name}` : ''}</span>
                </label>
              {/each}
            </div>
          </fieldset>
        {/if}

        <div class="field">
          <label for="filament">Filament</label>
          <select id="filament" bind:value={filament}>
            {#each profiles?.filaments ?? [] as f (f.name)}<option value={f.name}>
                {f.name}
              </option>{/each}
          </select>
          {#if spool}
            <span class="hint">
              Loaded: {spool.filament_name ??
                spool.material ??
                'spool'}{#if spool.remaining_weight != null}, {Math.round(spool.remaining_weight)} g left{/if}
            </span>
          {/if}
        </div>

        <label class="field">
          <span>Quality</span>
          <select bind:value={process}>
            {#each profiles?.processes ?? [] as p (p.name)}<option value={p.name}>
                {p.name}
              </option>{/each}
          </select>
        </label>

        <fieldset>
          <legend>Supports</legend>
          <div class="seg">
            {#each ['off', 'normal', 'tree'] as v (v)}
              <label class:on={supports === v}>
                <input type="radio" name="supports" value={v} bind:group={supports} />{v}
              </label>
            {/each}
          </div>
        </fieldset>

        <fieldset>
          <legend>Brim</legend>
          <div class="seg">
            {#each ['off', 'auto', 'outer'] as v (v)}
              <label class:on={brim === v}>
                <input type="radio" name="brim" value={v} bind:group={brim} />{v}
              </label>
            {/each}
          </div>
        </fieldset>

        <div class="field">
          <label for="infill">Infill: {infill}%</label>
          <input id="infill" type="range" min="0" max="100" step="1" bind:value={infill} />
          <div class="presets" role="group" aria-label="Infill presets">
            {#each INFILL_PRESETS as n (n)}
              <button
                type="button"
                class="chip"
                class:on={infill === n}
                aria-pressed={infill === n}
                onclick={() => (infill = n)}
              >
                {n}%
              </button>
            {/each}
          </div>
        </div>

        {#if showProblems && problems.length}
          <ul class="err" role="alert">
            {#each problems as p (p)}<li>{p}</li>{/each}
          </ul>
        {/if}

        {#if error}
          <div class="err" role="alert">
            <p>{errorMessage(error)}</p>
            {#if error.code === 'plate_does_not_fit' || error.recommendation === 'arrange'}
              <button type="button" class="secondary" onclick={() => slice(true)}>
                Re-arrange automatically (loses the layout)
              </button>
            {/if}
            {#if error.code === 'no_active_profiles' || error.code === 'invalid_machine_profile'}
              <a class="secondary link" href={settingsHref} onclick={onclose}>Go to Settings</a>
            {/if}
          </div>
        {/if}

        <button class="primary" type="submit" disabled={submitting}>
          {submitting ? 'Starting…' : 'Slice'}
        </button>
      </form>
    {:else}
      <!-- Minimal progress/result view; HS-28 replaces it. -->
      <div class="slicing" aria-live="polite">
        {#if failed}
          <p class="err" role="alert">
            Slicing failed: {status?.error?.message ?? 'unknown error'}
          </p>
          <button class="secondary" type="button" onclick={() => (phase = 'form')}>
            Back to settings
          </button>
        {:else if done}
          <h3>Done</h3>
          <dl>
            <dt>Estimated time</dt>
            <dd>
              {meta?.estimated_time_s != null
                ? formatDuration(meta.estimated_time_s)
                : (meta?.estimated_time ?? 'n/a')}
            </dd>
            <dt>Filament</dt>
            <dd>{meta?.filament_g != null ? `${meta.filament_g.toFixed(1)} g` : 'n/a'}</dd>
          </dl>
          <button class="primary" type="button" onclick={onclose}>Close</button>
        {:else}
          <p role="status">
            Slicing…
            {#if status?.state === 'queued' && status.queue_position != null}
              queue position {status.queue_position}
            {:else if status?.percent != null}
              {Math.round(status.percent)}%
            {/if}
          </p>
          {#if status?.percent != null}
            <div
              class="progress"
              role="progressbar"
              aria-label="Slicing progress"
              aria-valuemin="0"
              aria-valuemax="100"
              aria-valuenow={Math.round(status.percent)}
            >
              <div class="bar" style:width="{status.percent}%"></div>
            </div>
          {/if}
        {/if}
      </div>
    {/if}
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 50;
    background: rgb(0 0 0 / 0.4);
    display: flex;
    align-items: flex-end;
  }
  .sheet {
    background: var(--bg);
    color: var(--text);
    width: 100%;
    height: 100%;
    overflow-y: auto;
    padding: calc(16px + var(--safe-top)) calc(16px + var(--safe-right))
      calc(16px + var(--safe-bottom)) calc(16px + var(--safe-left));
    box-sizing: border-box;
  }
  @media (min-width: 700px) {
    .backdrop {
      align-items: center;
      justify-content: center;
    }
    .sheet {
      max-width: 560px;
      height: auto;
      max-height: 90vh;
      border-radius: 16px;
    }
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
  }
  h2 {
    margin: 0;
    font-size: 22px;
  }
  h2:focus {
    outline: none;
  }
  h3 {
    margin: 0 0 8px;
  }
  form,
  .cta,
  .slicing {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  fieldset {
    border: 0;
    margin: 0;
    padding: 12px 16px;
    background: var(--surface);
    border-radius: 12px;
  }
  legend {
    font-weight: 600;
    padding: 0;
    float: left;
    width: 100%;
    margin-bottom: 6px;
  }
  fieldset > :global(*:not(legend)) {
    clear: both;
  }
  .row {
    display: flex;
    gap: 12px;
    align-items: center;
    min-height: 48px;
  }
  .row.disabled {
    opacity: 0.6;
  }
  .grow {
    display: flex;
    flex-direction: column;
  }
  .name {
    font-weight: 600;
    word-break: break-all;
  }
  .meta,
  .hint {
    color: var(--text-secondary);
    font-size: 14px;
  }
  .why,
  .err {
    color: var(--accent);
  }
  .err {
    margin: 0;
    padding: 12px;
    list-style: none;
    border: 1px solid var(--accent);
    border-radius: 8px;
  }
  .err p {
    margin: 0 0 8px;
  }
  input[type='radio'] {
    width: 22px;
    height: 22px;
    accent-color: var(--accent);
  }
  .plates {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
    gap: 8px;
  }
  .plate {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 8px;
    border: 2px solid var(--separator);
    border-radius: 10px;
    font-size: 14px;
  }
  .plate.on {
    border-color: var(--accent);
  }
  .plate input {
    position: absolute;
    opacity: 0;
  }
  .plate:has(input:focus-visible) {
    outline: 3px solid var(--accent);
  }
  .thumb {
    display: grid;
    place-items: center;
    aspect-ratio: 1;
    background: var(--separator);
    border-radius: 6px;
    font-size: 24px;
    font-weight: 700;
    color: var(--text-secondary);
  }
  .field {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-weight: 600;
  }
  .field .hint {
    font-weight: 400;
  }
  select {
    min-height: 48px;
    font: inherit;
    padding: 0 12px;
    border-radius: 10px;
    border: 1px solid var(--separator);
    background: var(--surface);
    color: var(--text);
  }
  input[type='range'] {
    width: 100%;
    accent-color: var(--accent);
    min-height: 32px;
  }
  .seg,
  .presets {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .seg label,
  .chip {
    flex: 1;
    min-height: 44px;
    min-width: 56px;
    display: grid;
    place-items: center;
    text-transform: capitalize;
    border: 1px solid var(--separator);
    border-radius: 10px;
    background: var(--surface);
    color: var(--text);
    font: inherit;
    cursor: pointer;
    padding: 0 8px;
  }
  .seg label.on,
  .chip.on {
    background: var(--accent);
    color: var(--on-accent);
    border-color: var(--accent);
  }
  .seg input {
    position: absolute;
    opacity: 0;
  }
  .seg label:has(input:focus-visible),
  button:focus-visible,
  a:focus-visible,
  select:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  button,
  .link {
    min-height: 48px;
    padding: 0 20px;
    border-radius: 12px;
    border: 0;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  .link {
    display: grid;
    place-items: center;
    text-decoration: none;
  }
  .close {
    min-height: 44px;
    background: transparent;
    color: var(--accent);
    padding: 0 8px;
  }
  .primary {
    background: var(--accent);
    color: var(--on-accent);
  }
  .secondary {
    background: transparent;
    color: var(--accent);
    border: 1px solid var(--accent);
    width: 100%;
  }
  button:disabled {
    opacity: 0.5;
  }
  dl {
    margin: 0;
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 6px 16px;
  }
  dt {
    color: var(--text-secondary);
  }
  dd {
    margin: 0;
    font-weight: 600;
  }
  .progress {
    height: 8px;
    border-radius: 4px;
    background: var(--separator);
    overflow: hidden;
  }
  .bar {
    height: 100%;
    background: var(--accent);
    transition: width 0.15s;
  }
</style>
