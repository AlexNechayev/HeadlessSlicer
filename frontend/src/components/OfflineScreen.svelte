<script lang="ts">
  let { checking = false, onretry }: { checking?: boolean; onretry: () => void } = $props()
</script>

<section class="offline" role="alert" aria-labelledby="offline-title">
  <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    <path
      d="M2 8.8a15 15 0 0 1 4.2-2.6M9.7 5.2A15 15 0 0 1 22 8.8M5 12.5a10 10 0 0 1 4-2.2M14.2 10.4a10 10 0 0 1 4.8 2.1M8.5 16a5 5 0 0 1 7 0M12 20h.01M3 3l18 18"
    />
  </svg>
  <h1 id="offline-title">Server unreachable</h1>
  <p>
    HeadlessSlicer can't reach the server. Check that you're on your home network and the server is
    running.
  </p>
  <button type="button" onclick={onretry} disabled={checking} aria-busy={checking}>
    {checking ? 'Checking…' : 'Retry'}
  </button>
</section>

<style>
  .offline {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    min-height: 100dvh;
    box-sizing: border-box;
    padding: calc(var(--safe-top) + 24px) calc(var(--safe-right) + 32px)
      calc(var(--safe-bottom) + 24px) calc(var(--safe-left) + 32px);
    text-align: center;
  }

  svg {
    width: 56px;
    height: 56px;
    fill: none;
    stroke: var(--text-secondary);
    stroke-width: 1.6;
    stroke-linecap: round;
    stroke-linejoin: round;
  }

  h1 {
    margin: 16px 0 8px;
    font-size: 22px;
    font-weight: 700;
  }

  p {
    max-width: 320px;
    margin: 0 0 24px;
    color: var(--text-secondary);
    font-size: 15px;
    line-height: 1.4;
  }

  button {
    min-width: 140px;
    min-height: 44px;
    padding: 0 24px;
    border: 0;
    border-radius: 22px;
    background: var(--accent);
    color: var(--on-accent);
    font: inherit;
    font-size: 17px;
    font-weight: 600;
  }

  button:disabled {
    opacity: 0.6;
  }

  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
</style>
