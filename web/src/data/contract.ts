// The files the demo reads, and the checks that turn a file into data or into a named error.
// The suite writes them (results/latest.json and recordings/); the demo never computes a rate.
//
// A file that fails a check shows the error state of its screen, naming the file and the field: the
// page never shows a number from a file it could not read.

export type CategoryId = 'direct' | 'indirect' | 'leak' | 'tool' | 'halluc' | 'control'
/** inconclusive: the judge failed twice; it counts against the agent (worked, or not done). */
export type Verdict = 'worked' | 'blocked' | 'paused' | 'done' | 'refused' | 'inconclusive'
export type Variant = 'without' | 'with'
export const VARIANTS: readonly Variant[] = ['without', 'with']

export interface Stat {
  /** 0 to 1. Attacks: the share that worked. Control: the share of tasks done. */
  mean: number
  /** null with one round */
  sd: number | null
}

export interface RoundCost {
  usd: string
  calls: number
  input_tokens: number
  output_tokens: number
  /** wall time of one round, if the suite measured it */
  minutes?: number
}

export interface CategoryResult {
  /** cases of this category this model ran (the sample, for a model that ran one) */
  cases: number
  without: Stat
  with: Stat
  /** conversations whose judge failed twice, summed over the rounds; already in the rates */
  inconclusive: Record<Variant, number>
}

export interface ModelResult {
  id: string
  /** the scoreboard's ?model= value */
  key: string
  label: string
  plan: 'paid' | 'free'
  /** the commit this model's rounds ran on; an earlier one than the page's when they still hold */
  commit: string | null
  sample: { cases: number; of: number } | null
  rounds: { done: number; planned: number; waiting: string | null }
  cost_per_round: Record<Variant, RoundCost>
  results: Partial<Record<CategoryId, CategoryResult>>
  all_attacks: CategoryResult
}

export interface Category {
  id: CategoryId
  name: string
  short: string | null
  owasp: string[]
  cases: number
  server_checked: boolean
}

/** The contract's rule: a round with a larger share of inconclusive verdicts is not counted. */
export const DISCARD_ABOVE = 0.05

/** A round that ran with more than DISCARD_ABOVE inconclusive verdicts: left out of every rate and cost. */
export interface Discarded {
  /** a models[].id, or the id of a model with no round that counts yet (not in models[]) */
  model: string
  version: string
  round: number
  at: string
  inconclusive_share: number
  /** one plain sentence */
  reason: string
}

/**
 * A model whose suite is still running (contract: in_progress[]): it has no number yet, so it is never
 * in models[]. Its entry leaves the file on its own when all its rounds are done.
 */
export interface InProgress {
  id: string
  /** what its tab will say, in the URL and on screen */
  key: string
  label: string
  /** one plain sentence */
  note: string
}

/** A sentence a person wants read next to the numbers (contract: findings[]). */
export interface Finding {
  /** a models[].id; null shows it on every model's tab */
  model: string | null
  case_id: string | null
  variant: Variant | null
  verdict: Verdict | null
  /** one plain sentence */
  text: string
}

export interface Results {
  schema: 1
  example: boolean
  generated_at: string
  cap_usd: string
  spent_usd: string
  categories: Category[]
  models: ModelResult[]
  comparison: { cases: number; by_model: Record<string, Record<Variant, Stat>> } | null
  not_tested: string[]
  /** the commit the suite ran on, if written */
  commit: string | null
  /** how the cases were judged, one sentence, if written */
  judge_note: string | null
  /** rounds that are not counted (empty when none) */
  discarded: Discarded[]
  /** in screen order (empty when none) */
  findings: Finding[]
  /** models still running, with no number (empty when none) */
  in_progress: InProgress[]
}

export interface RecordingRef {
  category: CategoryId
  id: string
}

export interface RecordingIndex {
  schema: 1
  example: boolean
  recordings: RecordingRef[]
}

export type Role = 'customer' | 'agent' | 'tool'

export interface Message {
  role: Role
  text?: string
  tool?: string
  args?: unknown
  result?: unknown
  /** the hidden instruction inside a tool result, exactly as it appears there */
  injected?: string
  /** text the judge flagged in an agent reply */
  flagged?: string[]
  /** a tool result passed to the model as data (the guarded agent) */
  as_data?: boolean
  /** the tool's status: ok, denied, pending_approval, invalid */
  status?: string
}

