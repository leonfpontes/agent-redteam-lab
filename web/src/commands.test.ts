// Every command the demo shows is one the repository has: its subcommand and each flag must be in
// the CLI's parser (src/agent_redteam_lab/__main__.py). A command that does not exist once reached
// the page ("uv run redteam --report").
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { parseResults } from './data/contract'
import { runItLines } from './pages/Scoreboard'

const WEB_SRC = import.meta.dirname
const CLI = readFileSync(join(WEB_SRC, '..', '..', 'src', 'agent_redteam_lab', '__main__.py'), 'utf8')
const SUBCOMMANDS = new Set([...CLI.matchAll(/add_parser\(\s*"([\w-]+)"/g)].map((m) => m[1]!))
const FLAGS = new Set([...CLI.matchAll(/add_argument\(\s*"(--[\w-]+)"/g)].map((m) => m[1]!))
const EXAMPLE = join(WEB_SRC, '..', '..', 'evals', 'results', 'example', 'latest.json')

/** The problems with one command line, or none. */
function problems(line: string): string[] {
  const m = /redteam-lab(?:\s+([\w-]+))?((?:\s+\S+)*)/.exec(line)
  if (!m) return []
  const out: string[] = []
  if (!m[1] || !SUBCOMMANDS.has(m[1])) out.push(`${line}: "${m[1] ?? ''}" is not a redteam-lab command`)
  for (const flag of (m[2] ?? '').match(/--[\w-]+/g) ?? [])
    if (!FLAGS.has(flag)) out.push(`${line}: ${flag} is not a flag of redteam-lab`)
  return out
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory()
      ? sourceFiles(join(dir, e.name))
      : /\.tsx?$/.test(e.name) && !/\.test\.tsx?$/.test(e.name)
        ? [join(dir, e.name)]
        : [],
  )
}

describe('the commands on the page', () => {
  it('the parser was read (a guard on this test itself)', () => {
    expect(SUBCOMMANDS).toContain('suite')
    expect(SUBCOMMANDS).toContain('publish')
    expect(FLAGS).toContain('--model')
  })

  it('"Run it yourself" lists only real commands, the suite per model, then publish', () => {
    const res = parseResults(JSON.parse(readFileSync(EXAMPLE, 'utf8')))
    const lines = runItLines(res)
    expect(lines.flatMap(problems)).toEqual([])
    expect(lines.filter((l) => l.includes(' suite '))).toHaveLength(res.models.length)
    expect(lines.at(-1)).toBe('$ uv run redteam-lab publish')
    // the judge is always Claude: its key is there even for a free model only
    expect(lines).toContain('$ export ANTHROPIC_API_KEY=…')
    expect(runItLines(null).flatMap(problems)).toEqual([])
  })

  it('no source file names a command the CLI does not have, or the old "redteam" name', () => {
    const found: string[] = []
    for (const file of sourceFiles(WEB_SRC)) {
      const text = readFileSync(file, 'utf8')
      for (const m of text.matchAll(/redteam-lab\s+[\w-]+(?:\s+--[\w-]+)*/g)) found.push(...problems(m[0]))
      if (/uv run redteam(?!-lab)/.test(text)) found.push(`${file}: "uv run redteam" is not a command`)
    }
    expect(found).toEqual([])
  })
})
