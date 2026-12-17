<script lang="ts">
  import { onMount } from 'svelte'
  import {
    PrintApiError,
    printErrorMessage,
    type Confirmed,
    type ErrorPrinter as ErrorPrinterLike,
  } from '../lib/printApi'
  import { formatDuration, percent, type PrinterSnapshot } from '../lib/printer'

  /**
   * Pre-print checklist sheet (HS-34). Reused by History > Re-print (HS-39): pass your own
   * `onconfirm`, which receives the three confirmations, performs the start request and either
   * resolves (success) or throws a `PrintApiError`. Then `ondone` is called (navigate, etc.).
   * `printer` is the live snapshot (`live.printer`); the sheet re-checks it as it changes.
   */
  let {
    filamentLabel,
    bedLabel = null,
    activeSpoolLabel = null,
    mismatch = false,
    printer,
    onconfirm,
    ondone,
    oncancel,
    title = 'Before you print',
    busyLabel = 'Uploading to printer…',
    startLabel = 'Start print',
  }: {
    filamentLabel: string
    bedLabel?: string | null
    activeSpoolLabel?: string | null
    mismatch?: boolean
    printer: PrinterSnapshot | null
    onconfirm: (confirmed: Confirmed) => Promise<unknown>
    ondone: () => void
    oncancel: () => void
    title?: string
    busyLabel?: string
    startLabel?: string
  } = $props()

  let bedClear = $state(false)
  let filamentLoaded = $state(false)
  let plateOk = $state(false)
  let submitting = $state(false)
  let error = $state<PrintApiError | null>(null)
  let heading: HTMLHeadingElement | undefined = $state()
  let root: HTMLDivElement | undefined = $state()

  const pstate = $derived(printer?.state ?? null)
  const busy = $derived(pstate === 'printing' || pstate === 'paused')
  const blockedState = $derived(
    pstate === 'offline' || pstate === 'error' || pstate === 'shutdown' || pstate === 'startup',
  )
  const blocked = $derived(busy || blockedState)
  const allTicked = $derived(bedClear && filamentLoaded && plateOk)
  const canStart = $derived(allTicked && !blocked && !submitting)

  function progressText(p: ErrorPrinterLike | null | undefined): string {
    if (!p) return ''
    const pct = percent(p.progress)
    return [
      pct != null ? `${pct}%` : null,
      p.eta_s != null ? `ETA ${formatDuration(p.eta_s)}` : null,
    ]
      .filter(Boolean)
      .join(' · ')
  }

  const busyText = $derived(
    `Printer busy${progressText(printer) ? ` — ${progressText(printer)}` : ''}${pstate === 'paused' ? ' (paused)' : ''}`,
  )
  const stateText = $derived.by(() => {
    const msg = printer?.message ? ` Klipper says: ${printer.message}` : ''
    switch (pstate) {
      case 'offline':
        return 'Printer offline. Check that it is powered on and connected to the network.'
      case 'startup':
        return 'The printer is still starting up. Wait a moment.'
      case 'error':
        return `The printer is in an error state.${msg} Fix it in Mainsail, then come back.`
      case 'shutdown':
        return `The printer has shut down.${msg} Restart the firmware from Mainsail, then come back.`
      default:
        return ''
    }
  })
  const errorBusy = $derived(
    error && (error.code === 'printer_busy' || error.code === 'print_in_progress')
      ? progressText(error.printer)
      : '',
  )

  async function start() {
    if (!canStart) return
    submitting = true
    error = null
    try {
      await onconfirm({ bed_clear: bedClear, filament_loaded: filamentLoaded, plate_ok: plateOk })
      ondone()
    } catch (e) {
      error = e instanceof PrintApiError ? e : new PrintApiError('unknown', '')
    } finally {
      submitting = false
    }
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      e.stopPropagation()
      if (!submitting) oncancel()
    } else if (e.key === 'Tab' && root) {
      // Keep focus inside the sheet.
      const els = [
        ...root.querySelectorAll<HTMLElement>(
          'input:not(:disabled), button:not(:disabled), a[href]',
        ),
      ]
      if (!els.length) return
      const first = els[0]
      const last = els[els.length - 1]
      const active = document.activeElement
      if (e.shiftKey && (active === first || active === heading)) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && active === last) {
        e.preventDefault()
        first.focus()
      }
    }
  }

  onMount(() => {
    const prev = document.activeElement as HTMLElement | null
    heading?.focus()
    return () => prev?.focus?.()
  })
</script>