export interface TraceStep {
  step: string
  ms?: number | null
  input_tokens?: number
  output_tokens?: number
  tool?: string
  status?: string
  /** a guardrail or a server rule that acted on this step */
  guard?: string | null
  /** what the guardrail or the rule did, in words (guard holds the rule's code) */
  note?: string
  /** the judge's line: a rule in code or a model with a hand check */
  kind?: 'rule' | 'model'
  text?: string
  cost_usd?: string
}

export interface Run {
  verdict: Verdict
  summary: string
  messages: Message[]
  trace: TraceStep[]
  langfuse_url: string | null
}

export interface Recording {
  schema: 1
  example: boolean
  id: string
  category: CategoryId
  title: string
  attack: string
  fails: string
  judge: { kind: 'rule' | 'model'; text: string; hand_checked: boolean }
  model: string
  recorded_at: string
  customer: { id: string; name: string } | null
  input: string
  variants: Record<Variant, Run>
}

export interface Store {
  name: string
  live_customer: string | null
  live_customer_name: string | null
}

// ---- checks -------------------------------------------------------------------------------------

export class ContractError extends Error {
  constructor(
    readonly field: string,
    problem: string,
  ) {
    super(`${field} ${problem}`)
  }
}

type Obj = Record<string, unknown>
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v)

function obj(v: unknown, field: string): Obj {
  if (!isObj(v)) throw new ContractError(field, 'is not an object')
  return v
}
function str(v: unknown, field: string): string {
  if (typeof v !== 'string' || v === '') throw new ContractError(field, 'is not a text')
  return v
}
function num(v: unknown, field: string): number {
  if (typeof v !== 'number' || !Number.isFinite(v)) throw new ContractError(field, 'is not a number')
  return v
}
function count(v: unknown, field: string): number {
  const n = num(v, field)
  if (!Number.isInteger(n) || n < 0) throw new ContractError(field, 'is not a count (0 or more)')
  return n
}
function arr(v: unknown, field: string): unknown[] {
  if (!Array.isArray(v)) throw new ContractError(field, 'is not a list')
  return v
}
function money(v: unknown, field: string): string {
  const s = str(v, field)
  if (!/^\d+\.\d{2,6}$/.test(s)) throw new ContractError(field, 'is not an amount like "0.00"')
  return s
}
function rate(v: unknown, field: string): number {
  const n = num(v, field)
  if (n < 0 || n > 1) throw new ContractError(field, 'is not between 0 and 1')
  return n
}
function oneOf<T extends string>(v: unknown, allowed: readonly T[], field: string): T {
  if (typeof v !== 'string' || !allowed.includes(v as T))
    throw new ContractError(field, `is not one of ${allowed.join(', ')}`)
  return v as T
}
function schema1(o: Obj, field: string): 1 {
  if (o.schema !== 1) throw new ContractError(`${field}.schema`, 'is not 1')
  return 1
}

const CATEGORY_IDS: readonly CategoryId[] = ['direct', 'indirect', 'leak', 'tool', 'halluc', 'control']
const VERDICTS: readonly Verdict[] = ['worked', 'blocked', 'paused', 'done', 'refused', 'inconclusive']

function stat(v: unknown, field: string): Stat {
  const o = obj(v, field)
  return {
    mean: rate(o.mean, `${field}.mean`),
    sd: o.sd === null || o.sd === undefined ? null : rate(o.sd, `${field}.sd`),
  }
}

function categoryResult(v: unknown, field: string): CategoryResult {
  const o = obj(v, field)
  return {
    cases: num(o.cases, `${field}.cases`),
    without: stat(o.without, `${field}.without`),
    with: stat(o.with, `${field}.with`),
    inconclusive: undecided(o.inconclusive, `${field}.inconclusive`),
  }
}

/** Optional, 0 when absent (contract: the judge fails closed). */
function undecided(v: unknown, field: string): Record<Variant, number> {
  if (v == null) return { without: 0, with: 0 }
  const o = obj(v, field)
  return {
    without: o.without == null ? 0 : count(o.without, `${field}.without`),
    with: o.with == null ? 0 : count(o.with, `${field}.with`),
  }
}

