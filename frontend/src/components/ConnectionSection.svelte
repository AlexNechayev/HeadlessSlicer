<script lang="ts">
  import {
    getConnection,
    saveConnection,
    testConnection,
    type ConnectionTestResult,
  } from '../lib/settings'

  let {
    fetchImpl = (...a: Parameters<typeof fetch>) => fetch(...a),
  }: { fetchImpl?: typeof fetch } = $props()

  let url = $state('')
  let apiKey = $state('')
  let mainsail = $state('')
  let hasKey = $state(false)
  let loading = $state(true)
  let busy = $state<'test' | 'save' | null>(null)
  let result = $state<ConnectionTestResult | null>(null)
  let message = $state<{ kind: 'ok' | 'error'; text: string } | null>(null)

  $effect(() => {
    getConnection(fetchImpl)
      .then((s) => {
        url = s.moonraker_url ?? ''
        mainsail = s.mainsail_url ?? ''
        hasKey = s.has_api_key
      })
      .catch(() => (message = { kind: 'error', text: 'Could not load the saved settings.' }))
      .finally(() => (loading = false))
  })

  async function test() {
    busy = 'test'
    result = null
    message = null
    try {
      result = await testConnection(
        { moonraker_url: url.trim() || undefined, api_key: apiKey || undefined },
        fetchImpl,
      )
    } catch (e) {
      result = {
        ok: false,
        klippy_state: null,
        moonraker_version: null,
        error: (e as Error).message,
      }
    } finally {
      busy = null
    }
  }

  async function save(event: Event) {
    event.preventDefault()
    busy = 'save'
    message = null
    try {
      const saved = await saveConnection(
        {
          moonraker_url: url.trim(),
          ...(apiKey ? { api_key: apiKey } : {}),
          mainsail_url: mainsail.trim() || null,
        },
        fetchImpl,
      )
      url = saved.moonraker_url ?? ''
      mainsail = saved.mainsail_url ?? ''
      hasKey = saved.has_api_key
      apiKey = ''
      message = { kind: 'ok', text: 'Saved. The printer connection was restarted.' }
    } catch (e) {
      message = { kind: 'error', text: (e as Error).message }
    } finally {
      busy = null
    }
  }
</script>

<section class="section" aria-labelledby="conn-title">
  <h2 id="conn-title">Printer connection</h2>
  <form class="card" onsubmit={save}>
    <label>
      <span>Moonraker URL</span>
      <input
        type="url"
        inputmode="url"
        autocomplete="off"
        autocapitalize="none"
        placeholder="http://printer.local:7125"
        bind:value={url}
        disabled={loading}
        required
      />
    </label>
    <label>
      <span>API key <small>(optional)</small></span>
      <input
        type="password"
        autocomplete="off"
        placeholder={hasKey ? '••••••••' : 'Not set'}
        bind:value={apiKey}
        disabled={loading}
      />
      {#if hasKey}
        <small class="hint">Key saved. Leave empty to keep it.</small>
      {/if}
    </label>
    <label>
      <span>Mainsail URL <small>(optional)</small></span>
      <input
        type="url"
        inputmode="url"
        autocomplete="off"
        autocapitalize="none"
        placeholder="http://printer.local"
        bind:value={mainsail}
        disabled={loading}
      />
    </label>

    {#if result}
      <p class="result {result.ok ? 'ok' : 'error'}" role="status" data-testid="test-result">
        {#if result.ok}
          Connected. Klipper is {result.klippy_state}{result.moonraker_version
            ? `, Moonraker ${result.moonraker_version}`
            : ''}.
        {:else}
          {result.error}
        {/if}
      </p>
    {/if}
    {#if message}
      <p class="result {message.kind}" role="status">{message.text}</p>
    {/if}

    <div class="actions">
      <button type="button" class="secondary" onclick={test} disabled={loading || busy !== null}>
        {busy === 'test' ? 'Testing…' : 'Test connection'}
      </button>
      <button type="submit" class="primary" disabled={loading || busy !== null}>
        {busy === 'save' ? 'Saving…' : 'Save'}
      </button>
    </div>
  </form>
</section>

<style>
  .section h2 {
    margin: 0 0 8px 16px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--text-secondary);
  }

  .card {
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding: 16px;
    border-radius: 12px;
    background: var(--surface);
  }

  label {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 15px;
    font-weight: 600;
  }

  small {
    font-weight: 400;
    color: var(--text-secondary);
  }

  input {
    min-height: 44px;
    padding: 0 12px;
    border: 1px solid var(--separator);
    border-radius: 10px;
    background: var(--bg);
    color: var(--text);
    font: inherit;
    font-weight: 400;
  }

  input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }

  .result {
    margin: 0;
    font-size: 15px;
    line-height: 1.4;
  }

  .result.ok {
    color: #1f8a4c;
  }

  .result.error {
    color: #c62828;
  }

  .actions {
    display: flex;
    gap: 10px;
  }

  button {
    flex: 1;
    min-height: 44px;
    border: 0;
    border-radius: 10px;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }

  button:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .primary {
    background: var(--accent);
    color: var(--on-accent);
  }

  .secondary {
    background: var(--separator);
    color: var(--text);
  }
</style>
