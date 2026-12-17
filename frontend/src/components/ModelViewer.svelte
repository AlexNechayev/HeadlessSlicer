<script lang="ts">
  /**
   * Read-only 3D view of the uploaded model on the printer's bed (HS-29). Shows geometry and
   * placement of the input file, not generated supports. three.js is loaded on demand.
   */
  import { onMount } from 'svelte'
  import { DEFAULT_BED, loaderKind, parseBed, webglAvailable, type Bed } from '../lib/modelViewer'
  import type { SceneHandle } from '../lib/modelScene'

  let {
    jobId,
    fileId,
    fileType,
    fileName,
    multiPlate = false,
  }: {
    jobId: string
    fileId: string
    fileType?: string | null
    fileName?: string | null
    multiPlate?: boolean
  } = $props()

  type Phase = 'loading' | 'ready' | 'error' | 'nowebgl'

  let phase = $state<Phase>('loading')
  let message = $state('')
  let bedNote = $state('')
  let notes = $state<string[]>([])
  let host: HTMLDivElement | undefined = $state()
  let handle: SceneHandle | null = null

  const base = () => `/api/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(fileId)}`

  async function fetchBed(signal: AbortSignal): Promise<Bed> {
    try {
      const res = await fetch('/api/profiles/bed', { signal })
      const bed = res.ok ? parseBed(await res.json()) : null
      if (bed) return bed
    } catch (e) {
      if (signal.aborted) throw e
    }
    bedNote = `Printer bed size unknown, showing a ${DEFAULT_BED.width}×${DEFAULT_BED.depth} mm bed.`
    return DEFAULT_BED
  }

  onMount(() => {
    const ctrl = new AbortController()
    void (async () => {
      const kind = loaderKind(fileType, fileName)
      if (!kind) {
        phase = 'error'
        message = 'This file type cannot be previewed.'
        return
      }
      if (!webglAvailable()) {
        phase = 'nowebgl'
        return
      }
      try {
        const [bed, res, scene] = await Promise.all([
          fetchBed(ctrl.signal),
          fetch(`${base()}/model`, { signal: ctrl.signal }),
          import('../lib/modelScene'),
        ])
        if (!res.ok) {
          throw new Error(
            res.status === 413
              ? 'This model is too large to preview.'
              : 'The model could not be downloaded.',
          )
        }
        const data = await res.arrayBuffer()
        if (ctrl.signal.aborted || !host) return
        handle = scene.createScene(host, { bed, kind, data })
        const { info } = handle
        if (info.plan === 'simplify') {
          notes.push(`Preview simplified (${info.triangles.toLocaleString()} triangles).`)
        } else if (info.plan === 'skip') {
          notes.push(
            `Model too detailed to draw (${info.triangles.toLocaleString()} triangles); showing its bounding box.`,
          )
        }
        if (kind === '3mf' && multiPlate) notes.push('All plates of the project are shown.')
        phase = 'ready'
      } catch (e) {
        if (ctrl.signal.aborted) return
        phase = 'error'
        message = e instanceof Error && e.message ? e.message : 'The preview failed to load.'
      }
    })()
    return () => {
      ctrl.abort()
      handle?.dispose()
      handle = null
    }
  })
</script>

<section class="viewer" aria-label="3D model preview">
  {#if phase === 'nowebgl'}
    <p class="msg" role="status">3D preview is not available: this browser has no WebGL.</p>
  {:else if phase === 'error'}
    <p class="msg" role="alert">{message}</p>
  {:else}
    <div class="stage">
      <div class="canvas" bind:this={host} role="img" aria-label="Model on the print bed"></div>
      {#if phase === 'loading'}<p class="overlay" role="status">Loading preview…</p>{/if}
      {#if phase === 'ready'}
        <button class="reset" type="button" onclick={() => handle?.reset()}>Reset view</button>
      {/if}
    </div>
    {#if phase === 'ready'}
      <p class="hint">
        Drag to rotate, pinch to zoom, two fingers to pan. Shows the model, not supports.
      </p>
      {#each notes as n (n)}<p class="hint" role="status">{n}</p>{/each}
      {#if bedNote}<p class="hint" role="status">{bedNote}</p>{/if}
    {/if}
  {/if}
</section>

<style>
  .viewer {
    display: grid;
    gap: 0.35rem;
  }
  .stage {
    position: relative;
    border-radius: 12px;
    overflow: hidden;
    background: #f2f2f7;
  }
  .canvas {
    width: 100%;
    aspect-ratio: 1;
    max-height: 60vh;
  }
  .overlay,
  .msg {
    margin: 0;
    color: var(--muted, #6b6b73);
    font-size: 0.9rem;
  }
  .overlay {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
  }
  .reset {
    position: absolute;
    top: 0.5rem;
    right: 0.5rem;
    min-height: 44px;
    padding: 0 0.9rem;
    border-radius: 10px;
    border: 0;
    background: rgb(255 255 255 / 0.85);
    color: inherit;
    font: inherit;
  }
  .hint {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted, #6b6b73);
  }
</style>
