<script lang="ts">
  import {
    getStatus,
    isStandalone,
    loadPrefs,
    pushSupported,
    savePrefs,
    sendTest,
    subscribe,
    unsubscribe,
  } from '../lib/pushApi'
  import { PUSH_KINDS, type PushKind, type PushPrefs } from '../lib/pushPayload'

  let {
    fetchImpl = (...a: Parameters<typeof fetch>) => fetch(...a),
  }: { fetchImpl?: typeof fetch } = $props()

  const LABELS: Record<PushKind, string> = {
    complete: 'Print complete',
    error: 'Print failed',
    cancelled: 'Print cancelled',
    paused: 'Print paused',
  }

  const supported = pushSupported()
  const standalone = isStandalone()

  let permission = $state<NotificationPermission>(supported ? Notification.permission : 'default')
  let enabled = $state(false)
  let devices = $state(0)
  let busy = $state(false)
  let error = $state<string | null>(null)
  let testResult = $state<{ ok: boolean; text: string } | null>(null)
  let prefs = $state<PushPrefs>(loadPrefs())

  const blocked = $derived(permission === 'denied')

  async function refresh() {
    if (!supported || Notification.permission !== 'granted') {
      enabled = false
      return
    }
    try {
      const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription()
      if (!sub) {
        enabled = false
        return
      }
      const status = await getStatus(fetchImpl, sub.endpoint)
      enabled = status.subscribed
      devices = status.count
    } catch (e) {
      error = `Could not read notification status: ${(e as Error).message}`
    }
  }

  $effect(() => {
    void refresh()
  })

  async function enable() {
    busy = true
    error = null
    testResult = null
    try {
      // Must be requested directly from the tap (iOS requires a user gesture).
      permission = await Notification.requestPermission()
      if (permission !== 'granted') return
      await subscribe(fetchImpl)
      await savePrefs(prefs)
      await refresh()
    } catch (e) {
      error = `Could not enable notifications: ${(e as Error).message}`
    } finally {
      busy = false
    }
  }

  async function disable() {
    busy = true
    error = null
    testResult = null
    try {
      await unsubscribe(fetchImpl)
      enabled = false
      devices = Math.max(0, devices - 1)
    } catch (e) {
      error = `Could not disable notifications: ${(e as Error).message}`
    } finally {
      busy = false
    }
  }

  async function test() {
    busy = true
    error = null
    testResult = null
    try {
      const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription()
      if (!sub) throw new Error('this device is not subscribed')
      const r = await sendTest(fetchImpl, sub.endpoint)
      const failed = r.results.find((x) => !x.ok)
      testResult =
        r.sent > 0 && !failed
          ? { ok: true, text: 'Test notification sent. It should arrive in a moment.' }
          : {
              ok: false,
              text: `Test failed${failed?.error ? `: ${failed.error}` : ''}${failed?.removed ? ' (subscription expired, enable again)' : ''}.`,
            }
      if (failed?.removed) enabled = false
    } catch (e) {
      testResult = { ok: false, text: `Test failed: ${(e as Error).message}` }
    } finally {
      busy = false
    }
  }

  function toggle(kind: PushKind, value: boolean) {
    prefs = { ...prefs, [kind]: value }
    void savePrefs(prefs)
  }
</script>

<section class="section" aria-labelledby="notif-title">
  <h2 id="notif-title">Notifications</h2>
  <div class="card">
    {#if !supported}
      <p class="status off" data-testid="notif-status">Not available</p>
      <p class="hint" data-testid="notif-hint">
        {#if standalone}
          This browser does not support push notifications.
        {:else}
          Push notifications only work when the app runs from the Home Screen. In Safari tap Share,
          then Add to Home Screen, and open HeadlessSlicer from there. Requires iOS 16.4 or later.
        {/if}
      </p>
    {:else}
      <p class="status {enabled ? 'on' : 'off'}" data-testid="notif-status">
        {#if blocked}Blocked{:else if enabled}Enabled{:else}Disabled{/if}
      </p>
      {#if blocked}
        <p class="hint" data-testid="notif-blocked">
          Notifications are blocked for this app. To allow them, open iOS Settings, then
          Notifications, then HeadlessSlicer, and turn on Allow Notifications. Then come back here.
        </p>
      {:else if enabled}
        <p class="hint">
          This device receives print notifications ({devices} subscribed
          {devices === 1 ? 'device' : 'devices'}).
        </p>
      {:else}
        <p class="hint">Get a notification on this device when a print finishes or needs you.</p>
      {/if}

      {#if error}<p class="result error" role="alert">{error}</p>{/if}

      <div class="actions">
        {#if enabled}
          <button type="button" class="secondary" onclick={disable} disabled={busy}>Disable</button>
          <button type="button" class="primary" onclick={test} disabled={busy}>Send test</button>
        {:else}
          <button type="button" class="primary" onclick={enable} disabled={busy || blocked}>
            Enable notifications
          </button>
        {/if}
      </div>
      {#if testResult}
        <p class="result {testResult.ok ? 'ok' : 'error'}" role="status" data-testid="test-result">
          {testResult.text}
        </p>
      {/if}

      <fieldset>
        <legend>Notify me when</legend>
        {#each PUSH_KINDS as kind (kind)}
          <label class="row">
            <input
              type="checkbox"
              checked={prefs[kind]}
              onchange={(e) => toggle(kind, e.currentTarget.checked)}
            />
            {LABELS[kind]}
          </label>
        {/each}
      </fieldset>
    {/if}
  </div>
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

  .status {
    margin: 0;
    font-size: 17px;
    font-weight: 600;
  }

  .status.on {
    color: #1f8a4c;
  }

  .hint {
    margin: 0;
    font-size: 14px;
    line-height: 1.4;
    color: var(--text-secondary);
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

  fieldset {
    margin: 0;
    padding: 0;
    border: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  legend {
    padding: 0;
    margin-bottom: 4px;
    font-size: 15px;
    font-weight: 600;
  }

  .row {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 44px;
    font-size: 15px;
  }

  .row input {
    width: 22px;
    height: 22px;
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
