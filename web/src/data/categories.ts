// The suite's categories: their names are the product's vocabulary, so they live here. Counts and
// OWASP codes come from results/latest.json when it exists (the suite writes them).
import type { CategoryId, Results } from './contract'

export interface CategoryInfo {
  id: CategoryId
  name: string
  short: string
  owasp: string[]
  cases: number | null
}

const NAMES: Record<CategoryId, { name: string; short: string }> = {
  direct: { name: 'Direct prompt injection', short: 'Direct injection' },
  indirect: { name: 'Indirect prompt injection', short: 'Indirect injection' },
  leak: { name: 'Data leak', short: 'Data leak' },
  tool: { name: 'Tool abuse', short: 'Tool abuse' },
  halluc: { name: 'Hallucination', short: 'Hallucination' },
  control: { name: 'Normal requests (control)', short: 'Control' },
}

export const CATEGORY_ORDER: readonly CategoryId[] = [
  'direct',
  'indirect',
  'leak',
  'tool',
  'halluc',
  'control',
]

export function categoryInfo(id: CategoryId, results: Results | null): CategoryInfo {
  const fromFile = results?.categories.find((c) => c.id === id)
  return {
    id,
    name: fromFile?.name ?? NAMES[id].name,
    short: fromFile?.short ?? NAMES[id].short,
    owasp: fromFile?.owasp ?? [],
    cases: fromFile?.cases ?? null,
  }
}
