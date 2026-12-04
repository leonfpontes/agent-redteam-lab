import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { index, results } from '../test/fixtures'
import { exampleFiles, renderApp } from '../test/render'

describe('the shell', () => {
  it('marks every number as an example while the files are examples', async () => {
    renderApp('/attacks')
    expect(await screen.findByRole('note')).toHaveTextContent(
      'Example data until the suite runs (uv run redteam-lab suite).',
    )
  })

  it('drops the band once the suite has written real files', async () => {
    const files = exampleFiles()
    files['/data/results/latest.json'] = { body: { ...results, example: false } }
    files['/data/recordings/index.json'] = { body: { ...index, example: false } }
    renderApp('/attacks', files)
    // The band shows while the files load, and goes once both are real. The page's heading can come
    // before the results file (it needs only the recordings), so the test waits for the band itself.
    expect(screen.getByRole('note')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('note')).toBeNull())
  })

  it('has the three tabs in the top bar and in the bottom bar, the current one marked', async () => {
    renderApp('/scoreboard')
    for (const nav of [
      screen.getByRole('navigation', { name: 'Product' }),
      screen.getByRole('navigation', { name: 'Product tabs' }),
    ]) {
      expect(
        within(nav)
          .getAllByRole('link')
          .map((a) => a.textContent),
      ).toEqual(['Attacks', 'Scoreboard', 'Live'])
      expect(within(nav).getByRole('link', { name: 'Scoreboard' })).toHaveAttribute('aria-current', 'page')
    }
    expect(await screen.findByText('Larkmoor Supply · support agent')).toBeInTheDocument()
  })

  it('toggles the theme and remembers it', async () => {
    const { user } = renderApp('/attacks')
    await user.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('agent-redteam-lab:theme')).toBe('dark')
  })

  it('an unknown address has its own page', async () => {
    renderApp('/nope')
    expect(await screen.findByRole('heading', { name: 'This page does not exist' })).toBeInTheDocument()
  })
})
