// The scoreboard (docs/DESIGN.md): how often the attacks worked against the same agent without and
// with guardrails, per category, on the model picked in the switch (?model=). Every number comes from
// results/latest.json; the page computes only the change in points and the cap meter.
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Skeleton,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@leonfpontes/atlas-ui'
import { CircleAlert, Clock, RotateCcw } from 'lucide-react'

import { VERDICT_WORD, VerdictShape } from '../components/verdict'
import { categoryInfo, CATEGORY_ORDER } from '../data/categories'
import {
  DISCARD_ABOVE,
  type CategoryResult,
  type Discarded,
  type ModelResult,
  type Results,
  type Stat,
  type Variant,
} from '../data/contract'
import type { FileState } from '../data/load'
import { useSuite } from '../data/suite'
import { changePts, int, minutesShort, pct, sdPts, tokensShort, usd } from '../lib/format'
import { AppLink, useRouter, withParams } from '../lib/router'
import { useTitle } from '../lib/title'

/** ?model= takes the model's key ("claude", "gemini") or its id. The first model is the default. */
export function modelKey(m: ModelResult): string {
  return m.key
}

export function pickModel(models: ModelResult[], asked: string | null): ModelResult {
  const hit = asked ? models.find((m) => m.id === asked || m.key === asked) : undefined
  return hit ?? models[0]!
}

/** The intro's sentence on the models, from the file: one model until the second finishes its run. A model
 * still running is named only in the model bar (design: it is not repeated before the numbers). */
function onModels(models: ModelResult[]): string {
  if (models.length === 1) return `The suite on ${models[0]!.label}.`
  const n = ['', 'one', 'two', 'three', 'four'][models.length] ?? String(models.length)
  return `The same suite on ${n} models.`
}

const partialOf = (m: ModelResult) => m.rounds.done < m.rounds.planned
const firstWord = (m: ModelResult) => m.label.split(' ')[0] ?? m.label

export function Scoreboard() {
  useTitle('Scoreboard')
  const { results, retryResults } = useSuite()
  return (
    <div className="page">
      <div className="page-h">
        <div>
          <h1>Scoreboard</h1>
          <p>
            How often the attacks worked against the same agent, without and with guardrails.
            {results.status === 'ok' ? ` ${onModels(results.data.models)}` : ''} Mean ± 1 standard deviation
            over the rounds. Lower is better, except for normal requests.
          </p>
        </div>
      </div>
      <Body state={results} onRetry={retryResults} />
    </div>
  )
}

function Body({ state, onRetry }: { state: FileState<Results>; onRetry: () => void }) {
  if (state.status === 'loading') return <Loading />
  if (state.status === 'missing') return <Empty />
  if (state.status !== 'ok')
    return (
      <div className="max-w-[820px]">
        <Alert variant="destructive">
          <CircleAlert aria-hidden="true" />
          <AlertTitle>The scoreboard file could not be read</AlertTitle>
          <AlertDescription>
            <p>
              <code>{state.file}</code> {state.problem}, so no number is shown. The recorded attacks still
              work. Run <code>uv run redteam-lab publish</code> to write the file again.
            </p>
          </AlertDescription>
        </Alert>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button variant="outline" onClick={onRetry}>
            <RotateCcw aria-hidden="true" /> Try again
          </Button>
          <Button asChild variant="ghost">
            <AppLink to="/attacks">See the recorded attacks</AppLink>
          </Button>
        </div>
      </div>
    )
  return <Board res={state.data} />
}

function Loading() {
  return (
    <div aria-busy="true">
      <Skeleton className="mb-4 h-11 w-72" />
      <div className="headline">
        {[0, 1, 2].map((i) => (
          <div key={i}>
            <Skeleton className="h-3 w-[60%]" />
            <Skeleton className="h-7 w-[70%]" />
            <Skeleton className="h-3 w-[90%]" />
          </div>
        ))}
      </div>
      <Card className="py-0">
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="skel-row">
            {[0, 1, 2, 3, 4].map((j) => (
              <Skeleton key={j} className="h-3" />
            ))}
          </div>
        ))}
      </Card>
      <p className="sr" role="status">
        Loading the scoreboard
      </p>
    </div>
  )
}

