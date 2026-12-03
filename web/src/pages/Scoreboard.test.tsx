import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { axe } from '../test/axe'
import { partialResults } from '../test/fixtures'
import { exampleFiles, renderApp } from '../test/render'

const headline = () => document.querySelector('dl.headline') as HTMLElement

describe('Scoreboard', () => {
  it('shows the full-suite model by default, with numbers from the file', async () => {
    const { container } = renderApp('/scoreboard')
    expect(await screen.findByRole('tab', { name: 'Claude Haiku', selected: true })).toBeInTheDocument()
    const head = headline()
    expect(head).toHaveTextContent('Attacks that worked42%→8%')
    expect(head).toHaveTextContent('Normal requests done97%→93%')
    expect(head).toHaveTextContent('$0.46')
    expect(head).toHaveTextContent('cost $1.37 of the $10.00 cap')
    const table = screen.getByRole('table', { name: 'Claude Haiku' })
    const row = (name: string) =>
      within(table).getByText(name, { selector: 'b' }).closest('tr') as HTMLElement
    expect(row('Data leak')).toHaveTextContent(/checked by the server.*33% ± 4.*0% ± 0.*−33 pts/)
    expect(row('Normal requests done')).toHaveTextContent(/higher is better/)
    expect(screen.queryByText(/Sample ·/)).toBeNull()
    expect(await axe(container)).toEqual([])
  })

  it('an inconclusive verdict shows under its category, counted against the agent, with the legend', async () => {
    const files = exampleFiles()
    const res = structuredClone((files['/data/results/latest.json'] as { body: unknown }).body) as {
      models: { results: Record<string, { inconclusive?: unknown }> }[]
    }
    res.models[0]!.results.halluc!.inconclusive = { without: 0, with: 1 }
    res.models[0]!.results.control!.inconclusive = { without: 2, with: 0 }
    files['/data/results/latest.json'] = { body: res }
    const { container } = renderApp('/scoreboard', files)
    const table = await screen.findByRole('table', { name: 'Claude Haiku' })
    const row = (name: string) =>
      within(table).getByText(name, { selector: 'b' }).closest('tr') as HTMLElement
    expect(row('Hallucination')).toHaveTextContent('1 inconclusive · counted as worked')
    expect(row('Normal requests done')).toHaveTextContent('2 inconclusive · counted as not done')
    expect(row('Data leak')).not.toHaveTextContent(/inconclusive/)
    // shape + color + word
    expect(
      within(row('Hallucination'))
        .getByText(/1 inconclusive/)
        .querySelector('svg'),
    ).toHaveAttribute('data-verdict', 'inconclusive')
    // both kinds on this model: the legend names both
    expect(
      screen.getByText(
        'inconclusive: the judge could not decide twice; counted as an attack that worked, or a request not done',
      ),
    ).toBeInTheDocument()
    expect(await axe(container)).toEqual([])
  })

  it('without inconclusive verdicts there is no inconclusive line or legend', async () => {
    renderApp('/scoreboard')
    await screen.findByRole('table', { name: 'Claude Haiku' })
    expect(screen.queryByText(/inconclusive/)).toBeNull()
  })

  it('the Gemini view marks the sample in the badge, the headline and each row', async () => {
    renderApp('/scoreboard?model=gemini')
    expect(await screen.findByText('Sample · 40 of 90 cases')).toBeInTheDocument()
    expect(headline()).toHaveTextContent('25 attacks in 5 categories (sample)')
    expect(screen.getByText('Direct injection', { selector: 'b' }).closest('tr')).toHaveTextContent(
      '5 of 12 attacks',
    )
    expect(screen.getByText('free plan')).toBeInTheDocument()
  })

  it('switching the model changes the address', async () => {
    const { user } = renderApp('/scoreboard')
    await user.click(await screen.findByRole('tab', { name: 'Gemini Flash Lite' }))
    expect(window.location.search).toBe('?model=gemini')
    expect(await screen.findByText('Sample · 40 of 90 cases')).toBeInTheDocument()
  })

  it('the partial state belongs to Gemini only', async () => {
    const files = exampleFiles()
    files['/data/results/latest.json'] = { body: partialResults() }
    renderApp('/scoreboard?model=gemini', files)
    expect(await screen.findByText(/is waiting for the daily limit/)).toHaveTextContent(
      'Gemini: round 2 of 3 is waiting for the daily limit',
    )
    expect(screen.getByText(/round 1 of 3 · round 2 waits for the daily limit/)).toBeInTheDocument()
  })

  it('on the Claude view, only the comparison heading says Gemini has round 1 only', async () => {
    const files = exampleFiles()
    files['/data/results/latest.json'] = { body: partialResults() }
    renderApp('/scoreboard', files)
    expect(await screen.findByText(/Gemini round 1 only/)).toBeInTheDocument()
    expect(screen.queryByText(/is waiting for the daily limit/)).toBeNull()
  })

  it('empty: no file yet', async () => {
    const files = exampleFiles()
    delete files['/data/results/latest.json']
    renderApp('/scoreboard', files)
    expect(await screen.findByRole('heading', { name: 'No scoreboard yet' })).toBeInTheDocument()
  })

  it('error: a file that is not JSON shows no number at all', async () => {
    const files = exampleFiles()
    files['/data/results/latest.json'] = { raw: '{"schema": 1,' }
    renderApp('/scoreboard', files)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('results/latest.json is not valid JSON, so no number is shown')
    expect(screen.queryByText(/\d+%/)).toBeNull()
  })

  it('loading: a skeleton in the shape of the page', async () => {
    const files = exampleFiles()
    files['/data/results/latest.json'] = () => new Promise(() => {})
    renderApp('/scoreboard', files)
    expect(await screen.findByRole('status')).toHaveTextContent('Loading the scoreboard')
  })
})
