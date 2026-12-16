<script lang="ts">
  import {
    formatDuration,
    formatTemp,
    percent,
    stateLabels,
    type PrinterSnapshot,
  } from '../lib/printer'

  let { snapshot, mainsailUrl = null }: { snapshot: PrinterSnapshot; mainsailUrl?: string | null } =
    $props()

  const pct = $derived(percent(snapshot.progress))
  const showJob = $derived(
    ['printing', 'paused', 'complete', 'cancelled', 'error'].includes(snapshot.state) &&
      (snapshot.file_name !== null || pct !== null),
  )
  const showMessage = $derived(
    snapshot.message && ['error', 'shutdown', 'offline'].includes(snapshot.state),
  )
  const layer = $derived(
    snapshot.current_layer != null && snapshot.total_layer != null
      ? `${snapshot.current_layer} / ${snapshot.total_layer}`
      : '--',
  )
</script>

<div class="status">
  <div class="top">
    <span class="badge {snapshot.state}" data-testid="state-badge">
      {stateLabels[snapshot.state]}
    </span>
    {#if mainsailUrl}
      <a class="link" href={mainsailUrl} target="_blank" rel="noopener noreferrer">
        Open in Mainsail
      </a>
    {/if}
  </div>

  {#if showMessage}
    <p class="message" role="alert">{snapshot.message}</p>
  {/if}

  {#if showJob}
    <div class="card job">
      <div class="thumb" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <path d="M12 3 4 7.5v9L12 21l8-4.5v-9ZM4 7.5l8 4.5 8-4.5M12 12v9" />
        </svg>
      </div>
      <div class="job-info">
        <p class="file">{snapshot.file_name ?? 'Unknown file'}</p>
        {#if pct !== null}
          <div
            class="bar"
            role="progressbar"
            aria-label="Print progress"
            aria-valuemin="0"
            aria-valuemax="100"
            aria-valuenow={pct}
          >
            <div class="fill" style:width="{pct}%"></div>
          </div>
          <p class="pct">{pct}%</p>
        {/if}
      </div>
    </div>

    <dl class="card grid">
      <div>
        <dt>Elapsed</dt>
        <dd>{formatDuration(snapshot.elapsed_s)}</dd>
      </div>
      <div>
        <dt>Remaining</dt>
        <dd>{formatDuration(snapshot.eta_s)}</dd>
      </div>
      <div>
        <dt>Layer</dt>
        <dd>{layer}</dd>
      </div>
    </dl>
  {/if}

  <dl class="card grid temps">
    <div>
      <dt>Hotend</dt>
      <dd>{formatTemp(snapshot.hotend)}</dd>
    </div>
    <div>
      <dt>Bed</dt>
      <dd>{formatTemp(snapshot.bed)}</dd>
    </div>
  </dl>
</div>

<style>
  .status {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .badge {
    padding: 6px 14px;
    border-radius: 999px;
    background: var(--separator);
    color: var(--text);
    font-size: 15px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .badge.printing {
    background: var(--accent);
    color: var(--on-accent);
  }
  .badge.complete {
    background: #1f8a4c;
    color: #fff;
  }
  .badge.error,
  .badge.shutdown {
    background: #c62828;
    color: #fff;
  }
  .badge.paused,
  .badge.cancelled {
    background: #b7791f;
    color: #fff;
  }
  .link {
    color: var(--accent);
    font-size: 15px;
    font-weight: 600;
    text-decoration: none;
  }
  .message {
    margin: 0;
    padding: 12px 14px;
    border-radius: 12px;
    background: var(--surface);
    border-left: 4px solid #c62828;
    font-size: 15px;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .card {
    margin: 0;
    padding: 14px;
    border-radius: 12px;
    background: var(--surface);
  }
  .job {
    display: flex;
    gap: 12px;
    align-items: center;
  }
  .thumb {
    flex: none;
    width: 64px;
    height: 64px;
    display: grid;
    place-items: center;
    border-radius: 8px;
    background: var(--bg);
    color: var(--text-secondary);
  }
  .thumb svg {
    width: 32px;
    height: 32px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.5;
    stroke-linejoin: round;
  }
  .job-info {
    flex: 1;
    min-width: 0;
  }
  .file {
    margin: 0 0 8px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .bar {
    height: 8px;
    border-radius: 4px;
    background: var(--separator);
    overflow: hidden;
  }
  .fill {
    height: 100%;
    background: var(--accent);
    transition: width 0.3s;
  }
  .pct {
    margin: 4px 0 0;
    font-size: 15px;
    color: var(--text-secondary);
    font-variant-numeric: tabular-nums;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
  }
  .temps {
    grid-template-columns: repeat(2, 1fr);
  }
  dt {
    font-size: 13px;
    color: var(--text-secondary);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  dd {
    margin: 2px 0 0;
    font-size: 17px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
</style>
