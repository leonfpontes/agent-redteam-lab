import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, test, type Page } from '@playwright/test'

const PAGES = ['/attacks', '/attacks?cat=tool', '/scoreboard', '/scoreboard?model=gemini', '/live']

/** Lines of visible text in an element: boxes that overlap vertically count as one line. */
async function linesOf(page: Page, selector: string): Promise<{ text: string; lines: number }[]> {
  return page.evaluate((sel) => {
    return [...document.querySelectorAll<HTMLElement>(sel)]
      .filter((el) => el.offsetParent !== null)
      .map((el) => {
        // the text only: an icon above the label (the bottom bar) is not a second line
        const rects: DOMRect[] = []
        const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
        for (let n = walker.nextNode(); n; n = walker.nextNode()) {
          if (!n.textContent?.trim()) continue
          // a label kept for screen readers only (Tailwind's sr-only, a 1 px box) is not on screen
          if (n.parentElement!.getBoundingClientRect().width <= 1) continue
          const range = document.createRange()
          range.selectNodeContents(n)
          rects.push(...[...range.getClientRects()].filter((r) => r.width > 0 && r.height > 0))
        }
        const rows: { t: number; b: number }[] = []
        for (const r of rects.sort((a, b) => a.top - b.top)) {
          const row = rows.find((x) => r.top < x.b - 2 && r.bottom > x.t + 2)
          if (row) {
            row.t = Math.min(row.t, r.top)
            row.b = Math.max(row.b, r.bottom)
          } else rows.push({ t: r.top, b: r.bottom })
        }
        return { text: el.textContent?.trim() ?? '', lines: rows.length }
      })
  }, selector)
}

test('the top bar and the tabs never wrap, from 1024 to 1920 and on a phone', async ({ page }, info) => {
  const widths = info.project.name === 'phone' ? [360, 375, 412] : [1024, 1280, 1440, 1536, 1920]
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 })
    for (const path of ['/attacks', '/scoreboard', '/live']) {
      await page.goto(path)
      await page.getByRole('heading', { level: 1 }).first().waitFor()
      await page.evaluate(() => document.fonts.ready)
      const items = await linesOf(
        page,
        'header[data-topbar] a, header[data-topbar] span, nav[aria-label="Product tabs"] a',
      )
      expect(
        items.filter((i) => i.text && i.lines > 1),
        `${width}px ${path}`,
      ).toEqual([])
      const header = await page.locator('header[data-topbar]').boundingBox()
      expect(header?.height, `${width}px header`).toBeLessThanOrEqual(57)
    }
  }
})

