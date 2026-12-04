// Writes the test examples (src/test/fixtures.ts) as files, for `pnpm dev:example`: a way to look at
// every screen before the suite writes its first real files. Usage: node scripts/example-data.ts <dir>
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { index, partialResults, recordings, results } from '../src/test/fixtures.ts'

const dir = process.argv[2]
if (!dir) throw new Error('Usage: node scripts/example-data.ts <dir>')
mkdirSync(join(dir, 'recordings'), { recursive: true })
writeFileSync(
  join(dir, 'latest.json'),
  JSON.stringify(process.env.PARTIAL ? partialResults() : results, null, 2),
)
writeFileSync(join(dir, 'recordings', 'index.json'), JSON.stringify(index, null, 2))
for (const [id, rec] of Object.entries(recordings))
  writeFileSync(join(dir, 'recordings', `${id}.json`), JSON.stringify(rec, null, 2))
console.log(`Example data in ${dir}`)
