<script lang="ts">
  import { onMount } from 'svelte'
  import PrintChecklist from './PrintChecklist.svelte'
  import { startPrint } from '../lib/printApi'
  import { getActiveMapping } from '../lib/filamentMappingApi'
  import { getActiveSpool, matchFilament, type Spool } from '../lib/slicingApi'
  import { jobStore } from '../lib/job.svelte'
  import { live } from '../lib/ws.svelte'

  /** Job-specific wrapper (HS-34): wires the checklist to `POST /api/jobs/{id}/print`. */
  let {
    jobId,
    filament,
    quality,
    model,
    bedLabel = null,
    oncancel,
  }: {
    jobId: string
    filament: string
    quality?: string
    model?: string
    bedLabel?: string | null
    oncancel: () => void
  } = $props()

  let spool = $state<Spool | null>(null)
  let mapped = $state<string | null>(null)

  const spoolLabel = $derived(
    spool ? [spool.vendor, spool.filament_name ?? spool.material].filter(Boolean).join(' ') : null,
  )
  const mismatch = $derived(
    spool != null &&
      (mapped ? mapped !== filament : matchFilament(spool, [{ name: filament }]) === null),
  )

  onMount(() => {
    void getActiveSpool().then(
      (x) => (spool = x.spool),
      () => {},
    )
    void getActiveMapping().then(
      (x) => (mapped = x.preset),
      () => {},
    )
  })

  const submit = (confirmed: Parameters<typeof startPrint>[1]['confirmed']) =>
    startPrint(jobId, {
      filament_name: filament,
      ...(quality ? { quality_name: quality } : {}),
      ...(model ? { model_name: model } : {}),
      confirmed,
    })

  function done() {
    jobStore.clear()
    window.location.hash = '#/printer'
  }
</script>

<PrintChecklist
  filamentLabel={filament}
  {bedLabel}
  activeSpoolLabel={spoolLabel}
  {mismatch}
  printer={live.printer}
  onconfirm={submit}
  ondone={done}
  {oncancel}
/>