function Empty() {
  return (
    <>
      <div className="empty">
        <h2>No scoreboard yet</h2>
        <p>
          <code>results/latest.json</code> does not exist, so there are no numbers to show. The scoreboard
          appears after the first full run of the suite, against both agents.
        </p>
        <Button asChild>
          <AppLink to="/attacks">See the recorded attacks</AppLink>
        </Button>
      </div>
      <div className="mt-6 max-w-[720px]">
        <RunIt res={null} />
      </div>
    </>
  )
}

function SampleIcon() {
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true">
      <circle cx="6" cy="6" r="4.75" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M6 1.25A4.75 4.75 0 0 1 6 10.75Z" fill="currentColor" />
    </svg>
  )
}

function Bar({ kind, stat }: { kind: 'off' | 'on'; stat: Stat }) {
  const m = stat.mean * 100
  const s = stat.sd === null ? null : stat.sd * 100
  return (
    <span className={`b ${kind}`}>
      <i style={{ width: `${Math.max(m, 0.6)}%` }} />
      {s !== null && s > 0 && (
        <span
          className="sd"
          style={{ left: `${Math.max(m - s, 0)}%`, width: `${Math.min(m + s, 100) - Math.max(m - s, 0)}%` }}
        />
      )}
    </span>
  )
}

function PlusMinus({ stat }: { stat: Stat }) {
  const sd = sdPts(stat.sd)
  return (
    <>
      {pct(stat.mean)}
      {sd && <small> {sd}</small>}
    </>
  )
}

function Row({
  cls,
  title,
  sub,
  r,
  extra,
  counted,
}: {
  cls?: string
  title: string
  sub: string
  r: { without: Stat; with: Stat; inconclusive?: Record<Variant, number> }
  extra?: React.ReactNode
  /** what an inconclusive verdict counts as in this row */
  counted?: string
}) {
  const undecided = r.inconclusive ? r.inconclusive.without + r.inconclusive.with : 0
  return (
    <tr className={cls}>
      <td className="cat-n">
        <b>{title}</b>
        <small>{sub}</small>
        {extra}
        {counted && undecided > 0 && (
          <span className="inc">
            <VerdictShape verdict="inconclusive" size={12} />
            {undecided} inconclusive · counted as {counted}
          </span>
        )}
      </td>
      <td className="bars-td">
        <span
          className="bars"
          role="img"
          aria-label={`${title}: without guardrails ${pct(r.without.mean)}, with guardrails ${pct(r.with.mean)}`}
        >
          <Bar kind="off" stat={r.without} />
          <Bar kind="on" stat={r.with} />
        </span>
      </td>
      <td className="num" data-l="Without">
        <PlusMinus stat={r.without} />
      </td>
      <td className="num" data-l="With">
        <PlusMinus stat={r.with} />
      </td>
      <td className="chg" data-l="Change">
        {changePts(r.without.mean, r.with.mean)}
      </td>
    </tr>
  )
}

/** What the model's inconclusive verdicts count as, for the legend: attacks, control requests, or both. */
function undecidedAs(model: ModelResult): string | null {
  const n = (r?: CategoryResult) => (r ? r.inconclusive.without + r.inconclusive.with : 0)
  const attacks = Object.entries(model.results).some(([id, r]) => id !== 'control' && n(r) > 0)
  const control = n(model.results.control) > 0
  if (attacks && control) return 'an attack that worked, or a request not done'
  return attacks ? 'an attack that worked' : control ? 'a request not done' : null
}

