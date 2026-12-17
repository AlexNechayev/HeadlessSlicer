import { render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const dispose = vi.fn()
const reset = vi.fn()
const createScene = vi.fn((...args: [HTMLElement, unknown]) => ({
  args,
  info: { triangles: 10, shown: 10, plan: 'full' as const },
  reset,
  dispose,
}))
vi.mock('../lib/modelScene', () => ({
  createScene: (h: HTMLElement, o: unknown) => createScene(h, o),
}))

let webgl = true
vi.mock('../lib/modelViewer', async (orig) => ({
  ...(await orig<typeof import('../lib/modelViewer')>()),
  webglAvailable: () => webgl,
}))

import ModelViewer from './ModelViewer.svelte'

const props = { jobId: 'j1', fileId: 'f1', fileType: 'stl', fileName: 'a.stl' }
const bin = () => new Response(new ArrayBuffer(8), { status: 200 })
let bedRes: () => Response
let modelRes: () => Response
beforeEach(() => {
  webgl = true
  bedRes = () => new Response(JSON.stringify({ x0: 0, y0: 0, width: 180, depth: 180 }))
  modelRes = bin
  createScene.mockClear()
  dispose.mockClear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => (url.endsWith('/bed') ? bedRes() : modelRes())),
  )
})

describe('ModelViewer', () => {
  it('falls back when WebGL is unavailable', async () => {
    webgl = false
    render(ModelViewer, { props })
    expect(await screen.findByText(/no WebGL/)).toBeInTheDocument()
    expect(fetch).not.toHaveBeenCalled()
  })

  it('loads the model with the profile bed, then disposes on unmount', async () => {
    const { unmount } = render(ModelViewer, { props })
    expect(screen.getByText('Loading preview…')).toBeInTheDocument()
    await screen.findByRole('button', { name: 'Reset view' })
    expect(fetch).toHaveBeenCalledWith('/api/jobs/j1/files/f1/model', expect.anything())
    expect(createScene.mock.calls[0][1]).toMatchObject({ kind: 'stl', bed: { width: 180 } })
    expect(screen.queryByText(/bed size unknown/)).toBeNull()
    unmount()
    expect(dispose).toHaveBeenCalled()
  })

  it('notes the default bed when the profile has none', async () => {
    bedRes = () => new Response('{}', { status: 404 })
    render(ModelViewer, { props })
    expect(await screen.findByText(/256×256 mm bed/)).toBeInTheDocument()
    expect(createScene.mock.calls[0][1]).toMatchObject({ bed: { width: 256, depth: 256 } })
  })

  it('shows an error when the download fails', async () => {
    modelRes = () => new Response('{}', { status: 404 })
    render(ModelViewer, { props })
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be downloaded')
  })

  it('shows an error when the model cannot be parsed', async () => {
    createScene.mockImplementationOnce(() => {
      throw new Error('bad 3mf')
    })
    render(ModelViewer, { props })
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('bad 3mf'))
  })

  it('refuses unknown file types', async () => {
    render(ModelViewer, { props: { ...props, fileType: 'step', fileName: 'a.step' } })
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be previewed')
  })
})
