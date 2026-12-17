<script lang="ts">
  import Page from '../components/Page.svelte'
  import PrinterStatus from '../components/PrinterStatus.svelte'
  import { mainsailUrl as configuredMainsailUrl, normalizeMainsailUrl } from '../lib/printer'
  import { getConnection } from '../lib/settings'
  import { live as appLive, type LiveEvents } from '../lib/ws.svelte'

  let { live = appLive, mainsailUrl }: { live?: LiveEvents; mainsailUrl?: string | null } = $props()

  // The saved Mainsail URL (Settings tab); an explicit prop wins. Build-time env as fallback.
  let savedMainsailUrl = $state<string | null>(null)
  const link = $derived(
    mainsailUrl !== undefined ? mainsailUrl : (savedMainsailUrl ?? configuredMainsailUrl()),
  )

  $effect(() => live.start())
  $effect(() => {
    if (mainsailUrl !== undefined) return
    getConnection()
      .then((s) => (savedMainsailUrl = normalizeMainsailUrl(s.mainsail_url)))
      .catch(() => {})
  })
</script>

<Page title="Printer">
  {#if live.printer}
    <PrinterStatus snapshot={live.printer} mainsailUrl={link} />
  {:else}
    <p class="loading" role="status">Loading printer status…</p>
  {/if}
</Page>

<style>
  .loading {
    color: var(--text-secondary);
    text-align: center;
  }
</style>