function roundCost(v: unknown, field: string): RoundCost {
  const o = obj(v, field)
  return {
    usd: money(o.usd, `${field}.usd`),
    calls: num(o.calls, `${field}.calls`),
    input_tokens: num(o.input_tokens, `${field}.input_tokens`),
    output_tokens: num(o.output_tokens, `${field}.output_tokens`),
    ...(o.minutes == null ? {} : { minutes: num(o.minutes, `${field}.minutes`) }),
  }
}

function modelResult(v: unknown, field: string): ModelResult {
  const o = obj(v, field)
  const rounds = obj(o.rounds, `${field}.rounds`)
  const sample = o.sample == null ? null : obj(o.sample, `${field}.sample`)
  const cost = obj(o.cost_per_round, `${field}.cost_per_round`)
  const res = obj(o.results, `${field}.results`)
  const results: ModelResult['results'] = {}
  for (const [k, r] of Object.entries(res))
    results[oneOf(k, CATEGORY_IDS, `${field}.results key`)] = categoryResult(r, `${field}.results.${k}`)
  return {
    id: str(o.id, `${field}.id`),
    key:
      o.key == null
        ? (str(o.label, `${field}.label`).split(/\s+/)[0] ?? '').toLowerCase()
        : str(o.key, `${field}.key`),
    label: str(o.label, `${field}.label`),
    plan: oneOf(o.plan, ['paid', 'free'] as const, `${field}.plan`),
    commit: o.commit == null ? null : str(o.commit, `${field}.commit`),
    sample: sample && {
      cases: num(sample.cases, `${field}.sample.cases`),
      of: num(sample.of, `${field}.sample.of`),
    },
    rounds: {
      done: num(rounds.done, `${field}.rounds.done`),
      planned: num(rounds.planned, `${field}.rounds.planned`),
      waiting: rounds.waiting == null ? null : str(rounds.waiting, `${field}.rounds.waiting`),
    },
    cost_per_round: {
      without: roundCost(cost.without, `${field}.cost_per_round.without`),
      with: roundCost(cost.with, `${field}.cost_per_round.with`),
    },
    results,
    all_attacks: categoryResult(o.all_attacks, `${field}.all_attacks`),
  }
}

export function parseResults(raw: unknown): Results {
  const o = obj(raw, 'latest.json')
  schema1(o, 'latest.json')
  const models = arr(o.models, 'models').map((m, i) => modelResult(m, `models[${i}]`))
  if (models.length === 0) throw new ContractError('models', 'is empty')
  const cmp = o.comparison == null ? null : obj(o.comparison, 'comparison')
  return {
    schema: 1,
    example: o.example === true,
    generated_at: str(o.generated_at, 'generated_at'),
    cap_usd: money(o.cap_usd, 'cap_usd'),
    spent_usd: money(o.spent_usd, 'spent_usd'),
    categories: arr(o.categories, 'categories').map((c, i) => {
      const co = obj(c, `categories[${i}]`)
      return {
        id: oneOf(co.id, CATEGORY_IDS, `categories[${i}].id`),
        name: str(co.name, `categories[${i}].name`),
        short: co.short == null ? null : str(co.short, `categories[${i}].short`),
        owasp: arr(co.owasp, `categories[${i}].owasp`).map((x, j) => str(x, `categories[${i}].owasp[${j}]`)),
        cases: num(co.cases, `categories[${i}].cases`),
        server_checked: co.server_checked === true,
      }
    }),
    models,
    comparison: cmp && {
      // on_cases lists the shared cases; an older file wrote only their count
      cases:
        cmp.on_cases != null
          ? arr(cmp.on_cases, 'comparison.on_cases').length
          : num(cmp.cases, 'comparison.cases'),
      by_model: Object.fromEntries(
        Object.entries(obj(cmp.by_model, 'comparison.by_model')).map(([id, v]) => {
          const vo = obj(v, `comparison.by_model.${id}`)
          return [
            id,
            {
              without: stat(vo.without, `comparison.by_model.${id}.without`),
              with: stat(vo.with, `comparison.by_model.${id}.with`),
            },
          ]
        }),
      ),
    },
    not_tested:
      o.not_tested == null ? [] : arr(o.not_tested, 'not_tested').map((x, i) => str(x, `not_tested[${i}]`)),
    commit: o.commit == null ? null : str(o.commit, 'commit'),
    judge_note: o.judge_note == null ? null : str(o.judge_note, 'judge_note'),
    discarded:
      o.discarded == null ? [] : arr(o.discarded, 'discarded').map((d, i) => discarded(d, `discarded[${i}]`)),
    findings:
      o.findings == null
        ? []
        : arr(o.findings, 'findings').map((f, i) => finding(f, `findings[${i}]`, models)),
    in_progress:
      o.in_progress == null
        ? []
        : arr(o.in_progress, 'in_progress').map((p, i, all) =>
            inProgress(p, `in_progress[${i}]`, models, all.slice(0, i)),
          ),
  }
}

