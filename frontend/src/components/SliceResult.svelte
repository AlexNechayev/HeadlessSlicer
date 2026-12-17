<script lang="ts">
  import { onMount, type Snippet } from 'svelte'
  import type { LiveEvent } from '../lib/ws.svelte'
  import {
    SliceApiError,
    errorMessage,
    formatDuration,
    getActiveSpool,
    getSliceStatus,
    type SliceStatus,
    type Spool,
  } from '../lib/slicingApi'

  /**
   * Slice progress and result for one job. Plug-in points:
   * - `viewer` snippet: HS-29 renders the 3D G-code viewer here (receives the status).
   * - `onprint`: HS-34 opens the pre-print checklist.
   */
  let {
    status: initial,
    bus,
    presets = {},
    onback,
    onleave,
    onprint,
    viewer,
  }: {
    status: SliceStatus
    bus: { subscribe: (l: (e: LiveEvent) => void) => () => void }
    presets?: { process?: string; filament?: string }
    onback: () => void
    onleave: () => void
    onprint: (status: SliceStatus) => void
    viewer?: Snippet<[SliceStatus]>
  } = $props()

  // svelte-ignore state_referenced_locally
  let status = $state<SliceStatus>(initial)
  let spool = $state<Spool | null>(null)
  let showLog = $state(false)
  let thumbBroken = $state(false)
  let heading: HTMLHeadingElement | undefined = $state()

  const failed = $derived(status.state === 'failed' || status.ok === false)
  const done = $derived(!failed && (status.state === 'done' || status.ok === true))
  const meta = $derived(status.metadata ?? null)
  const warnings = $derived(status.warnings ?? [])
  const percent = $derived(
    status.percent != null && status.state === 'running'
      ? Math.max(0, Math.min(100, Math.round(status.percent)))
      : null,
  )
  const needG = $derived(meta?.filament_g ?? null)
  const left = $derived(spool?.remaining_weight ?? null)
  const spoolShort = $derived(needG != null && left != null && needG > left)
  const errText = $derived(
    status.error ? errorMessage(new SliceApiError(status.error.code, status.error.message)) : '',
  )

  function stageText(s: SliceStatus): string {
    if (s.state === 'queued')
      return s.queue_position
        ? `Waiting in queue (position ${s.queue_position})`
        : 'Waiting in queue'
    return s.stage ? s.stage : 'Slicing…'
  }

  function clock(sec: number): string {
    const s = Math.round(sec)
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
  }

  async function refetch() {
    try {
      status = await getSliceStatus(status.job_id)
    } catch {
      /* keep what we have */
    }
  }

  function onEvent(ev: LiveEvent) {
    // `hello` is sent on every (re)connect: events may have been missed meanwhile.
    if (ev.type === 'hello') return void refetch()
    if (!ev.type.startsWith('slice.') || ev.data?.job_id !== status.job_id) return
    status = { ...status, ...(ev.data as object) } as SliceStatus
    if (ev.type === 'slice.done' || ev.type === 'slice.failed') void refetch()
  }

  function onVisible() {
    if (document.visibilityState === 'visible' && !done && !failed) void refetch()
  }

  $effect(() => {
    if (done && needG != null && !spool)
      void getActiveSpool().then(
        (x) => (spool = x.spool),
        () => {},
      )
  })

  onMount(() => {
    heading?.focus()
    const off = bus.subscribe(onEvent)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      off()
      document.removeEventListener('visibilitychange', onVisible)
    }
  })
</script>