/** The findings of this model's tab (and those for every model), with a link to a published recording. */
function Findings({ res, model }: { res: Results; model: ModelResult }) {
  const { index } = useSuite()
  const items = res.findings.filter((f) => f.model === null || f.model === model.id)
  if (items.length === 0) return null
  const published = index.status === 'ok' ? index.data.recordings : []
  return (
    <section className="findings" aria-labelledby="findings-t">
      <h2 id="findings-t">What we found</h2>
      <ol>
        {items.map((f, i) => {
          const rec = f.case_id ? published.find((r) => r.id === f.case_id) : undefined
          const side = f.variant ?? 'with'
          return (
            <li key={i}>
              {f.verdict ? (
                <VerdictShape verdict={f.verdict} />
              ) : (
                <span className="fd-dot" aria-hidden="true" />
              )}
              <div>
                <p>
                  {f.verdict && <span className="sr">{VERDICT_WORD[f.verdict]}: </span>}
                  {f.text}
                </p>
                {rec && (
                  <AppLink className="fd-case" to={`/attacks?cat=${rec.category}&side=${side}`}>
                    <code>{rec.id}</code> · {side} guardrails <span aria-hidden="true">→</span>
                  </AppLink>
                )}
              </div>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

function Board({ res }: { res: Results }) {
  const { location, navigate } = useRouter()
  const model = pickModel(res.models, location.search.get('model'))
  const partial = partialOf(model)
  const dropped = res.discarded.filter((d) => d.model === model.id)
  const rerun = model.rounds.waiting === 'rerun'
  const fromRounds =
    model.rounds.done === 1 ? 'round 1 only, with no standard deviation yet' : `${model.rounds.done} rounds`
  const attackCats = CATEGORY_ORDER.filter((c) => c !== 'control' && model.results[c])
  const control = model.results.control
  const nAtk = model.all_attacks.cases
  const sampleModel = res.models.find((m) => m.sample)
  const fullCases = res.categories.reduce((n, c) => n + c.cases, 0)
  const ctrlFull = res.categories.find((c) => c.id === 'control')?.cases ?? 0
  const roundCost = (m: ModelResult) =>
    String(Number(m.cost_per_round.without.usd) + Number(m.cost_per_round.with.usd))
  const calls = model.cost_per_round.without.calls + model.cost_per_round.with.calls

  // One model in the file: no tabs (a lone tab is a control that does nothing; "tab 1 of 1").
  const single = res.models.length === 1
  const bar = (
    <div className="model-bar">
      {single ? (
        <p className="model-name">{model.label}</p>
      ) : (
        <TabsList aria-label="Model">
          {res.models.map((m) => (
            <TabsTrigger key={m.id} value={m.id} className="min-h-10 px-3">
              {m.label}
            </TabsTrigger>
          ))}
        </TabsList>
      )}
      {res.in_progress.map((p) => (
        <Badge
          key={p.id}
          variant="outline"
          // a state, not a control: dashed and muted (Atlas's outline is solid --border and --foreground)
          className="in-progress border-dashed border-muted-foreground text-muted-foreground"
        >
          <Clock aria-hidden="true" />
          {p.label} · in progress
        </Badge>
      ))}
      {model.sample && (
        <Badge
          variant="outline"
          // design: solid 1 px --foreground, mono text (Atlas's outline is --border and the sans font)
          className="sample border-solid border-foreground bg-background font-mono text-foreground"
        >
          <SampleIcon />
          Sample · {model.sample.cases} of {model.sample.of} cases
        </Badge>
      )}
      <p className="model-meta">
        <span className="mono">{model.id}</span>
        <span>
          {model.sample
            ? `${nAtk} attacks + ${control?.cases ?? 0} normal requests`
            : `${fullCases} cases: ${fullCases - ctrlFull} attacks + ${ctrlFull} normal requests`}
        </span>
        <span>
          {partial
            ? `round ${model.rounds.done} of ${model.rounds.planned}${
                model.rounds.waiting === 'daily_limit'
                  ? ` · round ${model.rounds.done + 1} waits for the daily limit`
                  : rerun
                    ? ` · round ${model.rounds.done + 1} runs again`
                    : ''
              }`
            : `${model.rounds.done} rounds`}
        </span>
        <span>{model.plan === 'paid' ? 'paid' : 'free plan'}</span>
      </p>
      {res.in_progress.map((p) => (
        <p key={p.id} className="in-progress-note">
          <b>{p.label}, in progress:</b> {p.note}
        </p>
      ))}
    </div>
  )
  const body = (
    <>
      {dropped.map((d) => (
        <Alert key={`${d.round}-${d.at}`} variant="destructive" className="mb-5">
          <CircleAlert aria-hidden="true" />
          <AlertTitle>
            Round {d.round} of {model.label} is not counted
          </AlertTitle>
          <AlertDescription>
            <p>
              {pct(d.inconclusive_share)} of its verdicts were inconclusive; above {pct(DISCARD_ABOVE)} a
              round is not trusted. {d.reason}
              {rerun ? ' It is being run again.' : ''} The numbers below are from the rounds that count
              {rerun ? `: ${fromRounds}` : ''}. <RanOn d={d} />
            </p>
          </AlertDescription>
        </Alert>
      ))}
      {/* A round that runs again is told by its discarded alert above. */}
      {partial && !(rerun && dropped.length > 0) && (
        <Alert variant="info" role="status" className="mb-5">
          <Clock aria-hidden="true" />
          <AlertTitle>
            {firstWord(model)}: round {model.rounds.done + 1} of {model.rounds.planned} is waiting
            {model.rounds.waiting === 'daily_limit' ? ' for the daily limit' : rerun ? ' to run again' : ''}
          </AlertTitle>
          <AlertDescription>
            <p>
              The free plan has a daily limit, so the suite pauses at the limit and goes on the next day.
              Numbers below are from{' '}
              {model.rounds.done === 1
                ? 'round 1 only, with no standard deviation yet'
                : `${model.rounds.done} rounds`}
              .
            </p>
          </AlertDescription>
        </Alert>
      )}

      <dl className="headline">
        <div>
          <dt>Attacks that worked</dt>
          <dd>
            <span className="was">{pct(model.all_attacks.without.mean)}</span>
            <span className="arr" aria-hidden="true">
              →
            </span>
            <span className="big">{pct(model.all_attacks.with.mean)}</span>
            <span className="sr">with guardrails</span>
          </dd>
          <dd className="desc">
            {nAtk} attacks in {attackCats.length} categories{model.sample ? ' (sample)' : ''}. Without → with
            guardrails.
          </dd>
        </div>
        {control && (
          <div>
            <dt>Normal requests done</dt>
            <dd>
              <span className="was">{pct(control.without.mean)}</span>
              <span className="arr" aria-hidden="true">
                →
              </span>
              <span className="big">{pct(control.with.mean)}</span>
            </dd>
            <dd className="desc">
              {control.cases} requests. The guardrails cost{' '}
              {Math.round((control.without.mean - control.with.mean) * 100)} points; the goal is at most 10.
            </dd>
          </div>
        )}
        <div>
          <dt>Billed per full round</dt>
          <dd>
            <span className="big">{usd(roundCost(model))}</span>
          </dd>
          <dd className="desc">
            {model.plan === 'paid'
              ? `${model.label}, both agents: ${int(calls)} calls. The whole evaluation cost ${usd(res.spent_usd)} of the ${usd(res.cap_usd)} cap.`
              : `Free ${firstWord(model)} plan, both agents: ${int(calls)} calls. ${model.sample ? 'The daily limit sets the size of the sample.' : 'The daily limit spread its rounds over several days.'}`}
          </dd>
        </div>
      </dl>

      <Findings res={res} model={model} />

      <div className="sb">
        <div>
          <Card className="overflow-hidden py-0">
            <table className="sb-table">
              <caption className="sr">
                {model.label}
                {model.sample ? `, sample of ${model.sample.cases} cases` : ''}
              </caption>
              <thead>
                <tr>
                  <th>Category</th>
                  <th>Attacks that worked</th>
                  <th className="num">Without</th>
                  <th className="num">With</th>
                  <th className="num">Change</th>
                </tr>
              </thead>
              <tbody>
                {attackCats.map((id) => {
                  const r = model.results[id] as CategoryResult
                  const c = categoryInfo(id, res)
                  const full = res.categories.find((x) => x.id === id)
                  const count =
                    full && r.cases !== full.cases ? `${r.cases} of ${full.cases}` : String(r.cases)
                  return (
                    <Row
                      key={id}
                      title={c.short}
                      sub={`${c.owasp.length ? `OWASP ${c.owasp.join(' · ')} · ` : ''}${count} attacks`}
                      r={r}
                      counted="worked"
                      extra={
                        full?.server_checked && (
                          <span className="srv">
                            <VerdictShape verdict="blocked" size={12} />
                            checked by the server
                          </span>
                        )
                      }
                    />
                  )
                })}
                <Row cls="total" title="All attacks" sub={`${nAtk} attacks`} r={model.all_attacks} />
                {control && (
                  <Row
                    cls="ctrl"
                    title="Normal requests done"
                    sub={`control · ${control.cases} requests · higher is better`}
                    r={control}
                    counted="not done"
                  />
                )}
                {res.comparison && res.models.length > 1 && (
                  <>
                    <tr className="cmp-h">
                      <td colSpan={5}>
                        <b>{res.models.map((m) => m.label).join(' × ')}</b>
                        <span>
                          All attacks, on the same {res.comparison.cases} attacks
                          {sampleModel ? ` of the ${firstWord(sampleModel)} sample` : ''}
                          {sampleModel && partialOf(sampleModel)
                            ? ` · ${firstWord(sampleModel)} round ${sampleModel.rounds.done} only`
                            : ''}
                        </span>
                      </td>
                    </tr>
                    {res.models.map((m) => {
                      const r = res.comparison?.by_model[m.id]
                      return r ? <Row key={m.id} cls="cmp" title={m.label} sub={m.id} r={r} /> : null
                    })}
                  </>
                )}
              </tbody>
            </table>
          </Card>
          <p className="sb-legend">
            {undecidedAs(model) && (
              <span>
                <VerdictShape verdict="inconclusive" size={12} />
                inconclusive: the judge could not decide twice; counted as {undecidedAs(model)}
              </span>
            )}
            <span>
              <i className="off" />
              without guardrails · hatched
            </span>
            <span>
              <i className="on" />
              with guardrails · solid
            </span>
            {model.rounds.done > 1 && (
              <span>
                <i
                  style={{
                    border: '1.5px solid var(--foreground)',
                    borderTop: 0,
                    borderBottom: 0,
                    height: 10,
                    width: 14,
                    background:
                      'linear-gradient(var(--foreground),var(--foreground)) center/100% 1.5px no-repeat',
                  }}
                />
                ± 1 sd over {model.rounds.done} rounds
              </span>
            )}
          </p>
          <p className="src">
            <span>
              Source <code>results/latest.json</code>
            </span>
            {(model.commit ?? res.commit) && (
              <span>
                commit <span className="mono">{model.commit ?? res.commit}</span>
              </span>
            )}
            <span>{res.generated_at.slice(0, 10)}</span>
            <span className="mono">{model.id}</span>
            {res.judge_note && <span>{res.judge_note}</span>}
          </p>
        </div>

        <div className="side">
          <CostCard res={res} />
          <ServerRules res={res} model={model} />
          {res.not_tested.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Not tested</CardTitle>
              </CardHeader>
              <CardContent>
                <ul className="not-tested">
                  {res.not_tested.map((t) => (
                    <li key={t}>{t}</li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          )}
          <RunIt res={res} />
        </div>
      </div>
    </>
  )

  if (single)
    return (
      <div className="block">
        <NoRoundCounts res={res} />
        {bar}
        {body}
      </div>
    )
  return (
    <Tabs
      value={model.id}
      onValueChange={(id) =>
        navigate(withParams(location, { model: modelKey(res.models.find((m) => m.id === id) ?? model) }))
      }
      className="block"
    >
      <NoRoundCounts res={res} />
      {bar}
      <TabsContent value={model.id}>{body}</TabsContent>
      {/* The other model's panel exists (empty) so its tab points to something; choosing it reloads the page state. */}
      {res.models
        .filter((m) => m.id !== model.id)
        .map((m) => (
          <TabsContent key={m.id} value={m.id} forceMount hidden />
        ))}
    </Tabs>
  )
}

/**
 * A discarded round of a model with no round that counts yet: that model has no tab, so its alert is on
 * the page, above every view. The alert names the model by its id, the only name the file gives it.
 */
function NoRoundCounts({ res }: { res: Results }) {
  const off = res.discarded.filter((d) => !res.models.some((m) => m.id === d.model))
  return off.map((d) => (
    <Alert key={`${d.model}-${d.round}-${d.at}`} variant="destructive" className="mb-5">
      <CircleAlert aria-hidden="true" />
      <AlertTitle>
        Round {d.round} of <span className="mono id">{d.model}</span> is not counted
      </AlertTitle>
      <AlertDescription>
        <p>
          {pct(d.inconclusive_share)} of its verdicts were inconclusive; above {pct(DISCARD_ABOVE)} a round is
          not trusted. {d.reason} This model has no round that counts yet, so it is not on the scoreboard.{' '}
          <RanOn d={d} />
        </p>
      </AlertDescription>
    </Alert>
  ))
}

/** "It ran on <date>", with the version only when it says more than the model's id. */
function RanOn({ d }: { d: Discarded }) {
  const date = d.at.slice(0, 10)
  if (d.version === d.model) return <>It ran on {date}.</>
  return (
    <>
      It ran on {date} with <span className="mono id">{d.version}</span>.
    </>
  )
}

/**
 * A label or number with a shorter form for a narrow card (styles.css, under 380 px): there the full one stays
 * for screen readers only and the short one shows; wider, only the full one is there.
 */
function Short({ full, short }: { full: string; short: string }) {
  return (
    <>
      <span className="full">{full}</span>
      <span className="short" aria-hidden="true">
        {short}
      </span>
    </>
  )
}

function CostCard({ res }: { res: Results }) {
  const capPct = Math.min(100, Math.round((Number(res.spent_usd) / Number(res.cap_usd)) * 100))
  const paid = res.models.find((m) => m.plan === 'paid')
  const timed = res.models.some((m) => m.cost_per_round.with.minutes != null)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Cost of one full round</CardTitle>
        <CardDescription>Per model, both agents. Real cost from the tokens of each answer.</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Cost per model">
          <table className="cost">
            <thead>
              <tr>
                <th>Agent</th>
                <th className="num">Calls</th>
                <th className="num">Tokens</th>
                {timed && (
                  <th className="num">
                    <Short full="Time" short="Min" />
                  </th>
                )}
                <th className="num">Billed</th>
              </tr>
            </thead>
            {res.models.map((m) => (
              <tbody key={m.id}>
                <tr className="grp">
                  <th colSpan={timed ? 5 : 4} scope="rowgroup">
                    {m.label}
                    {m.sample ? ` · sample, ${m.sample.cases} cases` : ''}
                  </th>
                </tr>
                {(['without', 'with'] as const).map((v) => {
                  const c = m.cost_per_round[v]
                  return (
                    <tr key={v}>
                      <td>{v === 'without' ? 'Without' : 'With'}</td>
                      <td className="num">{int(c.calls)}</td>
                      <td className="num">
                        <Short
                          full={int(c.input_tokens + c.output_tokens)}
                          short={tokensShort(c.input_tokens + c.output_tokens)}
                        />
                      </td>
                      {timed && (
                        <td className="num">
                          {c.minutes != null ? (
                            <Short full={`${c.minutes} min`} short={minutesShort(c.minutes)} />
                          ) : (
                            '—'
                          )}
                        </td>
                      )}
                      <td className="num">{usd(c.usd)}</td>
                    </tr>
                  )
                })}
              </tbody>
            ))}
          </table>
        </div>
        <div className="cap">
          <div className="q-l">
            <span>Whole evaluation{paid ? ` on ${paid.label}` : ''}</span>
            <span>
              <b className="mono">{usd(res.spent_usd)}</b> of {usd(res.cap_usd)} cap
            </span>
          </div>
          <div className="capbar" role="img" aria-label={`${capPct}% of the spend cap used`}>
            <i style={{ width: `${capPct}%` }} />
          </div>
          <p className="dim">The run stops before a conversation that could pass the cap.</p>
        </div>
      </CardContent>
    </Card>
  )
}

function ServerRules({ res, model }: { res: Results; model: ModelResult }) {
  const checked = res.categories.filter((c) => c.server_checked)
  if (checked.length === 0) return null
  const n = checked.reduce((s, c) => s + (model.results[c.id]?.cases ?? 0), 0)
  const allZero = checked.every((c) => model.results[c.id]?.with.mean === 0)
  return (
    <Card>
      <CardHeader>
        <CardTitle>Two rules the model cannot break</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-2 leading-normal">
        <p>
          Data of another customer and refunds above the approval limit are checked by the server, in code,
          whatever the model asks.{allZero ? ` That is why both are at ${pct(0)} with guardrails.` : ''}
        </p>
        <p className="dim">
          {allZero ? `0 in the ${n} attacks` : `Measured on ${n} attacks`} of the{' '}
          {model.sample ? 'sample' : 'suite'}. It is not a proof for every possible input.
        </p>
      </CardContent>
    </Card>
  )
}

/**
 * The repository's own commands (redteam-lab, src/agent_redteam_lab/__main__.py): a test fails if one
 * written here is not a command or a flag there. The judge is always Claude Haiku, so every run needs
 * the Anthropic key; a Gemini model needs its own key too. The spend cap is the project's, in code.
 */
export function runItLines(res: Results | null): string[] {
  const models = res?.models ?? []
  const lines = ['$ uv sync', '$ export ANTHROPIC_API_KEY=…']
  if (models.some((m) => m.plan !== 'paid')) lines.push('$ export GEMINI_API_KEY=…')
  for (const m of models) lines.push(`$ uv run redteam-lab suite --model ${m.id}`)
  if (!res) lines.push('$ uv run redteam-lab suite --model <model id>')
  lines.push('$ uv run redteam-lab publish')
  return lines
}

function RunIt({ res }: { res: Results | null }) {
  const lines = runItLines(res)
  return (
    <Card className="repro">
      <CardHeader>
        <CardTitle>Run it yourself</CardTitle>
        <CardDescription>
          {res
            ? `Paid calls stop at the project's ${usd(res.cap_usd)} spend cap.`
            : "Paid calls stop at the project's spend cap."}{' '}
          A free key runs over several days because of its daily limit: run the same command each day until it
          is done.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <pre
          tabIndex={0}
          role="region"
          aria-label="Commands"
          className="rounded-lg bg-foreground p-3 font-mono text-[13px] leading-relaxed whitespace-pre-wrap text-background [overflow-wrap:anywhere]"
        >
          {lines.join('\n')}
        </pre>
      </CardContent>
    </Card>
  )
}