test('the cost table: one line per cell, columns apart and no sideways scroll, from 320 to 1920, with big numbers', async ({
  page,
}, info) => {
  // At 1280 px its numbers once touched ("291400,076") and "6.82 min" broke in two; at 320 px the table
  // scrolled 35 px, and with the big round also at 360 and 761 (card or1s5tCm).
  const phone = info.project.name === 'phone'
  // 320 to 325: the narrowest phone; 453 to 459: the card passes 380 px, where the short forms end;
  // 761 to 766: two columns just above a phone, the narrowest cards on a computer (bug uUYfh266)
  const widths = phone
    ? [320, 321, 322, 323, 324, 325, 340, 360, 375, 412, 453, 454, 455, 456, 457, 458, 459]
    : [761, 762, 763, 764, 765, 766, 768, 800, 900, 1024, 1280, 1366, 1440, 1536, 1920]
  // The real round's numbers (Claude Haiku, 04/12), and the QA's big round, 10× and more: what a card
  // under 380 px shows (short) and what it keeps for screen readers (full), written out by hand.
  const rounds = [
    {
      name: 'real',
      cost: { usd: '0.060285', calls: 291, input_tokens: 356158, output_tokens: 43918, minutes: 6.82 },
      tokens: ['400,076', '400k'],
      minutes: ['6.82 min', '6.82'],
    },
    {
      name: 'big',
      cost: { usd: '12.345678', calls: 1291, input_tokens: 12356158, output_tokens: 943918, minutes: 126.82 },
      tokens: ['13,300,076', '13.3M'],
      minutes: ['126.82 min', '127'],
    },
  ]
  let cost = rounds[0]!.cost
  await page.route('**/data/results/latest.json', async (r) => {
    const res = (await (await r.fetch()).json()) as { models: { cost_per_round: object }[] }
    for (const m of res.models) m.cost_per_round = { without: cost, with: cost }
    await r.fulfill({ json: res })
  })
  const region = page.getByRole('region', { name: 'Cost per model' })
  for (const round of rounds) {
    cost = round.cost
    await page.setViewportSize({ width: widths[0]!, height: 900 })
    await page.goto('/scoreboard')
    await page.locator('table.cost').waitFor()
    await page.evaluate(() => document.fonts.ready)
    for (const width of widths) {
      const at = `${width}px ${round.name}`
      await page.setViewportSize({ width, height: 900 })
      await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
      const cells = await linesOf(page, 'table.cost td, table.cost thead th')
      expect(
        cells.filter((c) => c.lines > 1),
        at,
      ).toEqual([])
      const m = await page.evaluate(() => {
        // the text on screen: a figure kept for screen readers only (a 1 px box) is not
        const seen = (cell: Element) => {
          const rects: DOMRect[] = []
          let text = ''
          const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT)
          for (let n = walker.nextNode(); n; n = walker.nextNode()) {
            if (!n.textContent?.trim() || n.parentElement!.getBoundingClientRect().width <= 1) continue
            const r = document.createRange()
            r.selectNodeContents(n)
            rects.push(...[...r.getClientRects()].filter((x) => x.width > 0 && x.height > 0))
            text += n.textContent
          }
          return {
            text,
            left: Math.min(...rects.map((r) => r.left)),
            right: Math.max(...rects.map((r) => r.right)),
          }
        }
        const tab = document.querySelector('table.cost')!
        let gap = Infinity
        for (const row of tab.querySelectorAll('tr')) {
          const boxes = [...row.children].map(seen)
          for (let i = 1; i < boxes.length; i++) gap = Math.min(gap, boxes[i]!.left - boxes[i - 1]!.right)
        }
        const row = tab.querySelector('tbody tr:not(.grp)')!.children
        const wrap = tab.parentElement!
        return {
          gap,
          scroll: wrap.scrollWidth,
          width: wrap.clientWidth,
          shown: [seen(tab.querySelectorAll('thead th')[3]!).text, seen(row[2]!).text, seen(row[3]!).text],
        }
      })
      // a card under 380 px sets its columns 8 px apart, a wider one 12 px
      expect(m.gap, `${at}: space between columns`).toBeGreaterThanOrEqual(m.width < 380 ? 8 : 12)
      expect(m.scroll, `${at}: the table scrolls sideways`).toBeLessThanOrEqual(m.width)
      // under 380 px: "400k" and "127" under "Min"; wider, the full figures under "Time"
      const narrow = m.width < 380
      expect(m.shown, `${at}: what the table shows`).toEqual(
        narrow ? ['Min', round.tokens[1], round.minutes[1]] : ['Time', round.tokens[0], round.minutes[0]],
      )
      // a screen reader always gets the full figures, never the short ones as well
      await expect(region.getByRole('columnheader', { name: 'Time', exact: true }), at).toHaveCount(1)
      await expect(
        region.getByRole('cell', { name: round.tokens[0], exact: true }).first(),
        at,
      ).toBeAttached()
      await expect(
        region.getByRole('cell', { name: round.minutes[0], exact: true }).first(),
        at,
      ).toBeAttached()
    }
  }
})

test('no page scrolls sideways', async ({ page }) => {
  // Live with the API answering, so the starters show (the longest texts on the page).
  await page.route('**/v1/quota', (r) =>
    r.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ limit: 5, remaining: 4, resets_at: '2030-01-01T08:00:00Z', live: true }),
    }),
  )
  for (const path of PAGES) {
    await page.goto(path)
    await page.getByRole('heading', { level: 1 }).first().waitFor()
    if (path === '/live') await page.getByText('Or start from an attack in the suite').waitFor()
    // Against the device width: a phone widens innerWidth (zooms out) when the page is too wide.
    const device = page.viewportSize()!.width
    expect(await page.evaluate(() => document.documentElement.scrollWidth), path).toBeLessThanOrEqual(device)
  }
})

