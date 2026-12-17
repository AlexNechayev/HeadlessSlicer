import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import { PrintApiError } from '../lib/printApi'
import { snap } from '../lib/testing'
import PrintChecklist from './PrintChecklist.svelte'

type Props = Record<string, unknown>
const setup = (over: Props = {}) => {
  const props = {
    filamentLabel: 'Polymaker PLA',
    bedLabel: 'Textured PEI',
    mismatch: false,
    printer: snap(),
    onconfirm: vi.fn(() => Promise.resolve({})),
    ondone: vi.fn(),
    oncancel: vi.fn(),
    ...over,
  }
  const r = render(PrintChecklist, { props })
  return { ...r, props }
}
const start = () => screen.getByRole('button', { name: 'Start print' })
const tickAll = async () => {
  for (const c of screen.getAllByRole('checkbox')) await fireEvent.click(c)
}

describe('checklist', () => {
  it('locks Start until all three are ticked', async () => {
    setup()
    expect(start()).toBeDisabled()
    const boxes = screen.getAllByRole('checkbox')
    expect(boxes).toHaveLength(3)
    await fireEvent.click(boxes[0])
    await fireEvent.click(boxes[1])
    expect(start()).toBeDisabled()
    await fireEvent.click(boxes[2])
    expect(start()).toBeEnabled()
    await fireEvent.click(boxes[0])
    expect(start()).toBeDisabled()
  })

  it('shows filament and bed labels and focuses the heading', () => {
    setup()
    expect(screen.getByLabelText('Polymaker PLA is loaded')).toBeInTheDocument()
    expect(screen.getByLabelText('Correct build plate fitted (Textured PEI)')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Before you print' })).toHaveFocus()
  })

  it('flags a spool mismatch but still needs explicit confirmation', async () => {
    const { props } = setup({ mismatch: true, activeSpoolLabel: 'Generic PETG' })
    expect(screen.getByRole('alert')).toHaveTextContent(/Generic PETG/)
    await tickAll()
    expect(start()).toBeEnabled()
    await fireEvent.click(start())
    await waitFor(() => expect(props.ondone).toHaveBeenCalled())
    expect(props.onconfirm).toHaveBeenCalledWith({
      bed_clear: true,
      filament_loaded: true,
      plate_ok: true,
    })
  })

  it('shows a spinner while uploading', async () => {
    let resolve!: () => void
    setup({ onconfirm: () => new Promise<void>((r) => (resolve = r)) })
    await tickAll()
    await fireEvent.click(start())
    expect(await screen.findByText('Uploading to printer…')).toBeInTheDocument()
    expect(start()).toBeDisabled()
    resolve()
  })
})

describe('printer state', () => {
  it('shows busy with progress and blocks Start', async () => {
    setup({ printer: snap({ state: 'printing', progress: 0.42, eta_s: 4320 }) })
    await tickAll()
    expect(screen.getByTestId('busy')).toHaveTextContent('Printer busy — 42% · ETA 1h 12m')
    expect(start()).toBeDisabled()
  })

  it('treats paused as busy', () => {
    setup({ printer: snap({ state: 'paused', progress: 0.5, eta_s: 600 }) })
    expect(screen.getByTestId('busy')).toHaveTextContent('paused')
  })

  it('unblocks live when the printer goes idle', async () => {
    const { rerender } = setup({ printer: snap({ state: 'printing', progress: 0.1 }) })
    await tickAll()
    expect(start()).toBeDisabled()
    await rerender({ printer: snap({ state: 'ready_idle' }) })
    expect(start()).toBeEnabled()
    expect(screen.queryByTestId('busy')).toBeNull()
  })

  it.each([
    ['offline', /offline/i],
    ['error', /Klipper says: Heater fault/],
    ['shutdown', /Klipper says: Heater fault/],
  ] as const)('explains %s and blocks Start', async (state, re) => {
    setup({ printer: snap({ state, message: 'Heater fault' }) })
    await tickAll()
    expect(screen.getByTestId('printer-state')).toHaveTextContent(re)
    expect(start()).toBeDisabled()
  })
})

describe('errors', () => {
  const fail = async (e: PrintApiError) => {
    setup({ onconfirm: () => Promise.reject(e) })
    await tickAll()
    await fireEvent.click(start())
    return screen.findByTestId('start-error')
  }

  it.each([
    ['checklist_incomplete', /tick all three/],
    ['job_not_found', /no longer exists/],
    ['slice_not_found', /not finished/],
    ['slice_not_ready', /not finished/],
    ['slice_failed', /Slicing failed/],
    ['printer_error', /error.*Mainsail/],
    ['printer_offline', /offline/],
    ['upload_failed', /could not be sent.*boom/],
    ['network', /Could not reach/],
  ])('%s', async (code, re) => {
    const el = await fail(
      new PrintApiError(code, code === 'network' ? 'Could not reach the server.' : 'boom'),
    )
    expect(el).toHaveTextContent(re)
  })

  it('busy shows printer progress', async () => {
    const el = await fail(
      new PrintApiError('printer_busy', '', 409, {
        state: 'printing',
        progress: 0.42,
        eta_s: 4320,
      }),
    )
    expect(el).toHaveTextContent('Printer busy — 42% · ETA 1h 12m')
  })

  it('start_failed says the file is on the printer', async () => {
    const el = await fail(new PrintApiError('start_failed', 'Klipper not ready', 502))
    expect(el).toHaveTextContent(
      'The file is on the printer; you can start it from History or Mainsail',
    )
    expect(el).toHaveTextContent('Klipper not ready')
  })

  it('allows retry after an error', async () => {
    await fail(new PrintApiError('upload_failed', 'x', 502))
    expect(start()).toBeEnabled()
  })
})

describe('keyboard', () => {
  it('Escape cancels', async () => {
    const { props } = setup()
    await fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(props.oncancel).toHaveBeenCalled()
  })
})
