<script lang="ts">
  let { text }: { text: string } = $props()
</script>

<div class="placeholder">
  <p>{text}</p>
  <p class="soon">Coming soon</p>
</div>

<style>
  .placeholder {
    padding: 32px 16px;
    border-radius: 12px;
    background: var(--surface);
    color: var(--text-secondary);
    text-align: center;
  }

  p {
    margin: 0;
    font-size: 15px;
    line-height: 1.4;
  }

  .soon {
    margin-top: 6px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
</style>
