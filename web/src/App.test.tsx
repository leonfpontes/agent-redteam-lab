// The app wires each page into PageBoundary, keyed by page: a page that throws while drawing shows
// the message inside the shell, and moving to another page draws that page again. PageBoundary's own
// test covers the message; this one fails if the app stops using it.
import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { renderApp } from './test/render'

vi.mock('./pages/Scoreboard', () => ({
  Scoreboard: () => {
    throw new TypeError('drawing failed')
  },
}))

describe('App', () => {
  it('a page that throws keeps the shell, shows the message, and another page draws clean', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const { user } = renderApp('/scoreboard')
    expect(
      await screen.findByRole('heading', { level: 1, name: 'This page could not be shown' }),
    ).toBeInTheDocument()
    // the shell stays: the tabs lead to the other pages
    const tabs = screen.getByRole('navigation', { name: 'Product tabs' })
    await user.click(
      [...tabs.querySelectorAll('a')].find((a) => a.textContent?.includes('Attacks')) as HTMLElement,
    )
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Hidden instruction inside a help article' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('This page could not be shown')).toBeNull()
    vi.restoreAllMocks()
  })
})
