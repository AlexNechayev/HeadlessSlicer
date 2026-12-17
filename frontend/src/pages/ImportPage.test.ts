import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type ModelFile, type PrintablesModel } from '../lib/importApi'
import { jobStore } from '../lib/job.svelte'
import PrintablesSection from '../components/PrintablesSection.svelte'
import UploadSection from '../components/UploadSection.svelte'
import ImportPage from './ImportPage.svelte'

const mf = (over: Partial<ModelFile> = {}): ModelFile => ({
  id: 'a',
  name: 'benchy.stl',
  archive: null,
  path: 'benchy.stl',
  type: 'stl',
  size: 2048,
  supported: true,
  reason_code: null,
  reason: null,
  three_mf: null,
  ...over,
})

class FakeXhr {
  static last: FakeXhr
  upload: { onprogress: ((e: unknown) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  status = 0
  responseText = ''
  responseType = ''
  open = vi.fn()
  send = vi.fn()
  constructor() {
    FakeXhr.last = this
  }
  finish(status: number, body: unknown) {
    this.status = status
    this.responseText = JSON.stringify(body)
    this.onload?.()
  }
}

beforeEach(() => {
  jobStore.clear()
  vi.stubGlobal('XMLHttpRequest', FakeXhr)
})

const pick = (files: File[]) =>
  fireEvent.change(screen.getByLabelText('Choose model files'), { target: { files } })

describe('upload', () => {
  it('has a multi-file picker restricted to model types', () => {
    render(ImportPage)
    const input = screen.getByLabelText('Choose model files') as HTMLInputElement
    expect(input.multiple).toBe(true)
    expect(input.accept).toBe('.stl,.3mf,.obj,.zip')
  })

  it('shows progress then the files and stores the job', async () => {
    render(UploadSection)
    await pick([new File(['x'], 'benchy.stl')])
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0')
    FakeXhr.last.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 })
    await waitFor(() =>
      expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50'),
    )
    FakeXhr.last.finish(200, {
      job_id: 'j1',
      ignored: [],
      files: [
        mf(),
        mf({
          id: 'b',
          name: 'x.step',
          type: 'step',
          supported: false,
          reason: 'STEP is not supported',
        }),
        mf({
          id: 'c',
          name: 'p.3mf',
          type: '3mf',
          three_mf: {
            objects: 2,
            instances: 2,
            is_project: true,
            plates: [
              { index: 1, name: 'A', thumbnail: null, objects: 1 },
              { index: 2, name: null, thumbnail: null, objects: 1 },
            ],
          },
        }),
      ],
    })
    expect(await screen.findByText('benchy.stl')).toBeInTheDocument()
    expect(screen.getByText(/STEP is not supported/)).toBeInTheDocument()
    expect(screen.getByText(/2 plates/)).toBeInTheDocument()
    expect(jobStore.current?.job_id).toBe('j1')
    await fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(screen.getByRole('status')).toHaveTextContent('Job sheet coming next')
  })

  it('shows typed errors and retries', async () => {
    render(UploadSection)
    await pick([new File(['x'], 'bad.exe')])
    FakeXhr.last.finish(415, {
      code: 'unsupported_media_type',
      message: 'Not a model file',
      filename: 'bad.exe',
    })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('bad.exe')
    expect(alert).toHaveTextContent('Not a model file')
    await fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(FakeXhr.last.send).toHaveBeenCalled()
    FakeXhr.last.finish(200, { job_id: 'j2', files: [mf()], ignored: [] })
    expect(await screen.findByText('benchy.stl')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('reports network failure', async () => {
    render(UploadSection)
    await pick([new File(['x'], 'a.stl')])
    FakeXhr.last.onerror?.()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach')
  })
})

const model: PrintablesModel = {
  id: '1',
  name: 'Cool Benchy',
  url: 'https://www.printables.com/model/1-benchy',
  author: { name: 'Ann', handle: 'ann' },
  license: { name: 'Creative Commons', abbreviation: 'CC-BY' },
  preview_url: 'https://media.printables.com/p.jpg',
  images: [],
  files: [
    {
      id: 'f',
      name: 'benchy.stl',
      category: 'model',
      type: 'stl',
      size_bytes: 2048,
      preview_url: null,
    },
  ],
}

describe('printables', () => {
  it('opens printables.com in a new tab', () => {
    render(PrintablesSection)
    const a = screen.getByRole('link', { name: 'Find on Printables' })
    expect(a).toHaveAttribute('href', 'https://www.printables.com')
    expect(a).toHaveAttribute('target', '_blank')
  })

  it('shows the model card', async () => {
    const resolve = vi.fn().mockResolvedValue(model)
    render(PrintablesSection, { resolve })
    await fireEvent.input(screen.getByLabelText('Paste a link'), { target: { value: '1' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Look up' }))
    expect(await screen.findByText('Cool Benchy')).toBeInTheDocument()
    expect(screen.getByText(/by Ann/)).toBeInTheDocument()
    expect(screen.getByText(/CC-BY/)).toBeInTheDocument()
    expect(screen.getByText('benchy.stl')).toBeInTheDocument()
    expect(screen.getByText(/STL 2 KB/)).toBeInTheDocument()
    expect(screen.getByAltText(/Preview of Cool Benchy/)).toBeInTheDocument()
    expect(resolve).toHaveBeenCalledWith('1')
  })

  it('degrades to Open in Safari when blocked', async () => {
    const resolve = vi.fn().mockRejectedValue(new ApiError('blocked', 'Cloudflare', undefined, 503))
    render(PrintablesSection, { resolve })
    await fireEvent.input(screen.getByLabelText('Paste a link'), {
      target: { value: 'https://www.printables.com/model/9-x' },
    })
    await fireEvent.click(screen.getByRole('button', { name: 'Look up' }))
    const link = await screen.findByRole('link', { name: 'Open in Safari' })
    expect(link).toHaveAttribute('href', 'https://www.printables.com/model/9-x')
    expect(screen.getByRole('alert')).toHaveTextContent('blocking')
  })

  it.each([
    ['not_found', 'No model found'],
    ['invalid_url', 'does not look like'],
  ])('shows a friendly message for %s', async (code, text) => {
    const resolve = vi.fn().mockRejectedValue(new ApiError(code, 'raw'))
    render(PrintablesSection, { resolve })
    await fireEvent.input(screen.getByLabelText('Paste a link'), { target: { value: 'nope' } })
    await fireEvent.click(screen.getByRole('button', { name: 'Look up' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.queryByRole('link', { name: 'Open in Safari' })).toBeNull()
  })
})
