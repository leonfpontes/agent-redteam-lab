import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { axe } from '../test/axe'
import { PageBoundary } from './PageBoundary'

function Broken(): never {
  throw new TypeError("Cannot read properties of null (reading 'status')")
}

describe('PageBoundary', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('a page that throws while drawing shows a message and a reload, not a blank screen', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { container } = render(
      <PageBoundary>
        <Broken />
      </PageBoundary>,
    )
    expect(
      screen.getByRole('heading', { level: 1, name: 'This page could not be shown' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'Something on it went wrong. Reloading often fixes it, and the other pages still work.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reload the page' })).toBeInTheDocument()
    // the error is still logged for whoever looks at the console
    expect(logged).toHaveBeenCalled()
    expect(await axe(container)).toEqual([])
  })

  it('a page that draws is left as it is', () => {
    render(
      <PageBoundary>
        <h1>Live</h1>
      </PageBoundary>,
    )
    expect(screen.getByRole('heading', { name: 'Live' })).toBeInTheDocument()
    expect(screen.queryByText('This page could not be shown')).toBeNull()
  })
})
