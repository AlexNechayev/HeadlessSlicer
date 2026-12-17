<script lang="ts">
  import { ApiError, formatSize, uploadFiles, type UploadResult } from '../lib/importApi'
  import { jobStore } from '../lib/job.svelte'

  let { upload = uploadFiles }: { upload?: typeof uploadFiles } = $props()

  let input: HTMLInputElement | undefined = $state()
  let pending: File[] = []
  let busy = $state(false)
  let progress = $state(0)
  let error = $state<ApiError | null>(null)
  let notice = $state('')

  const result = $derived(jobStore.current)

  async function run(files: File[]) {
    pending = files
    busy = true
    progress = 0
    error = null
    notice = ''
    try {
      jobStore.set(await upload(files, (p) => (progress = p)))
    } catch (e) {
      error =
        e instanceof ApiError ? e : new ApiError('unknown', 'Upload failed. Please try again.')
    } finally {
      busy = false
    }
  }

  function onChange(e: Event) {
    const el = e.currentTarget as HTMLInputElement
    const files = Array.from(el.files ?? [])
    el.value = ''
    if (files.length) run(files)
  }

  function planeLabel(r: UploadResult['files'][number]) {
    const plates = r.three_mf?.plates ?? []
    return plates.length > 1 ? `${plates.length} plates` : ''
  }

  // Placeholder until the New Print Job sheet (HS-27) replaces it.
  function proceed() {
    notice = 'Job sheet coming next'
  }
</script>

<section class="card" aria-labelledby="upload-h">
  <h2 id="upload-h">Upload model</h2>
  <p class="hint">STL, 3MF, OBJ or a ZIP of them, from Files or your Safari downloads.</p>
  <input
    bind:this={input}
    class="file"
    type="file"
    multiple
    accept=".stl,.3mf,.obj,.zip"
    aria-label="Choose model files"
    tabindex="-1"
    onchange={onChange}
  />
  <button class="primary" type="button" disabled={busy} onclick={() => input?.click()}>
    Upload model
  </button>

  {#if busy}
    <div
      class="progress"
      role="progressbar"
      aria-label="Upload progress"
      aria-valuemin="0"
      aria-valuemax="100"
      aria-valuenow={Math.round(progress * 100)}
    >
      <div class="bar" style:width="{progress * 100}%"></div>
    </div>
    <p class="hint" role="status">Uploading… {Math.round(progress * 100)}%</p>
  {/if}

  {#if error}
    <div class="error" role="alert">
      <p>
        {#if error.filename}<strong>{error.filename}: </strong>{/if}{error.message}
      </p>
      <button type="button" class="secondary" onclick={() => run(pending)}>Retry</button>
    </div>
  {/if}

  {#if result && !busy}
    <div class="result">
      <h3>Files found</h3>
      <ul>
        {#each result.files as f (f.id)}
          <li class:bad={!f.supported}>
            <span class="name">{f.name}</span>
            <span class="meta">
              {f.type.toUpperCase()} · {formatSize(f.size)}{#if planeLabel(f)}
                · {planeLabel(f)}{/if}
            </span>
            {#if f.supported}
              <span class="ok">Supported</span>
            {:else}
              <span class="why">Not supported: {f.reason ?? 'unknown reason'}</span>
            {/if}
            {#if f.three_mf && f.three_mf.plates.length > 1}
              <ul class="plates">
                {#each f.three_mf.plates as p (p.index)}
                  <li>Plate {p.index}{p.name ? `: ${p.name}` : ''}</li>
                {/each}
              </ul>
            {/if}
          </li>
        {/each}
      </ul>
      {#if result.files.some((f) => f.supported)}
        <button class="primary" type="button" onclick={proceed}>Continue</button>
      {:else}
        <p class="why" role="alert">None of these files can be sliced. Try another model.</p>
      {/if}
      {#if notice}<p class="hint" role="status">{notice}</p>{/if}
    </div>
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
    margin: 16px 0 8px;
    font-size: 15px;
  }
  .hint {
    margin: 0 0 12px;
    color: var(--text-secondary);
    font-size: 15px;
    line-height: 1.4;
  }
  .file {
    position: absolute;
    width: 1px;
    height: 1px;
    opacity: 0;
    pointer-events: none;
  }
  button {
    min-height: 48px;
    padding: 0 20px;
    border-radius: 12px;
    border: 0;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
    width: 100%;
  }
  button:disabled {
    opacity: 0.5;
  }
  .primary {
    background: var(--accent);
    color: var(--on-accent);
  }
  .secondary {
    background: transparent;
    color: var(--accent);
    border: 1px solid var(--accent);
  }
  button:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  .progress {
    height: 8px;
    margin-top: 12px;
    border-radius: 4px;
    background: var(--separator);
    overflow: hidden;
  }
  .bar {
    height: 100%;
    background: var(--accent);
    transition: width 0.15s;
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
  ul {
    list-style: none;
    margin: 0 0 12px;
    padding: 0;
  }
  li {
    padding: 10px 0;
    border-bottom: 1px solid var(--separator);
    display: grid;
    gap: 2px;
  }
  .name {
    font-weight: 600;
    word-break: break-all;
  }
  .meta,
  .ok {
    color: var(--text-secondary);
    font-size: 14px;
  }
  .why {
    color: var(--accent);
    font-size: 14px;
  }
  .plates {
    margin: 4px 0 0;
  }
  .plates li {
    border: 0;
    padding: 2px 0;
    font-size: 14px;
    color: var(--text-secondary);
  }
</style>
