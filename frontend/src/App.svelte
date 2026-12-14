<script lang="ts">
  let { name = 'HeadlessSlicer' }: { name?: string } = $props()
</script>

<main>
  <h1>{name}</h1>
  <p>Slice and print from your phone. Coming soon.</p>
</main>

<style>
  main {
    font-family: system-ui, sans-serif;
    padding: 1rem;
    text-align: center;
  }
</style>
