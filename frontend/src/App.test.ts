import { render, screen } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import App from './App.svelte'

describe('App', () => {
  it('renders the app name as the heading', () => {
    render(App)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('HeadlessSlicer')
  })

  it('accepts a custom name', () => {
    render(App, { name: 'Test Printer' })

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Test Printer')
  })
})