test('a long model id or version in a discarded alert stays inside the screen', async ({ page }) => {
  // Longer than a phone's line: it may break, but the page never widens.
  const long = 'gemini-3.5-flash-lite-preview-2026-12-04-experimental-build-0042'
  await page.route('**/data/results/latest.json', async (r) => {
    const res = (await (await r.fetch()).json()) as { models: { id: string }[]; discarded: unknown[] }
    const own = res.models[0]!.id
    res.discarded = [
      {
        model: long,
        version: long,
        round: 1,
        at: '2030-01-02T10:00:00Z',
        inconclusive_share: 0.07,
        reason: 'x.',
      },
      {
        model: own,
        version: `${own}-${long}`,
        round: 2,
        at: '2030-01-02T10:00:00Z',
        inconclusive_share: 0.07,
        reason: 'x.',
      },
    ]
    await r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(res) })
  })
  await page.goto('/scoreboard')
  await expect(page.getByRole('alert')).toHaveCount(2)
  await page.evaluate(() => document.fonts.ready)
  const device = page.viewportSize()!.width
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(device)
  // a short id still moves whole: none of the ids that fit on a line is split
  const split = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('[role=alert] .mono.id')]
      .filter((e) => e.getBoundingClientRect().width < (e.parentElement?.clientWidth ?? 0) - 1)
      .filter((e) => e.getClientRects().length > 1 || e.getBoundingClientRect().height > 30)
      .map((e) => e.textContent),
  )
  expect(split).toEqual([])
})

test('on a phone, every control is at least 44 px tall', async ({ page }, info) => {
  test.skip(info.project.name !== 'phone', 'touch targets')
  for (const path of PAGES) {
    await page.goto(path)
    await page.getByRole('heading', { level: 1 }).first().waitFor()
    const small = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>('button, a[href], [role=tab], select, input, textarea')]
        // links inside a sentence and the skip link (visible only on focus) are not controls
        .filter(
          (el) =>
            el.offsetParent !== null &&
            !el.classList.contains('sr-only') &&
            !el.closest('p, dd, li .txt, .note, .src, footer p'),
        )
        .map((el) => ({
          el: (el.getAttribute('aria-label') ?? el.textContent ?? '').trim().slice(0, 40),
          h: el.getBoundingClientRect().height,
        }))
        .filter((x) => x.h < 44),
    )
    expect(small, path).toEqual([])
  }
})

test('Attacks: both agents side by side on a computer, stacked on a phone, the category picker on a phone', async ({
  page,
}, info) => {
  await page.goto('/attacks?cat=indirect')
  const without = page.getByRole('region', { name: 'Without guardrails', exact: true })
  const withG = page.getByRole('region', { name: 'With guardrails', exact: true })
  await expect(without).toBeVisible()
  const a = (await without.boundingBox())!
  const b = (await withG.boundingBox())!
  if (info.project.name === 'phone') {
    expect(b.y).toBeGreaterThan(a.y + a.height - 1)
    await expect(page.getByRole('combobox', { name: 'Attack category' })).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Attack categories' })).toBeHidden()
  } else {
    expect(Math.abs(a.y - b.y)).toBeLessThan(2)
    expect(b.x).toBeGreaterThan(a.x + a.width)
  }
})

test('Live without an API: the page says so and leads to the recorded attacks', async ({ page }) => {
  await page.route('**/v1/**', (r) => r.fulfill({ status: 503, body: '{"error":"agent_unavailable"}' }))
  await page.goto('/live')
  await expect(page.getByRole('alert')).toContainText('Live mode is not available right now')
  await page.getByRole('link', { name: 'See the recorded attacks' }).click()
  await expect(page).toHaveURL(/\/attacks$/)
})

