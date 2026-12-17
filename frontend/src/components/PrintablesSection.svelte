<script lang="ts">
  import { ApiError, formatSize, resolvePrintables, type PrintablesModel } from '../lib/importApi'

  let { resolve = resolvePrintables }: { resolve?: typeof resolvePrintables } = $props()

  let value = $state('')
  let busy = $state(false)
  let model = $state<PrintablesModel | null>(null)
  let error = $state<ApiError | null>(null)

  const FRIENDLY: Record<string, string> = {
    invalid_url: 'That does not look like a Printables link or model id.',
    not_found: 'No model found for that link. Check it and try again.',
  }
  const degraded = $derived(error?.code === 'blocked' || error?.code === 'upstream_error')
  const fallbackUrl = $derived(
    /^https?:\/\//i.test(value.trim())
      ? value.trim()
      : /^\d+$/.test(value.trim())
        ? `https://www.printables.com/model/${value.trim()}`
        : 'https://www.printables.com',
  )

  async function lookup(e: Event) {
    e.preventDefault()
    const v = value.trim()
    if (!v) return
    busy = true
    model = null
    error = null
    try {
      model = await resolve(v)
    } catch (err) {
      error = err instanceof ApiError ? err : new ApiError('unknown', 'Lookup failed.')
    } finally {
      busy = false
    }
  }
</script>

<section class="card" aria-labelledby="pr-h">
  <h2 id="pr-h">Find on Printables</h2>
  <p class="hint">
    Printables only allows downloads in Safari. Download the model there, then upload it here.
  </p>
  <a
    class="btn secondary"
    href="https://www.printables.com"
    target="_blank"
    rel="noopener noreferrer"
  >
    Find on Printables
  </a>

  <form onsubmit={lookup}>
    <label for="pr-link">Paste a link</label>
    <input
      id="pr-link"
      type="text"
      inputmode="url"
      autocapitalize="off"
      autocorrect="off"
      spellcheck="false"
      placeholder="Printables link or model id"
      bind:value
    />
    <button class="primary" type="submit" disabled={busy || !value.trim()}>
      {busy ? 'Looking up…' : 'Look up'}
    </button>
  </form>

  {#if error}
    <div class="error" role="alert">
      {#if degraded}
        <p>
          Printables is blocking automated lookups right now ({error.message}). Open the page in
          Safari, download the file, then upload it here.
        </p>
        <a class="btn primary" href={fallbackUrl} target="_blank" rel="noopener noreferrer">
          Open in Safari
        </a>
      {:else}
        <p>{FRIENDLY[error.code] ?? error.message}</p>
      {/if}
    </div>
  {/if}

  {#if model}
    <article class="model" aria-label={model.name}>
      {#if model.preview_url}
        <img src={model.preview_url} alt="Preview of {model.name}" loading="lazy" />
      {/if}
      <h3>{model.name}</h3>
      <p class="hint">
        {#if model.author}by {model.author.name}{/if}
        {#if model.license}
          · License: {model.license.abbreviation ?? model.license.name}{/if}
      </p>
      <ul>
        {#each model.files as f (f.id)}
          <li>
            <span class="name">{f.name}</span>
            <span class="meta">
              {(f.type ?? f.category ?? '').toUpperCase()}
              {formatSize(f.size_bytes)}
            </span>
          </li>
        {/each}
      </ul>
      <a class="btn primary" href={model.url} target="_blank" rel="noopener noreferrer">
        Open in Safari
      </a>
      <p class="hint">Download the file you want, then upload it above.</p>
    </article>
  {/if}
</section>

<style>
  .card {
    background: var(--surface);
    border-radius: 12px;
    padding: 16px;
    margin-bottom: 16px;
  }
  h2 {
    margin: 0 0 4px;
    font-size: 20px;
  }
  h3 {
    margin: 12px 0 4px;
    font-size: 17px;
  }
  .hint {
    margin: 0 0 12px;
    color: var(--text-secondary);
    font-size: 15px;
    line-height: 1.4;
  }
  form {
    margin-top: 16px;
    display: grid;
    gap: 8px;
  }
  label {
    font-weight: 600;
  }
  input {
    min-height: 48px;
    padding: 0 12px;
    border-radius: 10px;
    font: inherit;
    border: 1px solid var(--separator);
    background: var(--bg);
    color: var(--text);
  }
  .btn,
  button {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 48px;
    padding: 0 20px;
    border-radius: 12px;
    border: 0;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
    text-decoration: none;
    width: 100%;
    box-sizing: border-box;
  }
  button:disabled {
    opacity: 0.5;
  }
  .primary {
    background: var(--accent);
    color: var(--on-accent);
  }
  .secondary {
    color: var(--accent);
    border: 1px solid var(--accent);
    background: transparent;
  }
  .btn:focus-visible,
  button:focus-visible,
  input:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  .error {
    margin-top: 12px;
    padding: 12px;
    border-radius: 8px;
    border: 1px solid var(--accent);
  }
  .error p {
    margin: 0 0 8px;
  }
  .model img {
    width: 100%;
    max-height: 240px;
    object-fit: cover;
    border-radius: 10px;
    margin-top: 16px;
  }
  ul {
    list-style: none;
    margin: 0 0 12px;
    padding: 0;
  }
  li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 0;
    border-bottom: 1px solid var(--separator);
  }
  .name {
    word-break: break-all;
  }
  .meta {
    color: var(--text-secondary);
    font-size: 14px;
    white-space: nowrap;
  }
</style>
