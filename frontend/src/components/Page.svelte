<script lang="ts">
  import type { Snippet } from 'svelte'

  let { title, children }: { title: string; children?: Snippet } = $props()
</script>

<section class="page" aria-labelledby="page-title">
  <h1 id="page-title">{title}</h1>
  {@render children?.()}
</section>

<style>
  .page {
    padding: calc(var(--safe-top) + 12px) calc(var(--safe-right) + 16px)
      calc(var(--tabbar-height) + var(--safe-bottom) + 24px) calc(var(--safe-left) + 16px);
  }

  h1 {
    margin: 8px 0 16px;
    font-size: 34px;
    font-weight: 700;
    letter-spacing: 0.01em;
    line-height: 1.2;
  }
</style>