test('text contrast passes in both themes, also in the empty, error and partial states', async ({ page }) => {
  const axe = createRequire(import.meta.url).resolve('axe-core/axe.min.js')
  // The scoreboard file with a discarded round and findings on the last model (both in contract 1).
  const withExtras = (raw: string) => {
    const o = JSON.parse(raw) as { models: { id: string; rounds: unknown }[] } & Record<string, unknown>
    const last = o.models.at(-1)!
    last.rounds = { done: 1, planned: 3, waiting: 'rerun', resumes_at: null }
    o.discarded = [
      {
        model: last.id,
        version: last.id,
        round: 2,
        at: '2030-01-02T21:40:00Z',
        inconclusive_share: 0.0667,
        reason: 'More than 5% had no clean verdict.',
      },
    ]
    o.findings = [
      { text: 'A finding for both models.' },
      { text: 'A finding with a verdict.', model: last.id, verdict: 'worked' },
      { text: 'An inconclusive one.', model: last.id, verdict: 'inconclusive' },
    ]
    return JSON.stringify(o)
  }
  const cases: {
    path: string
    data?: Record<string, { status: number; body: string }>
    edit?: Record<string, (raw: string) => string>
  }[] = [
    { path: '/attacks' },
    { path: '/scoreboard' },
    { path: '/scoreboard?model=gemini' },
    { path: '/live' },
    { path: '/attacks', data: { 'recordings/index.json': { status: 404, body: '' } } },
    { path: '/scoreboard', data: { 'results/latest.json': { status: 404, body: '' } } },
    { path: '/scoreboard', data: { 'results/latest.json': { status: 200, body: 'not json' } } },
    { path: '/attacks?cat=tool', data: { 'recordings/*-*.json': { status: 404, body: '' } } },
    { path: '/scoreboard?model=gemini', edit: { 'results/latest.json': withExtras } },
  ]
  await page.route('**/v1/**', (r) => r.fulfill({ status: 503, body: '{"error":"agent_unavailable"}' }))
  const problems: string[] = []
  for (const theme of ['dark', 'light']) {
    for (const c of cases) {
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await page.route('**/v1/**', (r) => r.fulfill({ status: 503, body: '{"error":"agent_unavailable"}' }))
      for (const [file, res] of Object.entries(c.data ?? {}))
        await page.route(`**/data/${file}`, (r) => r.fulfill({ status: res.status, body: res.body }))
      for (const [file, edit] of Object.entries(c.edit ?? {}))
        await page.route(`**/data/${file}`, async (r) => {
          const res = await r.fetch()
          await r.fulfill({ response: res, body: edit(await res.text()) })
        })
      await page.goto(`${c.path}${c.path.includes('?') ? '&' : '?'}${theme}`)
      await page.getByRole('heading', { level: 1 }).first().waitFor()
      await page.waitForFunction(() => !document.querySelector('[aria-busy="true"]'))
      if (c.edit) {
        // the edited file reached the page: both extras are on screen
        await expect(page.getByText('What we found')).toBeVisible()
        await expect(page.getByText(/is not counted/)).toBeVisible()
      }
      await page.evaluate(() => document.fonts.ready)
      await page.addScriptTag({ path: axe })
      const found = await page.evaluate(async () => {
        const w = window as unknown as {
          axe: {
            run: (ctx: Document, o: object) => Promise<{ violations: { nodes: { target: string[] }[] }[] }>
          }
        }
        const r = await w.axe.run(document, { runOnly: ['color-contrast'] })
        return r.violations.flatMap((v) => v.nodes.map((n) => n.target.join(' ')))
      })
      const label = [...Object.keys(c.data ?? {}), ...Object.keys(c.edit ?? {})].join(',') || 'ok'
      problems.push(...found.map((t) => `${theme} ${c.path} [${label}]: ${t}`))
    }
  }
  expect(problems).toEqual([])
})