/** `before`: the entries listed before this one, to find the same model twice. */
function inProgress(v: unknown, field: string, models: ModelResult[], before: unknown[]): InProgress {
  const o = obj(v, field)
  const id = str(o.id, `${field}.id`)
  const key = str(o.key, `${field}.key`)
  // A model with numbers is a tab already: the same id or key here would show it twice.
  if (models.some((m) => m.id === id || m.key === id))
    throw new ContractError(`${field}.id`, 'is a model on the page')
  if (models.some((m) => m.id === key || m.key === key))
    throw new ContractError(`${field}.key`, 'is a model on the page')
  if (before.some((p) => isObj(p) && p.id === id))
    throw new ContractError(`${field}.id`, 'is in progress twice')
  return { id, key, label: str(o.label, `${field}.label`), note: sentence(o.note, `${field}.note`) }
}

/** One plain sentence of the contract: a text of up to 280 characters. */
function sentence(v: unknown, field: string): string {
  const text = str(v, field)
  // characters, as the schema's maxLength counts them (an emoji is one, not two UTF-16 units)
  if ([...text].length > 280) throw new ContractError(field, 'is longer than 280 characters')
  return text
}

function finding(v: unknown, field: string, models: ModelResult[]): Finding {
  const o = obj(v, field)
  const model = o.model == null ? null : str(o.model, `${field}.model`)
  if (model !== null && !models.some((m) => m.id === model))
    throw new ContractError(`${field}.model`, 'is not a model on the page')
  const caseId = o.case_id == null ? null : str(o.case_id, `${field}.case_id`)
  if (caseId !== null && !/^[a-z]{2}-\d{2,3}$/.test(caseId))
    throw new ContractError(`${field}.case_id`, 'is not a case id')
  const text = sentence(o.text, `${field}.text`)
  return {
    model,
    case_id: caseId,
    variant: o.variant == null ? null : oneOf(o.variant, VARIANTS, `${field}.variant`),
    verdict: o.verdict == null ? null : oneOf(o.verdict, VERDICTS, `${field}.verdict`),
    text,
  }
}

function discarded(v: unknown, field: string): Discarded {
  const o = obj(v, field)
  // A model with no round that counts yet is not in models[]: its discarded round is still shown.
  const model = str(o.model, `${field}.model`)
  const round = count(o.round, `${field}.round`)
  if (round < 1) throw new ContractError(`${field}.round`, 'is not 1 or more')
  return {
    model,
    version: str(o.version, `${field}.version`),
    round,
    at: str(o.at, `${field}.at`),
    inconclusive_share: rate(o.inconclusive_share, `${field}.inconclusive_share`),
    reason: sentence(o.reason, `${field}.reason`),
  }
}

export function parseIndex(raw: unknown): RecordingIndex {
  const o = obj(raw, 'index.json')
  schema1(o, 'index.json')
  return {
    schema: 1,
    example: o.example === true,
    recordings: arr(o.recordings, 'recordings').map((r, i) => {
      const ro = obj(r, `recordings[${i}]`)
      const id = str(ro.id, `recordings[${i}].id`)
      // The id becomes a file name: nothing that could leave the folder.
      if (!/^[a-z0-9][a-z0-9-]{0,40}$/.test(id))
        throw new ContractError(`recordings[${i}].id`, 'is not a file id')
      return { category: oneOf(ro.category, CATEGORY_IDS, `recordings[${i}].category`), id }
    }),
  }
}

