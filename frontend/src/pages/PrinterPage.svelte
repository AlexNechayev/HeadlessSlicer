<script lang="ts">
  import Page from '../components/Page.svelte'
  import PrinterStatus from '../components/PrinterStatus.svelte'
  import { mainsailUrl as configuredMainsailUrl } from '../lib/printer'
  import { live as appLive, type LiveEvents } from '../lib/ws.svelte'

  let {
    live = appLive,
    mainsailUrl = configuredMainsailUrl(),
  }: { live?: LiveEvents; mainsailUrl?: string | null } = $props()

  $effect(() => live.start())
</script>

<Page title="Printer">
  {#if live.printer}
    <PrinterStatus snapshot={live.printer} {mainsailUrl} />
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
