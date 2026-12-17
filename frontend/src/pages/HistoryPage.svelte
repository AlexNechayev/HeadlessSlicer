<script lang="ts">
  import { onMount } from 'svelte'
  import Page from '../components/Page.svelte'
  import HistoryDetail from '../components/HistoryDetail.svelte'
  import { formatDuration } from '../lib/printer'
  import {
    getHistoryTotals,
    historyErrorMessage,
    isOfflineError,
    listHistory,
    type HistoryJob,
    type HistorySource,
    type HistoryTotals,
  } from '../lib/historyApi'
  import { formatDate, statusLabel } from '../lib/historyFormat'

  const PAGE = 30

  let jobs = $state<HistoryJob[]>([])
  let total = $state(0)
  let source = $state<HistorySource>('all')
  let loading = $state(true)
  let loadingMore = $state(false)
  let error = $state<unknown>(null)
  let totals = $state<HistoryTotals | null>(null)
  let selected = $state<HistoryJob | null>(null)
  let thumbFailed = $state<Record<string, boolean>>({})
  let seq = 0

  async function load(more = false) {
    const mine = ++seq
    if (more) loadingMore = true
    else loading = true
    error = null
    try {
      const page = await listHistory({
        limit: PAGE,
        offset: more ? jobs.length : 0,
        source,
      })
      if (mine !== seq) return
      jobs = more ? [...jobs, ...page.jobs] : page.jobs
      total = page.total
    } catch (e) {
      if (mine !== seq) return
      error = e
    } finally {
      if (mine === seq) {
        loading = false
        loadingMore = false
      }
    }
  }

  function refresh() {
    void load()
    getHistoryTotals().then(
      (t) => (totals = t),
      () => (totals = null),
    )
  }

  function setSource(s: HistorySource) {
    if (s === source) return
    source = s
    jobs = []
    void load()
  }

  onMount(refresh)

  const offline = $derived(error != null && isOfflineError(error))
  const hasMore = $derived(jobs.length < total)
</script>

<Page title="History">
  {#if totals?.total_jobs}
    <p class="totals" data-testid="totals">
      {totals.total_jobs} prints · {formatDuration(totals.total_print_time)} printing
    </p>
  {/if}

  <div class="bar">
    <div class="seg" role="group" aria-label="Filter">
      <button type="button" aria-pressed={source === 'all'} onclick={() => setSource('all')}>
        All
      </button>
      <button
        type="button"
        aria-pressed={source === 'headlessslicer'}
        onclick={() => setSource('headlessslicer')}
      >
        From HeadlessSlicer
      </button>
    </div>
    <button class="refresh" type="button" onclick={refresh} disabled={loading}>Refresh</button>
  </div>

  {#if loading && jobs.length === 0}
    <p class="state" role="status">Loading history…</p>
  {:else if error && jobs.length === 0}
    <div class="state" role="alert" data-testid={offline ? 'offline' : 'error'}>
      <p>{historyErrorMessage(error)}</p>
      <button class="refresh" type="button" onclick={refresh}>Try again</button>
    </div>
  {:else if jobs.length === 0}
    <p class="state" data-testid="empty">
      No prints yet. Finished prints show up here so you can print them again.
    </p>
  {:else}
    <ul class="list">
      {#each jobs as j (j.id)}
        <li>
          <button class="row" type="button" onclick={() => (selected = j)}>
            {#if j.thumbnail_url && !thumbFailed[j.id]}
              <img
                src={j.thumbnail_url}
                alt=""
                loading="lazy"
                onerror={() => (thumbFailed[j.id] = true)}
              />
            {:else}
              <span class="ph" aria-hidden="true">3D</span>
            {/if}
            <span class="main">
              <span class="name">{j.display_name}</span>
              <span class="meta">
                {formatDate(j.start_time)} · {formatDuration(j.print_duration)}{j.filament_used_g !=
                null
                  ? ` · ${j.filament_used_g} g`
                  : ''}
              </span>
            </span>
            <span class="badge {j.status}">{statusLabel(j.status)}</span>
          </button>
        </li>
      {/each}
    </ul>
    {#if error}
      <p class="state" role="alert">{historyErrorMessage(error)}</p>
    {/if}
    {#if hasMore}
      <button class="more" type="button" disabled={loadingMore} onclick={() => load(true)}>
        {loadingMore ? 'Loading…' : 'Load more'}
      </button>
    {/if}
  {/if}
</Page>

{#if selected}
  <HistoryDetail job={selected} onclose={() => (selected = null)} />
{/if}

<style>
  .totals {
    margin: -8px 0 12px;
    color: var(--text-secondary);
  }
  .bar {
    display: flex;
    gap: 8px;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }
  .seg {
    display: flex;
    background: var(--surface);
    border-radius: 10px;
    padding: 2px;
  }
  .seg button {
    border: 0;
    background: transparent;
    color: var(--text);
    border-radius: 8px;
    min-height: 40px;
    padding: 0 12px;
    font: inherit;
    cursor: pointer;
  }
  .seg button[aria-pressed='true'] {
    background: var(--accent);
    color: var(--on-accent);
  }
  .refresh,
  .more {
    border: 1px solid var(--accent);
    background: transparent;
    color: var(--accent);
    border-radius: 10px;
    min-height: 44px;
    padding: 0 16px;
    font: inherit;
    cursor: pointer;
  }
  .more {
    width: 100%;
    margin-top: 12px;
  }
  button:disabled {
    opacity: 0.5;
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .state {
    color: var(--text-secondary);
    text-align: center;
    padding: 24px 0;
  }
  .list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .row {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 12px;
    background: var(--surface);
    color: var(--text);
    border: 0;
    border-radius: 12px;
    padding: 10px 12px;
    min-height: 64px;
    text-align: left;
    font: inherit;
    cursor: pointer;
  }
  img,
  .ph {
    width: 52px;
    height: 52px;
    border-radius: 8px;
    flex: none;
    object-fit: contain;
    background: var(--bg);
  }
  .ph {
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--text-secondary);
    font-size: 13px;
  }
  .main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .name {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .meta {
    font-size: 13px;
    color: var(--text-secondary);
  }
  .badge {
    flex: none;
    font-size: 12px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 999px;
    background: var(--bg);
    color: var(--text-secondary);
  }
  .badge.completed {
    color: #1a7f37;
  }
  .badge.error {
    color: #c62828;
  }
  @media (prefers-color-scheme: dark) {
    .badge.completed {
      color: #4cd964;
    }
    .badge.error {
      color: #ff6b6b;
    }
  }
</style>