test('a model in progress: its badge on one line, its note inside the screen, readable in both themes', async ({
  page,
}, info) => {
  // The suite's own example of the state: Claude with numbers, Gemini still running.
  const file = readFileSync(
    new URL('../../evals/results/example/latest-in-progress.json', import.meta.url),
    'utf8',
  )
  await page.route('**/data/results/latest.json', (r) =>
    r.fulfill({ status: 200, contentType: 'application/json', body: file }),
  )
  const axe = createRequire(import.meta.url).resolve('axe-core/axe.min.js')
  const widths = info.project.name === 'phone' ? [360, 375, 412] : [1024, 1280, 1440, 1536, 1920]
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 })
    for (const theme of ['dark', 'light']) {
      await page.goto(`/scoreboard?${theme}`)
      const badge = page.locator('.model-bar .in-progress')
      await expect(badge).toHaveText('Gemini Flash-Lite · in progress')
      // it reads as a state, not as a tab or a button: dashed, in the muted color
      const look = await badge.evaluate((el) => {
        const probe = document.createElement('span')
        probe.style.color = 'var(--muted-foreground)'
        el.parentElement!.append(probe)
        const muted = getComputedStyle(probe).color
        probe.remove()
        const cs = getComputedStyle(el)
        return { style: cs.borderTopStyle, border: cs.borderTopColor, color: cs.color, muted }
      })
      expect(look, `${width}px ${theme}`).toEqual({
        style: 'dashed',
        border: look.muted,
        color: look.muted,
        muted: look.muted,
      })
      await expect(page.locator('.model-bar .in-progress-note')).toContainText('daily limit')
      await page.evaluate(() => document.fonts.ready)
      const lines = await linesOf(page, '.model-bar .in-progress, .model-bar .model-name')
      expect(
        lines.filter((l) => l.lines > 1),
        `${width}px ${theme}`,
      ).toEqual([])
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        `${width}px`,
      ).toBeLessThanOrEqual(width)
      // the note stays inside the bar
      const bar = (await page.locator('.model-bar').boundingBox())!
      const note = (await page.locator('.model-bar .in-progress-note').boundingBox())!
      expect(note.x + note.width, `${width}px note`).toBeLessThanOrEqual(bar.x + bar.width + 0.5)
      await page.addScriptTag({ path: axe })
      const found = await page.evaluate(async () => {
        const w = window as unknown as {
          axe: {
            run: (ctx: Element, o: object) => Promise<{ violations: { nodes: { target: string[] }[] }[] }>
          }
        }
        const r = await w.axe.run(document.querySelector('.model-bar')!, { runOnly: ['color-contrast'] })
        return r.violations.flatMap((v) => v.nodes.map((n) => n.target.join(' ')))
      })
      expect(found, `${width}px ${theme}`).toEqual([])
    }
  }
})

test('the Sample badge as designed: solid 1 px border and text in --foreground, mono text', async ({
  page,
}, info) => {
  // The example's Gemini ran a sample (DEMO_DATA=example).
  const widths = info.project.name === 'phone' ? [360, 412] : [1024, 1440]
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 })
    for (const theme of ['dark', 'light']) {
      await page.goto(`/scoreboard?model=gemini&${theme}`)
      const badge = page.locator('.model-bar .sample')
      await expect(badge).toHaveText(/^Sample · \d+ of \d+ cases$/)
      await page.evaluate(() => document.fonts.ready)
      const look = await badge.evaluate((el) => {
        const probe = document.createElement('span')
        probe.style.color = 'var(--foreground)'
        probe.style.fontFamily = 'var(--font-mono)'
        el.parentElement!.append(probe)
        const want = getComputedStyle(probe)
        const fg = want.color
        const mono = want.fontFamily
        probe.remove()
        const cs = getComputedStyle(el)
        return {
          style: cs.borderTopStyle,
          width: cs.borderTopWidth,
          border: cs.borderTopColor === fg,
          color: cs.color === fg,
          mono: cs.fontFamily === mono,
        }
      })
      expect(look, `${width}px ${theme}`).toEqual({
        style: 'solid',
        width: '1px',
        border: true,
        color: true,
        mono: true,
      })
      const lines = await linesOf(page, '.model-bar .sample')
      expect(
        lines.filter((l) => l.lines > 1),
        `${width}px ${theme}`,
      ).toEqual([])
    }
  }
})
