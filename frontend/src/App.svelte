<script lang="ts">
  import OfflineScreen from './components/OfflineScreen.svelte'
  import TabBar from './components/TabBar.svelte'
  import { Connectivity, connectivity as appConnectivity } from './lib/connectivity.svelte'
  import { HashRouter } from './lib/router.svelte'
  import { defaultTab, tabs } from './routes'

  let { connectivity = appConnectivity }: { connectivity?: Connectivity } = $props()

  const router = new HashRouter(
    tabs.map((tab) => tab.path),
    defaultTab.path,
  )
  const current = $derived(tabs.find((tab) => tab.path === router.path) ?? defaultTab)

  $effect(() => router.start())
  $effect(() => connectivity.start())
  $effect(() => {
    document.title = `${current.label} · HeadlessSlicer`
  })
</script>

{#if connectivity.reachable}
  <main>
    {#key current.path}
      <current.component />
    {/key}
  </main>
  <TabBar {tabs} active={current.path} />
{:else}
  <OfflineScreen checking={connectivity.checking} onretry={() => connectivity.check()} />
{/if}
