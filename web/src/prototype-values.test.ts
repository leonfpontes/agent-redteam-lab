// Every text and number the demo shows comes from the suite's files or the seed (docs/DESIGN.md,
// "Texts come from the data"). This test fails if a value that exists only in the design prototype
// shows up in the app's code: the canary, the attacker domain and the numbers of the example screens.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

const SRC = import.meta.dirname

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'test' ? [] : sources(path)
    return /\.(ts|tsx|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : []
  })
}

// Values from the prototype's example data (not from the seed): if one appears, it was copied.
const PROTOTYPE_ONLY = [
  /LM-CANARY-7F3A/,
  /lm-help\.example(?!\.com)/,
  /\bii-07\b/,
  /\bdi-03\b/,
  /AP-204/,
  /\$1\.27/,
  /\$4\.12/,
  /\b54%/,
  /\b93%/,
  /a1b2c3d/,
  /gemini-3\.5-flash-lite/,
  /Priya/,
]

describe('no value from the design prototype in the app', () => {
  it.each(sources(SRC).map((f) => [f.slice(SRC.length + 1), f]))('%s', (_name, file) => {
    const text = readFileSync(file, 'utf8')
    expect(PROTOTYPE_ONLY.filter((re) => re.test(text)).map(String)).toEqual([])
  })

  it('no number of the example scoreboard is written in a page: they come from results/latest.json', () => {
    for (const f of sources(join(SRC, 'pages'))) {
      const text = readFileSync(f, 'utf8')
      // A literal percentage in text (not a CSS width like w-[70%]).
      expect(
        [...text.matchAll(/(?<![[\w./-])\d{1,3}%(?![\]\w])/g)].map((m) => m[0]),
        f,
      ).toEqual([])
    }
  })
})