<div class="result" aria-live="polite">
  {#if failed}
    <h3 tabindex="-1" bind:this={heading}>Slicing failed</h3>
    <div class="err" role="alert">
      <p>{errText || 'The slicer reported an error.'}</p>
    </div>
    {#if warnings.length}
      {@render warningList()}
    {/if}
    <div class="actions">
      <button class="primary" type="button" onclick={onback}>Retry</button>
      {#if status.log_tail || status.log_url}
        <button class="secondary" type="button" onclick={() => (showLog = true)}>View log</button>
      {/if}
      <button class="secondary" type="button" onclick={onback}>Back to settings</button>
    </div>
  {:else if done}
    <h3 tabindex="-1" bind:this={heading}>Slice complete</h3>
    {#if status.thumbnail_url && !thumbBroken}
      <img
        class="thumbnail"
        src={status.thumbnail_url}
        alt="Preview of the sliced model"
        onerror={() => (thumbBroken = true)}
      />
    {:else}
      <div class="thumbnail ph" role="img" aria-label="No preview available">No preview</div>
    {/if}

    <!-- HS-29: 3D G-code viewer slot. -->
    <div class="viewer-slot" data-slot="viewer">{@render viewer?.(status)}</div>

    <dl>
      <dt>Estimated time</dt>
      <dd>
        {meta?.estimated_time_s != null
          ? formatDuration(meta.estimated_time_s)
          : (meta?.estimated_time ?? 'n/a')}
      </dd>
      <dt>Filament</dt>
      <dd>
        {meta?.filament_mm != null ? `${(meta.filament_mm / 1000).toFixed(2)} m` : 'n/a'}
        ·
        {meta?.filament_g != null ? `${meta.filament_g.toFixed(1)} g` : 'n/a'}
      </dd>
      <dt>Layers</dt>
      <dd>
        {meta?.layer_height != null ? `${meta.layer_height} mm` : 'n/a'}
        ·
        {meta?.layer_count != null ? `${meta.layer_count} layers` : 'n/a'}
      </dd>
      {#if presets.process}<dt>Quality</dt>
        <dd>{presets.process}</dd>{/if}
      {#if presets.filament}<dt>Filament preset</dt>
        <dd>{presets.filament}</dd>{/if}
    </dl>

    {#if spoolShort}
      <div class="warn" role="alert">
        This print needs {needG?.toFixed(1)} g but the active spool has only {Math.round(left ?? 0)} g
        left.
      </div>
    {/if}
    {#if warnings.length}
      {@render warningList()}
    {/if}

    <div class="actions">
      <button class="primary" type="button" onclick={() => onprint(status)}>Print</button>
      <button class="secondary" type="button" onclick={onback}>Back to settings</button>
    </div>
  {:else}
    <h3 tabindex="-1" bind:this={heading}>Slicing</h3>
    <p role="status" class="stage">{stageText(status)}</p>
    <div
      class="progress"
      class:indeterminate={percent == null}
      role="progressbar"
      aria-label="Slicing progress"
      aria-valuemin="0"
      aria-valuemax="100"
      aria-valuenow={percent ?? undefined}
      aria-valuetext={percent == null ? 'In progress' : `${percent}%`}
    >
      <div class="bar" style:width={percent == null ? undefined : `${percent}%`}></div>
    </div>
    <p class="hint">
      {#if percent != null}About {percent}% ·
      {/if}{#if status.elapsed_s != null}Elapsed {clock(status.elapsed_s)}{/if}
    </p>
    <p class="hint">Slicing continues on the server if you leave.</p>
    <div class="actions">
      <button class="secondary" type="button" onclick={onleave}>Leave</button>
    </div>
  {/if}
</div>

{#snippet warningList()}
  <section class="warnings" aria-label="Slicer warnings">
    <h4>Warnings</h4>
    <ul>
      {#each warnings as w, i (i)}<li>{w}</li>{/each}
    </ul>
  </section>
{/snippet}

{#if showLog}
  <div class="logback">
    <div class="log" role="dialog" aria-modal="true" aria-labelledby="log-h">
      <h4 id="log-h">Slicer log</h4>
      <pre>{status.log_tail || 'No log output.'}</pre>
      {#if status.log_url}<a href={status.log_url} target="_blank" rel="noopener">
          Open full log
        </a>{/if}
      <button class="secondary" type="button" onclick={() => (showLog = false)}>Close</button>
    </div>
  </div>
{/if}

<style>
  .result {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  h3,
  h4 {
    margin: 0;
  }
  h3:focus {
    outline: none;
  }
  .stage {
    margin: 0;
    font-weight: 600;
  }
  .hint {
    margin: 0;
    color: var(--text-secondary);
    font-size: 14px;
  }
  .progress {
    height: 8px;
    border-radius: 4px;
    background: var(--separator);
    overflow: hidden;
    position: relative;
  }
  .bar {
    height: 100%;
    background: var(--accent);
    transition: width 0.15s;
  }
  .indeterminate .bar {
    position: absolute;
    width: 35%;
    animation: slide 1.4s ease-in-out infinite;
  }
  @keyframes slide {
    from {
      left: -35%;
    }
    to {
      left: 100%;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .indeterminate .bar {
      animation: none;
      width: 100%;
      opacity: 0.5;
    }
  }
  .thumbnail {
    width: 100%;
    max-height: 260px;
    object-fit: contain;
    border-radius: 12px;
    background: var(--surface);
  }
  .ph {
    display: grid;
    place-items: center;
    height: 160px;
    color: var(--text-secondary);
  }
  .viewer-slot:empty {
    display: none;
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
    word-break: break-word;
  }
  .err,
  .warn {
    margin: 0;
    padding: 12px;
    border: 1px solid var(--accent);
    border-radius: 8px;
    color: var(--accent);
  }
  .err p {
    margin: 0;
  }
  .warnings {
    padding: 12px;
    border-radius: 12px;
    background: var(--surface);
  }
  .warnings ul {
    margin: 6px 0 0;
    padding-left: 20px;
  }
  .actions {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  button {
    min-height: 48px;
    padding: 0 20px;
    border-radius: 12px;
    border: 0;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  button:focus-visible,
  a:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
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
  .logback {
    position: fixed;
    inset: 0;
    z-index: 60;
    background: rgb(0 0 0 / 0.5);
    display: grid;
    place-items: center;
    padding: 16px;
  }
  .log {
    background: var(--bg);
    color: var(--text);
    border-radius: 12px;
    padding: 16px;
    width: 100%;
    max-width: 560px;
    max-height: 85vh;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  pre {
    margin: 0;
    overflow: auto;
    font-size: 12px;
    background: var(--surface);
    padding: 8px;
    border-radius: 8px;
    white-space: pre-wrap;
  }
  a {
    color: var(--accent);
  }
</style>
