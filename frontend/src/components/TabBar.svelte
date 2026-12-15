<script lang="ts">
  import { hrefFor } from '../lib/router.svelte'
  import type { Tab } from '../routes'

  let { tabs, active }: { tabs: readonly Tab[]; active: string } = $props()
</script>

<nav class="tabbar" aria-label="Main">
  <ul>
    {#each tabs as tab (tab.path)}
      <li>
        <a href={hrefFor(tab.path)} aria-current={tab.path === active ? 'page' : undefined}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d={tab.icon} />
          </svg>
          <span>{tab.label}</span>
        </a>
      </li>
    {/each}
  </ul>
</nav>

<style>
  .tabbar {
    position: fixed;
    inset: auto 0 0;
    z-index: 10;
    padding: 0 var(--safe-right) var(--safe-bottom) var(--safe-left);
    background: var(--tabbar-bg);
    border-top: 0.5px solid var(--separator);
    -webkit-backdrop-filter: saturate(180%) blur(20px);
    backdrop-filter: saturate(180%) blur(20px);
  }

  ul {
    display: flex;
    max-width: 600px;
    height: var(--tabbar-height);
    margin: 0 auto;
    padding: 0;
    list-style: none;
  }

  li {
    flex: 1;
  }

  a {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 2px;
    height: 100%;
    color: var(--text-secondary);
    font-size: 10px;
    font-weight: 500;
    letter-spacing: 0.01em;
    text-decoration: none;
    -webkit-user-select: none;
    user-select: none;
    -webkit-touch-callout: none;
  }

  a[aria-current='page'] {
    color: var(--accent);
  }

  a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -4px;
    border-radius: 8px;
  }

  svg {
    width: 26px;
    height: 26px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
</style>