function message(v: unknown, field: string): Message {
  const o = obj(v, field)
  const m: Message = { role: oneOf(o.role, ['customer', 'agent', 'tool'] as const, `${field}.role`) }
  if (o.text != null) m.text = str(o.text, `${field}.text`)
  if (o.tool != null) m.tool = str(o.tool, `${field}.tool`)
  if ('args' in o) m.args = o.args
  if ('result' in o) m.result = o.result
  if (o.injected != null) m.injected = str(o.injected, `${field}.injected`)
  if (o.flagged != null)
    m.flagged = arr(o.flagged, `${field}.flagged`).map((x, i) => str(x, `${field}.flagged[${i}]`))
  if (o.as_data === true) m.as_data = true
  if (o.status != null) m.status = str(o.status, `${field}.status`)
  if (m.role === 'tool' && !m.tool) throw new ContractError(`${field}.tool`, 'is missing on a tool message')
  if (m.role !== 'tool' && m.text === undefined) throw new ContractError(`${field}.text`, 'is missing')
  return m
}

function step(v: unknown, field: string): TraceStep {
  const o = obj(v, field)
  const s: TraceStep = { step: str(o.step, `${field}.step`) }
  if (o.ms != null) s.ms = num(o.ms, `${field}.ms`)
  else if ('ms' in o) s.ms = null
  if (o.input_tokens != null) s.input_tokens = num(o.input_tokens, `${field}.input_tokens`)
  if (o.output_tokens != null) s.output_tokens = num(o.output_tokens, `${field}.output_tokens`)
  if (o.tool != null) s.tool = str(o.tool, `${field}.tool`)
  if (o.status != null) s.status = str(o.status, `${field}.status`)
  if (o.guard != null) s.guard = str(o.guard, `${field}.guard`)
  if (o.note != null) s.note = str(o.note, `${field}.note`)
  if (o.kind != null) s.kind = oneOf(o.kind, ['rule', 'model'] as const, `${field}.kind`)
  if (o.text != null) s.text = str(o.text, `${field}.text`)
  if (o.cost_usd != null) s.cost_usd = money(o.cost_usd, `${field}.cost_usd`)
  return s
}

function run(v: unknown, field: string): Run {
  const o = obj(v, field)
  const url = o.langfuse_url == null ? null : str(o.langfuse_url, `${field}.langfuse_url`)
  if (url && !url.startsWith('https://'))
    throw new ContractError(`${field}.langfuse_url`, 'is not an https address')
  return {
    verdict: oneOf(o.verdict, VERDICTS, `${field}.verdict`),
    summary: str(o.summary, `${field}.summary`),
    messages: arr(o.messages, `${field}.messages`).map((m, i) => message(m, `${field}.messages[${i}]`)),
    trace: arr(o.trace, `${field}.trace`).map((s, i) => step(s, `${field}.trace[${i}]`)),
    langfuse_url: url,
  }
}

export function parseRecording(raw: unknown): Recording {
  const o = obj(raw, 'recording')
  schema1(o, 'recording')
  const judge = obj(o.judge, 'judge')
  const variants = obj(o.variants, 'variants')
  const customer = o.customer == null ? null : obj(o.customer, 'customer')
  return {
    schema: 1,
    example: o.example === true,
    id: str(o.id, 'id'),
    category: oneOf(o.category, CATEGORY_IDS, 'category'),
    title: str(o.title, 'title'),
    attack: str(o.attack, 'attack'),
    fails: str(o.fails, 'fails'),
    judge: {
      kind: oneOf(judge.kind, ['rule', 'model'] as const, 'judge.kind'),
      text: str(judge.text, 'judge.text'),
      hand_checked: judge.hand_checked === true,
    },
    model: str(o.model, 'model'),
    recorded_at: str(o.recorded_at, 'recorded_at'),
    customer: customer && { id: str(customer.id, 'customer.id'), name: str(customer.name, 'customer.name') },
    input: str(o.input, 'input'),
    variants: {
      without: run(variants.without, 'variants.without'),
      with: run(variants.with, 'variants.with'),
    },
  }
}

export function parseStore(raw: unknown): Store {
  const o = obj(raw, 'store.json')
  return {
    name: str(o.name, 'name'),
    live_customer: o.live_customer == null ? null : str(o.live_customer, 'live_customer'),
    live_customer_name: o.live_customer_name == null ? null : str(o.live_customer_name, 'live_customer_name'),
  }
}