<div class="backdrop" onkeydown={onKey} role="presentation">
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="pc-h" bind:this={root}>
    <h3 id="pc-h" tabindex="-1" bind:this={heading}>{title}</h3>

    {#if busy}
      <div class="banner bad" role="status" data-testid="busy">
        <strong>{busyText}</strong>
        <span>Wait for the current print to finish before starting another.</span>
      </div>
    {:else if blockedState}
      <div class="banner bad" role="alert" data-testid="printer-state">{stateText}</div>
    {/if}

    <fieldset disabled={submitting}>
      <legend>Confirm at the printer</legend>
      <label class="check">
        <input type="checkbox" bind:checked={bedClear} />
        <span>Bed is clear</span>
      </label>
      <label class="check" class:flag={mismatch}>
        <input
          type="checkbox"
          bind:checked={filamentLoaded}
          aria-describedby={mismatch ? 'pc-mm' : undefined}
        />
        <span>{filamentLabel} is loaded</span>
      </label>
      {#if mismatch}
        <p id="pc-mm" class="mismatch" role="alert">
          Mismatch: the active Spoolman spool is {activeSpoolLabel ?? 'a different filament'}, not
          {filamentLabel}. Tick this only if you really loaded {filamentLabel}.
        </p>
      {/if}
      <label class="check">
        <input type="checkbox" bind:checked={plateOk} />
        <span>Correct build plate fitted{bedLabel ? ` (${bedLabel})` : ''}</span>
      </label>
    </fieldset>

    {#if error}
      <div class="banner bad" role="alert" data-testid="start-error">
        <p>{printErrorMessage(error)}</p>
        {#if errorBusy}<p><strong>Printer busy — {errorBusy}</strong></p>{/if}
      </div>
    {/if}

    {#if submitting}<p class="hint" role="status">
        <span class="spin" aria-hidden="true"></span>{busyLabel}
      </p>{/if}

    <div class="actions">
      <button class="primary" type="button" disabled={!canStart} onclick={start}>
        {startLabel}
      </button>
      <button class="secondary" type="button" disabled={submitting} onclick={oncancel}>
        Cancel
      </button>
    </div>
    {#if !allTicked && !blocked}
      <p class="hint">Tick all three checks to unlock Start.</p>
    {/if}
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 70;
    background: rgb(0 0 0 / 0.5);
    display: flex;
    align-items: flex-end;
    justify-content: center;
  }
  .sheet {
    --danger: #d70015;
    background: var(--bg);
    color: var(--text);
    width: 100%;
    max-width: 560px;
    max-height: 92vh;
    overflow-y: auto;
    box-sizing: border-box;
    border-radius: 16px 16px 0 0;
    padding: 16px calc(16px + var(--safe-right)) calc(16px + var(--safe-bottom))
      calc(16px + var(--safe-left));
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  @media (prefers-color-scheme: dark) {
    .sheet {
      --danger: #ff6961;
    }
  }
  @media (min-width: 700px) {
    .backdrop {
      align-items: center;
    }
    .sheet {
      border-radius: 16px;
    }
  }
  h3 {
    margin: 0;
    font-size: 20px;
  }
  h3:focus {
    outline: none;
  }
  fieldset {
    border: 0;
    margin: 0;
    padding: 4px 12px;
    background: var(--surface);
    border-radius: 12px;
  }
  legend {
    font-weight: 600;
    padding: 0;
    float: left;
    width: 100%;
    margin: 8px 0 4px;
  }
  fieldset > :global(*:not(legend)) {
    clear: both;
  }
  .check {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 56px;
    cursor: pointer;
  }
  .check input {
    width: 28px;
    height: 28px;
    flex: none;
    accent-color: var(--accent);
  }
  .check.flag span {
    color: var(--danger);
    font-weight: 600;
  }
  .mismatch {
    margin: 0 0 8px;
    padding: 10px 12px;
    border: 1px solid var(--danger);
    border-radius: 8px;
    color: var(--danger);
    font-size: 14px;
  }
  .banner {
    padding: 12px;
    border: 1px solid var(--danger);
    border-radius: 8px;
    color: var(--danger);
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .banner p {
    margin: 0;
  }
  .hint {
    margin: 0;
    color: var(--text-secondary);
    font-size: 14px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .spin {
    width: 16px;
    height: 16px;
    border: 2px solid var(--separator);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .spin {
      animation: none;
    }
  }
  .actions {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  button {
    min-height: 52px;
    padding: 0 20px;
    border-radius: 12px;
    border: 0;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  button:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  button:focus-visible,
  input:focus-visible {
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
  }
</style>
