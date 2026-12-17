<script lang="ts">
  import { onMount } from 'svelte'
  import PrintChecklist from './PrintChecklist.svelte'
  import { formatDuration } from '../lib/printer'
  import { getHistoryJob, reprintJob, type HistoryDetail, type HistoryJob } from '../lib/historyApi'
  import { formatDate, statusLabel } from '../lib/historyFormat'
  import { live } from '../lib/ws.svelte'

  /** Detail sheet for one past job, with Re-print (checklist + busy check on the server). */
  let { job, onclose }: { job: HistoryJob; onclose: () => void } = $props()

  let detail = $state<HistoryDetail | null>(null)
  let failed = $state(false)
  let confirming = $state(false)
  let heading: HTMLHeadingElement | undefined = $state()
  let root: HTMLDivElement | undefined = $state()

  const m = $derived(detail?.metadata ?? null)
  const exists = $derived(detail?.file_exists ?? job.file_exists)
  const rows = $derived(
    (
      [
        ['Status', statusLabel(job.status)],
        ['Started', formatDate(job.start_time)],
        ['Print time', formatDuration(job.print_duration)],
        ['Filament', filamentText()],
        ['Slicer', m?.slicer ? [m.slicer, m.slicer_version].filter(Boolean).join(' ') : null],
        ['Layer height', m?.layer_height != null ? `${m.layer_height} mm` : null],
        ['Layers', m?.layer_count != null ? String(m.layer_count) : null],
        ['Object height', m?.object_height != null ? `${m.object_height} mm` : null],
        ['Estimated time', m?.estimated_time != null ? formatDuration(m.estimated_time) : null],
      ] as [string, string | null][]
    ).filter((r): r is [string, string] => r[1] != null),
  )

  function filamentText(): string | null {
    const name = [m?.filament_type, m?.filament_name].filter(Boolean).join(' ')
    const used = job.filament_used_g != null ? `${job.filament_used_g} g` : null
    return [name, used].filter(Boolean).join(' · ') || null
  }

  const submit = (confirmed: Parameters<typeof reprintJob>[1]) => reprintJob(job.id, confirmed)

  function done() {
    window.location.hash = '#/printer'
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      e.stopPropagation()
      onclose()
    } else if (e.key === 'Tab' && root) {
      const els = [...root.querySelectorAll<HTMLElement>('button:not(:disabled), a[href]')]
      if (!els.length) return
      const first = els[0]
      const last = els[els.length - 1]
      if (e.shiftKey && (document.activeElement === first || document.activeElement === heading)) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
    }
  }

  onMount(() => {
    const prev = document.activeElement as HTMLElement | null
    heading?.focus()
    getHistoryJob(job.id).then(
      (d) => (detail = d),
      () => (failed = true),
    )
    return () => prev?.focus?.()
  })
</script>

<div class="backdrop" onkeydown={onKey} role="presentation">
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="hd-h" bind:this={root}>
    <header>
      <h2 id="hd-h" tabindex="-1" bind:this={heading}>{job.display_name}</h2>
      <button class="link" type="button" onclick={onclose}>Close</button>
    </header>

    {#if job.thumbnail_url}
      <img class="thumb" src={job.thumbnail_url} alt="" />
    {/if}

    <dl>
      {#each rows as [k, v] (k)}
        <div>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      {/each}
    </dl>
    {#if failed}
      <p class="hint" role="status">Extra details could not be loaded.</p>
    {/if}

    <button class="primary" type="button" disabled={!exists} onclick={() => (confirming = true)}>
      Re-print
    </button>
    {#if !exists}
      <p class="hint" data-testid="missing">
        The G-code file was deleted from the printer, so this job cannot be re-printed.
      </p>
    {/if}
  </div>
</div>

{#if confirming}
  <PrintChecklist
    filamentLabel={m?.filament_name || m?.filament_type || 'the loaded filament'}
    printer={live.printer}
    onconfirm={submit}
    ondone={done}
    oncancel={() => (confirming = false)}
    title="Re-print {job.display_name}"
    busyLabel="Starting print…"
    startLabel="Start re-print"
  />
{/if}

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 40;
    background: rgb(0 0 0 / 0.4);
    display: flex;
    align-items: flex-end;
  }
  .sheet {
    background: var(--bg);
    color: var(--text);
    width: 100%;
    max-height: 92%;
    overflow-y: auto;
    border-radius: 16px 16px 0 0;
    padding: 16px calc(16px + var(--safe-right)) calc(16px + var(--safe-bottom))
      calc(16px + var(--safe-left));
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  @media (min-width: 700px) {
    .backdrop {
      align-items: center;
      justify-content: center;
    }
    .sheet {
      max-width: 520px;
      border-radius: 16px;
    }
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  h2 {
    margin: 0;
    font-size: 22px;
    overflow-wrap: anywhere;
  }
  h2:focus {
    outline: none;
  }
  .thumb {
    align-self: center;
    width: 160px;
    height: 160px;
    object-fit: contain;
    background: var(--surface);
    border-radius: 12px;
  }
  dl {
    margin: 0;
    background: var(--surface);
    border-radius: 12px;
    padding: 4px 16px;
  }
  dl div {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--separator);
  }
  dl div:last-child {
    border-bottom: 0;
  }
  dt {
    color: var(--text-secondary);
  }
  dd {
    margin: 0;
    text-align: right;
  }
  .hint {
    margin: 0;
    color: var(--text-secondary);
    font-size: 14px;
  }
  button {
    font: inherit;
    min-height: 44px;
    border-radius: 12px;
    border: 0;
    padding: 0 16px;
    cursor: pointer;
  }
  .primary {
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .primary:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .link {
    background: transparent;
    color: var(--accent);
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
</style>
